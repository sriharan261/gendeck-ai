# 08. Authentication & Sessions

> [!note] **Section 8 of 17** · [↑ Index](00_README.md) · [← 07. Database Schema](07_database_schema.md) · [09. LLM Integration Layer →](09_llm_integration.md)

---

## 8.1 Philosophy

DeckGen RPG v1 has no passwords. Identity comes in two flavors only:

- **Guest** — an auto-issued session cookie for anyone hitting the site. Lets users start a game immediately without friction. Guest state is tied to the cookie; losing the cookie means losing the guest identity and any games under it.
- **Authenticated** — tied to a verified email address via a magic-link flow. Survives cookie loss (user can re-authenticate by requesting a new link).

Sessions live in **Redis** as the source of truth. There is no sessions table in Postgres. If Redis flushes, all users (guest and authenticated) are logged out; authenticated users re-log in via magic link, guests are issued new identities. This is acceptable for v1 and removes an entire entity from the schema.

The security posture in one sentence: **no stored passwords, single-use hashed magic-link tokens, server-side-revocable sessions, HttpOnly cross-origin cookies with custom-header CSRF protection**.

## 8.2 Auth endpoint catalog

| Method | Path | Auth | Body | Returns |
|---|---|---|---|---|
| `POST` | `/api/auth/login` | none (rate-limited by IP and email) | `LoginRequest {email}` | `202 Accepted` empty body — magic link sent if email valid |
| `POST` | `/api/auth/verify` | none (rate-limited by token) | `VerifyRequest {token}` | `200 OK` + `Set-Cookie`; body = `MeResponse` |
| `POST` | `/api/auth/logout` | any session (guest or authed) | empty | `204 No Content` + expired `Set-Cookie` |
| `GET` | `/api/me` | any session | — | `MeResponse {user_id, email, is_guest, active_games[]}` |

Every other mutating endpoint in the app requires a session (via `require_auth`). Read endpoints that show user-specific data also require a session. Fully public endpoints are limited to `GET /health`, `GET /ready`, and the SSE streaming endpoint when accessed with its scoped game-id token (documented in §12).

## 8.3 Magic-link issuance flow

Triggered by `POST /api/auth/login`. Sequence:

1. **Validate payload.** Pydantic parses `LoginRequest { email: EmailStr }`. Email RFC-compliant check is built into Pydantic `EmailStr`.
2. **Rate-limit check (auth-specific bucket).** Redis: `INCR rl:login:ip:{ip_hash}:{date}` — reject if >20/day/IP. `INCR rl:login:email:{email_lower}:{hour}` — reject if >5/hour/email. Both with appropriate `EXPIRE`. Rejected → `429 Too Many Requests`.
3. **Find or create user.** Lookup `users WHERE lower(email) = lower(request_email) AND deleted_at IS NULL`. If not found: create a new row with `email=request_email`, `is_guest=FALSE`. If found: use existing row. *Do not branch UX on this;* §8.12 covers why.
4. **Invalidate pending tokens for this user.** `UPDATE magic_links SET consumed_at = now() WHERE user_id = $1 AND consumed_at IS NULL` — any previously issued unconsumed links are killed. Prevents a user from stockpiling valid links.
5. **Generate token.** `token = secrets.token_hex(32)` → 64 lowercase hex chars, 256 bits of entropy. Compute `token_hash = sha256_hex(token)`.
6. **Insert magic-link row.** `expires_at = now() + 1 hour`. Record `ip_address` and `user_agent` for audit. Commit transaction.
7. **Send email via Resend.** Subject: "Sign in to DeckGen RPG". Body: plain-text + HTML, contains a clickable URL `${MAGIC_LINK_BASE_URL}?token={token}` (raw token — this is the only place it exists outside memory). Link expiry and security note included. **If Resend returns non-2xx:** roll back the magic-link insert (delete the row in a follow-up query) and return `500 {"error_code": "email_send_failed", "message": "Please try again."}`. Do not leave orphaned tokens.
8. **Return `202 Accepted`** with an empty body. Response time is padded to a constant floor (~200ms) via `asyncio.sleep` — prevents timing-based email-enumeration where "user exists" is faster than "user doesn't" (even though step 3 always succeeds, steps 4/8 differ in time). Not cryptographically perfect, but closes the obvious window.

**Why invalidate pending tokens (step 4).** Without this, a user who clicks "send me a link" twice has two valid tokens in the wild. Attacker who compromises either email delivery point can log in. Cheap to avoid.

## 8.4 Magic-link verification flow

Triggered by `POST /api/auth/verify`. Sequence:

1. **Extract token.** Frontend parses `?token=...` from the URL the user clicked, `POST`s it to `/api/auth/verify` with `VerifyRequest { token }`.
2. **Rate-limit check.** `INCR rl:verify:token:{sha256(token)[:16]}:{hour}` — reject if >10 attempts per token per hour. Prevents brute-force of a leaked short token segment (belt-and-suspenders; entropy is 256 bits). Separate IP bucket limits total attempts per IP.
3. **Atomic verify-and-consume.** Single SQL as described in §7.11:
    ```sql
    UPDATE magic_links
    SET consumed_at = now()
    WHERE token_hash = $1
      AND consumed_at IS NULL
      AND expires_at > now()
    RETURNING user_id;
    ```
    No row returned → token is invalid, expired, or already used. Return `400 {"error_code": "invalid_token"}` — single response for all three cases (no info leak). Response time constant.
4. **Load the user.** `SELECT * FROM users WHERE id = user_id AND deleted_at IS NULL`. If soft-deleted → same `invalid_token` error.
5. **Detect existing guest session on the request.** If the incoming request carries a session cookie that resolves to a guest user (`users.is_guest = TRUE`) different from the verifying user, perform the **guest-to-account merge** (§8.9).
6. **Issue Redis session.** `sid = secrets.token_urlsafe(32)`. Write `session:{sid}` → JSON payload described in §8.5 with TTL = 30 days. Also `SADD user_sessions:{user_id} {sid}` (preparation for v2 multi-device, harmless in v1).
7. **Set cookie.** `Set-Cookie: deckgen_session={sid}; HttpOnly; Secure; SameSite=None; Path=/; Max-Age=2592000` (30 days). Domain omitted — cookie is specific to the backend origin.
8. **Return `MeResponse`.** Body includes `user_id`, `email`, `is_guest=FALSE`, and `active_games[]` (empty on first login, populated for returning users).

**Guest-to-account-merge edge case.** If the verifying user already has a row and a guest session cookie is present, the merge decision is: **upgrade the guest row in place when the target user is new-or-empty; otherwise keep the existing authenticated user and expire the guest session**. Specifics in §8.9.

## 8.5 Session data shape in Redis

**Key:** `session:{sid}` — where `sid` is 43-char `token_urlsafe(32)`.

**Value** (JSON):
```json
{
  "user_id": "018f3a2b-7c4d-7890-b123-4567890abcde",
  "kind": "authenticated",      // "authenticated" | "guest"
  "created_at": "2026-04-24T12:34:56Z",
  "last_seen_at": "2026-04-24T13:02:14Z",
  "ip_hash": "a1b2c3...",       // sha256(IP), for audit without storing raw IP
  "user_agent": "Mozilla/5.0 ..."  // truncated to 200 chars
}
```

**TTLs:**
- `kind=authenticated`: 30 days, **sliding** — every authed request calls `EXPIRE session:{sid} 2592000` to renew. If no request for 30 days, key expires naturally.
- `kind=guest`: 90 days sliding, same mechanism.

**Reverse index** (future-proofing, updated on session create/destroy):
- `user_sessions:{user_id}` — Redis SET of active `sid`s for that user.
- v1 doesn't query this. v2 uses it for "log out all devices" and active-session listing.

**Logout** — deletes `session:{sid}` and removes the sid from `user_sessions:{user_id}`. Cookie expired via `Set-Cookie` with `Max-Age=0`.

**Invalidation** — deleting the Redis key is all it takes. No token-blacklist complexity like JWTs would require.

## 8.6 Cookie configuration

Exact attributes on every `Set-Cookie` the backend issues for sessions:

```
Set-Cookie: deckgen_session={sid};
            HttpOnly;
            Secure;
            SameSite=None;
            Path=/;
            Max-Age=2592000   (30 days for authenticated, 7776000 for guest)
```

**Attribute-by-attribute rationale:**
- **`HttpOnly`** — JavaScript can't read the cookie. Mitigates XSS-based session theft.
- **`Secure`** — cookie only sent over HTTPS. Required by modern browsers when `SameSite=None`.
- **`SameSite=None`** — required because frontend and backend are separate origins. `Lax` or `Strict` would drop the cookie on cross-origin fetches.
- **`Path=/`** — cookie sent to every path on the backend origin.
- **No `Domain`** — omitting pins the cookie to the exact backend origin, blocking subdomain leak.
- **`Max-Age`** — matches the Redis TTL for the session kind.

**CORS configuration required for this to work**, set on the FastAPI app:
```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,   # explicit list, never "*"
    allow_credentials=True,                   # mandatory for cookies
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "X-Deckgen-Client"],
    expose_headers=["X-Request-Id"],
)
```

**Local dev quirk.** `Secure` cookies require HTTPS even on localhost. Two ways to handle:
- **(recommended)** Use [mkcert](https://github.com/FiloSottile/mkcert) to generate a locally-trusted TLS cert, run both backend and frontend over `https://localhost`. Documented in `README.md` and `docker-compose.yml` mounts the cert.
- **(fallback)** In `ENV=development`, downgrade to `SameSite=Lax` + no `Secure` and proxy the frontend through the backend origin (Vite `server.proxy`). Easier but masks production-equivalent behavior.

Default is the mkcert path; `docker-compose.yml` includes setup notes.

## 8.7 Guest-session auto-creation middleware

**Purpose:** give every visitor an identity without an explicit login step, so they can start a game immediately.

**Where it runs:** after CORS, before the request ID middleware (so generated sessions get logged with their request). Skips routes in a static allowlist to avoid session-explosion from bots and health probes.

**Skip list** (no guest session created for these):
- `GET /health`, `GET /ready` — health probes
- `OPTIONS /*` — CORS preflights
- `POST /api/auth/login`, `POST /api/auth/verify` — auth flows create their own session on success
- `GET /metrics` — if exposed to a monitoring system

**Behavior on non-skipped routes:**
1. Read `deckgen_session` cookie. If present and resolves to a valid Redis session, attach `request.state.user` and proceed.
2. If missing or invalid (expired, deleted):
   a. Create a new `users` row with `is_guest=TRUE`, `email=NULL`.
   b. Create a Redis session `session:{sid}` with `kind=guest`, TTL 90 days.
   c. Attach `Set-Cookie` header to the response (issued by a response-phase hook so the route runs with the new session context).
   d. Attach `request.state.user` to the new guest.
3. Every authenticated and guest request calls `EXPIRE session:{sid}` with the appropriate TTL, implementing sliding-window renewal.

**Why guest sessions get a `users` row.** It simplifies every downstream piece: games have a FK to a real user, the permission model has one kind of principal, joins work. The cost is a `users` row per visitor — cheap. Abandoned guest users are reaped by a cron in v2; for v1, they sit.

## 8.8 CSRF mitigation

The app runs **cross-origin with cookie auth**, which is the classic CSRF attack surface. The mitigation strategy:

**Two requirements for any mutating request to succeed:**
1. Browser sends the session cookie (standard cross-origin cookie behavior, gated by `SameSite=None` + `Secure`).
2. Request includes the header `X-Deckgen-Client: 1`.

**Why this works.** Browsers enforce CORS preflight for requests with custom headers. An attacker's site (e.g., `evil.com`) trying to forge a mutating request to our backend would trigger an `OPTIONS` preflight to our backend; the backend's CORS allowlist rejects the origin; the browser refuses to send the real request. The cookie is never submitted from the forged origin.

**What GETs need.** GETs don't need the custom header — they're read-only, and the browser's same-origin policy prevents the attacker from reading the response anyway (cross-origin reads are blocked without explicit CORS exposure). A CSRF on a GET is harmless at the security level; it's only write-side operations we protect.

**Implementation** — a FastAPI dependency applied to every mutating route:
```python
# auth/dependencies.py
async def require_client_header(
    x_deckgen_client: Annotated[str | None, Header()] = None,
) -> None:
    if x_deckgen_client != "1":
        raise HTTPException(
            status_code=400,
            detail="Missing client header. This request may be cross-site forged.",
        )
```

**Frontend — `api/client.ts`** attaches the header on every request:
```typescript
const response = await fetch(url, {
  credentials: "include",
  headers: {
    "Content-Type": "application/json",
    "X-Deckgen-Client": "1",
    "X-Request-Id": crypto.randomUUID(),
  },
  ...
});
```

Simpler than double-submit cookies, equivalent security when combined with a strict CORS allowlist.

## 8.9 Guest-to-account merge mechanics

The scenario: a visitor arrives, gets a guest session, plays a couple games, then decides to register their email. The merge must carry their games over.

**Trigger.** `POST /api/auth/verify` succeeds AND the incoming request carries a `deckgen_session` cookie that resolves to a valid guest Redis session.

**Case A — target user is new (just created during `POST /api/auth/login`, no prior games):**
1. Rename the guest's row: `UPDATE users SET email = $new_email, is_guest = FALSE, display_name = $maybe WHERE id = $guest_user_id`.
2. Delete the freshly-created placeholder `users` row for the new account (it hasn't accumulated any data).
3. Repoint the magic-link row: `UPDATE magic_links SET user_id = $guest_user_id WHERE token_hash = $hash`.
4. Expire the guest Redis session. Issue a new authenticated Redis session under the same `user_id`. Set cookie.
5. Games, turns, all carry forward automatically — they were always linked to `$guest_user_id`.

**Case B — target user is returning (existing row with prior games):**
- Merging two histories is expensive and error-prone. v1 chooses: **keep the returning account, expire the guest session, guest's games become orphaned on the guest `users` row.**
- This is surfaced in the UI with a polite message: "You already have an account. We kept your existing progress."
- v2 can offer an explicit merge UI if this comes up often enough.

**Case C — user already authenticated on this device:**
- Should not happen (the frontend shouldn't offer a login button to an authenticated user), but defensive: if verifying as a different user while a current authenticated session exists, treat as a fresh login — expire the old session, issue new, no merge.

**Implementation note.** The merge transaction touches `users` (rename row, delete placeholder) and `magic_links` (repoint). All happens inside the existing `async with session.begin():` block in verify.

## 8.10 FastAPI dependencies

Four dependencies, all in `auth/dependencies.py`. Route handlers compose these.

```python
# auth/dependencies.py
from typing import Annotated, Optional
from fastapi import Depends, HTTPException, Request
from deckgen.auth.session import load_session, SessionData
from deckgen.models.user import User
from deckgen.db import get_async_session


async def current_session(request: Request) -> Optional[SessionData]:
    """Returns the session if present — may be guest, authenticated, or None.
    Populated by the guest-session middleware; use this only in cases where
    unauthenticated access is explicitly allowed."""
    return getattr(request.state, "session", None)


async def current_user(
    request: Request,
    db: Annotated["AsyncSession", Depends(get_async_session)],
) -> User:
    """Returns the current User row, guest or authenticated. Middleware has
    already ensured at least a guest session exists for non-public routes."""
    session = request.state.session  # guaranteed present by middleware
    user = await db.get_one(User, session.user_id)
    if user.deleted_at is not None:
        raise HTTPException(status_code=401, detail="Session invalid")
    return user


async def require_authenticated_user(
    user: Annotated[User, Depends(current_user)],
) -> User:
    """Use for routes that require an email-verified account. Rejects guests."""
    if user.is_guest:
        raise HTTPException(
            status_code=403,
            detail="This action requires a registered account.",
        )
    return user


async def require_admin(
    user: Annotated[User, Depends(require_authenticated_user)],
) -> User:
    """Use for admin-only routes. v1 has none; this is a v2 seam."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin only.")
    return user
```

**Usage:**
```python
# routes/games.py
@router.post("/api/games", status_code=202)
async def create_game(
    req: CreateGameRequest,
    user: Annotated[User, Depends(current_user)],     # guest or authed OK
    _csrf: Annotated[None, Depends(require_client_header)],
    ...
) -> CreateGameResponse: ...
```

## 8.11 Security-properties checklist

What v1 guarantees at the auth layer. Useful as a security-review reference and a v2 delta tracker.

- [x] **No stored passwords.** Only email + hashed magic-link tokens.
- [x] **Tokens are single-use.** Atomic `UPDATE ... RETURNING` in §7.11 guarantees one-use-or-zero even under concurrent verify attempts.
- [x] **Tokens stored only as sha256.** Raw token never persisted to disk after email is sent. DB breach does not yield usable links.
- [x] **Token entropy 256 bits.** Brute force requires 2^255 attempts average.
- [x] **Tokens expire after 1 hour.** Leaked emails' windows are bounded.
- [x] **Sessions revocable server-side.** Delete the Redis key. No JWT-style "token still valid until it expires" problem.
- [x] **Session fixation resistant.** A new session ID is issued on every login and on every verify (even for already-authenticated users). Guest → authed issues fresh sid.
- [x] **Constant-time verify.** `hmac.compare_digest` on sha256 comparison. No timing oracle.
- [x] **Constant-time login response.** `asyncio.sleep` floor to ~200ms regardless of user-existence path. Best-effort defense against email enumeration.
- [x] **HttpOnly cookies.** XSS cannot exfiltrate session.
- [x] **Secure cookies.** Session never transits plaintext.
- [x] **SameSite=None + CORS allowlist + custom header.** Cross-origin CSRF blocked.
- [x] **Rate limits on auth endpoints.** Login: 5/email/hour, 20/IP/day. Verify: 10/token/hour.
- [x] **Logout server-side invalidates.** Redis key deleted, cookie cleared.
- [x] **IP/user-agent recorded on magic-link issuance.** Not used actively in v1; available for audit.
- [ ] *(v2)* Multi-device session list and per-device logout.
- [ ] *(v2)* Anomaly detection on suspicious login patterns.
- [ ] *(v2)* 2FA as a supplement for admin accounts.

## 8.12 Abuse-prevention surface

**Auth-specific rate limits** — distinct from the LLM budget limiter in §4.10. Implemented in `middleware/rate_limit.py` but applied only to auth endpoints.

| Endpoint | Bucket | Limit | Key in Redis |
|---|---|---|---|
| `POST /api/auth/login` | per-IP | 20 / day | `rl:login:ip:{ip_hash}:{date}` |
| `POST /api/auth/login` | per-email | 5 / hour | `rl:login:email:{email_lower}:{hour}` |
| `POST /api/auth/verify` | per-token | 10 / hour | `rl:verify:token:{sha256(token)[:16]}:{hour}` |
| `POST /api/auth/verify` | per-IP | 50 / hour | `rl:verify:ip:{ip_hash}:{hour}` |

Exceeded → `429 {"error_code": "rate_limited", "retry_after": N}`.

**Email enumeration defenses:**
1. `POST /api/auth/login` always returns `202 Accepted` with identical body whether the email maps to a user or not.
2. Response timing padded to a floor via `asyncio.sleep(max(0, 0.2 - elapsed))`.
3. Rate-limit rejection happens *before* the user-existence check — attackers cannot amplify via 429 vs 202 timing differences.

**Token-guessing defenses:**
1. 256-bit entropy makes brute-force infeasible.
2. Per-token rate limit of 10/hour caps guessable rate even if entropy were weaker.
3. Tokens expire in 1 hour, consumed-or-expired tokens can't be revived.

**Session-fixation defenses:**
1. Fresh `sid` issued on login, on verify, on guest→auth upgrade.
2. Attacker cannot pre-set a cookie value that will become a valid session after victim authenticates.

**Not protected against in v1 (acknowledged):**
- Targeted phishing (user enters their email into attacker's fake site → attacker requests a real link → user clicks the real link from their real email → attacker was never involved). A real link in your real inbox is always usable. Mitigation is user education; no technical fix is complete.
- Email account takeover (if attacker owns the email, they own DeckGen access). This is an inherent property of email-as-identity and mirrors every password-reset flow in existence.

## 8.13 v2 extension points

- **OAuth login (Google / GitHub / Discord).** Add new endpoints `POST /api/auth/oauth/{provider}` that issue a session after OAuth callback. User row creation uses the same `is_guest=FALSE` path as magic-link. `users` table doesn't need new columns — add a separate `external_auth_identities` table later if multiple OAuth providers per user are supported. Magic-link continues to work alongside.
- **Multi-device session management.** `user_sessions:{user_id}` Redis set is already maintained. v2 adds `GET /api/me/sessions` listing active sessions and `POST /api/me/sessions/logout-all` that iterates the set and `DEL`s each key.
- **Admin.** `users.is_admin BOOLEAN DEFAULT FALSE` is already in the schema. `require_admin` dep is already written. v2 admin routes just use the dep.
- **2FA for admin accounts.** Add a `users.totp_secret VARCHAR(64)` column; a verify step after magic-link challenges for TOTP code if the column is populated. Invisible to non-admin users.
- **Suspicious-login anomaly detection.** Magic-link row records IP + UA. v2 adds a backend check: if a verify comes from a geographically distant IP vs. prior sessions, require an additional step (email confirm "was this you?" before issuing session). All data already collected.


