"""
DeckGen RPG v1 — End-to-End API Test Script
============================================
Tests every endpoint in the v1 API surface in dependency order:
  health → ready → auth/login → auth/verify → /me →
  games (create) → deck-stream (SSE) → roll-dice → end-turn → logout

Usage:
  pip install httpx sseclient-py
  python test_deckgen_e2e.py

Environment variables (optional, have defaults for local dev):
  DECKGEN_BASE_URL   — default http://localhost:8000
  DECKGEN_TEST_EMAIL — default test@example.com
  DECKGEN_MAGIC_TOKEN — override magic-link token (skip manual step)
  LOG_LEVEL          — DEBUG | INFO (default INFO)
"""

import os
import sys
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx

# ── Optional SSE support ────────────────────────────────────────────────────
try:
    import sseclient
    HAS_SSE = True
except ImportError:
    HAS_SSE = False

# ════════════════════════════════════════════════════════════════════════════
# Logging setup
# ════════════════════════════════════════════════════════════════════════════

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
LOG_FILE  = f"deckgen_e2e_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}.log"

fmt = logging.Formatter(
    "%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%SZ",
)
fmt.converter = time.gmtime  # always UTC

file_handler   = logging.FileHandler(LOG_FILE, encoding="utf-8")
file_handler.setFormatter(fmt)
stream_handler = logging.StreamHandler(sys.stdout)
stream_handler.setFormatter(fmt)

log = logging.getLogger("deckgen.e2e")
log.setLevel(getattr(logging, LOG_LEVEL, logging.INFO))
log.addHandler(file_handler)
log.addHandler(stream_handler)

# ════════════════════════════════════════════════════════════════════════════
# Config
# ════════════════════════════════════════════════════════════════════════════

BASE_URL    = os.getenv("DECKGEN_BASE_URL",    "http://localhost:8000").rstrip("/")
TEST_EMAIL  = os.getenv("DECKGEN_TEST_EMAIL",  "test@example.com")
MAGIC_TOKEN = os.getenv("DECKGEN_MAGIC_TOKEN", "")       # set to skip manual input
CSRF_HEADER = {"X-Deckgen-Client": "e2e-test-script"}    # per spec §12

# ════════════════════════════════════════════════════════════════════════════
# Helpers
# ════════════════════════════════════════════════════════════════════════════

PASS  = "✅ PASS"
FAIL  = "❌ FAIL"
SKIP  = "⏭  SKIP"
INFO  = "ℹ️  INFO"

results: list[dict] = []


def _log_result(name: str, passed: bool, detail: str = "") -> None:
    status = PASS if passed else FAIL
    msg = f"{status}  [{name}]"
    if detail:
        msg += f"  —  {detail}"
    if passed:
        log.info(msg)
    else:
        log.error(msg)
    results.append({"test": name, "passed": passed, "detail": detail})


def _dump(label: str, data: Any) -> None:
    log.debug("%s\n%s", label, json.dumps(data, indent=2, default=str))


def _request(
    client: httpx.Client,
    method: str,
    path: str,
    *,
    json_body: dict | None = None,
    extra_headers: dict | None = None,
    expected_status: int | list[int] = 200,
    label: str = "",
) -> tuple[bool, httpx.Response]:
    """Make a request, log request/response, return (success, response)."""
    url = f"{BASE_URL}{path}"
    headers = {**(extra_headers or {})}
    label = label or f"{method} {path}"

    log.debug("→ %s  %s  body=%s", method, url, json_body)

    try:
        resp = client.request(method, url, json=json_body, headers=headers)
    except httpx.RequestError as exc:
        log.error("REQUEST FAILED  [%s]: %s", label, exc)
        _log_result(label, False, str(exc))
        return False, None  # type: ignore[return-value]

    log.debug("← %s  %s  body=%s", resp.status_code, label, resp.text[:500])

    expected = [expected_status] if isinstance(expected_status, int) else expected_status
    ok = resp.status_code in expected
    detail = f"HTTP {resp.status_code}"
    if not ok:
        detail += f" (expected {expected})  body={resp.text[:300]}"
    _log_result(label, ok, detail)
    return ok, resp


# ════════════════════════════════════════════════════════════════════════════
# Test groups
# ════════════════════════════════════════════════════════════════════════════

def test_health(client: httpx.Client) -> None:
    log.info("━━━━━━━━  HEALTH / READINESS  ━━━━━━━━")
    _request(client, "GET", "/health", expected_status=200, label="GET /health — liveness")
    _request(client, "GET", "/ready",  expected_status=200, label="GET /ready  — readiness")


def test_auth_login(client: httpx.Client) -> None:
    log.info("━━━━━━━━  AUTH — LOGIN  ━━━━━━━━")

    # Valid email
    ok, _ = _request(
        client, "POST", "/api/auth/login",
        json_body={"email": TEST_EMAIL},
        expected_status=200,
        label="POST /api/auth/login — valid email",
    )
    if ok:
        log.info("%s  Magic-link email sent to %s", INFO, TEST_EMAIL)

    # Bad email (expect 422)
    _request(
        client, "POST", "/api/auth/login",
        json_body={"email": "not-an-email"},
        expected_status=422,
        label="POST /api/auth/login — malformed email → 422",
    )

    # Missing body (expect 422)
    _request(
        client, "POST", "/api/auth/login",
        json_body={},
        expected_status=422,
        label="POST /api/auth/login — missing email → 422",
    )


def test_auth_verify(client: httpx.Client) -> str | None:
    """Returns session cookie value on success, else None."""
    log.info("━━━━━━━━  AUTH — VERIFY  ━━━━━━━━")

    token = MAGIC_TOKEN
    if not token:
        log.info("%s  No DECKGEN_MAGIC_TOKEN set.", INFO)
        log.info("%s  Check your email / server logs and paste the token:", INFO)
        try:
            token = input("  Magic-link token → ").strip()
        except EOFError:
            log.warning("Non-interactive mode — skipping auth/verify and downstream tests.")
            _log_result("POST /api/auth/verify", False, "skipped (no token in env)")
            return None

    if not token:
        _log_result("POST /api/auth/verify", False, "no token provided")
        return None

    # Valid token
    ok, resp = _request(
        client, "POST", "/api/auth/verify",
        json_body={"token": token},
        expected_status=200,
        label="POST /api/auth/verify — valid token",
    )
    if ok:
        _dump("MeResponse", resp.json())
        cookie = resp.cookies.get("deckgen_session")
        if cookie:
            log.info("%s  Session cookie issued: deckgen_session=%.12s…", INFO, cookie)
        return cookie

    # Invalid token (should always work regardless of session state)
    _request(
        client, "POST", "/api/auth/verify",
        json_body={"token": "invalid-token-xyz"},
        expected_status=400,
        label="POST /api/auth/verify — bad token → 400",
    )
    return None


def test_me(client: httpx.Client) -> None:
    log.info("━━━━━━━━  /api/me  ━━━━━━━━")
    ok, resp = _request(
        client, "GET", "/api/me",
        expected_status=200,
        label="GET /api/me — guest or authed",
    )
    if ok:
        _dump("MeResponse", resp.json())


def test_create_game(client: httpx.Client) -> str | None:
    """Returns game_id on success."""
    log.info("━━━━━━━━  GAMES — CREATE  ━━━━━━━━")

    # Valid game creation
    ok, resp = _request(
        client, "POST", "/api/games",
        json_body={"prompt": "A derelict starship orbiting a dying sun"},
        extra_headers=CSRF_HEADER,
        expected_status=202,
        label="POST /api/games — create game",
    )
    if ok:
        body = resp.json()
        _dump("CreateGameResponse", body)
        game_id = body.get("game_id")
        log.info("%s  game_id=%s", INFO, game_id)
        return game_id

    # Missing CSRF header (expect 400 csrf_required)
    _request(
        client, "POST", "/api/games",
        json_body={"prompt": "Should fail"},
        expected_status=400,
        label="POST /api/games — missing CSRF → 400",
    )

    # Missing prompt (expect 422)
    _request(
        client, "POST", "/api/games",
        json_body={},
        extra_headers=CSRF_HEADER,
        expected_status=422,
        label="POST /api/games — missing prompt → 422",
    )

    return None


def test_get_game(client: httpx.Client, game_id: str) -> None:
    log.info("━━━━━━━━  GAMES — GET STATE  ━━━━━━━━")
    ok, resp = _request(
        client, "GET", f"/api/games/{game_id}",
        expected_status=200,
        label=f"GET /api/games/{{id}} — load state",
    )
    if ok:
        _dump("GameStateResponse", resp.json())

    # Unknown game → 404
    fake_id = str(uuid.uuid4())
    _request(
        client, "GET", f"/api/games/{fake_id}",
        expected_status=404,
        label="GET /api/games/unknown-id → 404",
    )


def test_deck_stream(client: httpx.Client, game_id: str) -> None:
    log.info("━━━━━━━━  DECK STREAM (SSE)  ━━━━━━━━")
    url = f"{BASE_URL}/api/games/{game_id}/deck-stream"

    if not HAS_SSE:
        log.warning("%s  sseclient-py not installed — testing SSE via raw HTTP only.", INFO)

    log.info("%s  Opening SSE stream: %s", INFO, url)
    card_count = 0
    received_done = False
    received_error = False

    try:
        # Use a short timeout; generation may take a while in real env
        with client.stream("GET", url, timeout=60.0) as stream_resp:
            log.debug("SSE response status: %s", stream_resp.status_code)
            if stream_resp.status_code != 200:
                _log_result("GET deck-stream — SSE open", False,
                            f"HTTP {stream_resp.status_code}")
                return
            _log_result("GET deck-stream — SSE open", True, "HTTP 200")

            for line in stream_resp.iter_lines():
                if not line:
                    continue
                log.debug("SSE line: %s", line)

                if line.startswith("event: card"):
                    card_count += 1
                    log.info("%s  Card #%d received", INFO, card_count)
                elif line.startswith("event: done"):
                    received_done = True
                    log.info("%s  SSE event:done — generation complete", INFO)
                    break
                elif line.startswith("event: error"):
                    received_error = True
                    log.error("SSE event:error received")
                    break

    except httpx.ReadTimeout:
        log.warning("SSE stream timed out (generation may still be running)")
    except Exception as exc:
        log.error("SSE stream error: %s", exc)

    _log_result("GET deck-stream — card events", card_count > 0,
                f"{card_count} cards received")
    _log_result("GET deck-stream — done event", received_done,
                "event:done received" if received_done else "not received (timeout?)")


def test_roll_dice(client: httpx.Client, game_id: str) -> None:
    log.info("━━━━━━━━  GAMES — ROLL DICE  ━━━━━━━━")

    ok, resp = _request(
        client, "POST", f"/api/games/{game_id}/roll-dice",
        extra_headers=CSRF_HEADER,
        expected_status=[200, 409],   # 409 if wrong phase
        label="POST /api/games/{id}/roll-dice",
    )
    if ok and resp.status_code == 200:
        _dump("RollDiceResponse", resp.json())
    elif resp and resp.status_code == 409:
        log.info("%s  409 invalid_state — game not yet in roll phase (SSE may still be running)", INFO)

    # No CSRF → 400
    _request(
        client, "POST", f"/api/games/{game_id}/roll-dice",
        expected_status=400,
        label="POST roll-dice — missing CSRF → 400",
    )


def test_end_turn(client: httpx.Client, game_id: str) -> None:
    log.info("━━━━━━━━  GAMES — END TURN  ━━━━━━━━")

    ok, resp = _request(
        client, "POST", f"/api/games/{game_id}/end-turn",
        extra_headers=CSRF_HEADER,
        expected_status=[200, 409],   # 409 if not in correct phase
        label="POST /api/games/{id}/end-turn",
    )
    if ok and resp.status_code == 200:
        _dump("EndTurnResponse", resp.json())
        body = resp.json()
        winner = body.get("new_state", {}).get("winner_id")
        if winner:
            log.info("%s  Game over! winner_id=%s", INFO, winner)

    # No CSRF → 400
    _request(
        client, "POST", f"/api/games/{game_id}/end-turn",
        expected_status=400,
        label="POST end-turn — missing CSRF → 400",
    )


def test_logout(client: httpx.Client) -> None:
    log.info("━━━━━━━━  AUTH — LOGOUT  ━━━━━━━━")

    _request(
        client, "POST", "/api/auth/logout",
        extra_headers=CSRF_HEADER,
        expected_status=204,
        label="POST /api/auth/logout — valid",
    )

    # No CSRF → 400
    _request(
        client, "POST", "/api/auth/logout",
        expected_status=400,
        label="POST /api/auth/logout — missing CSRF → 400",
    )


# ════════════════════════════════════════════════════════════════════════════
# Summary
# ════════════════════════════════════════════════════════════════════════════

def print_summary() -> None:
    total  = len(results)
    passed = sum(1 for r in results if r["passed"])
    failed = total - passed

    log.info("━" * 50)
    log.info("SUMMARY  total=%d  passed=%d  failed=%d", total, passed, failed)
    log.info("━" * 50)
    for r in results:
        status = PASS if r["passed"] else FAIL
        log.info("  %s  %s", status, r["test"])
    log.info("━" * 50)
    log.info("Full log written to: %s", LOG_FILE)

    if failed:
        sys.exit(1)


# ════════════════════════════════════════════════════════════════════════════
# Main
# ════════════════════════════════════════════════════════════════════════════

def main() -> None:
    log.info("DeckGen RPG v1 — End-to-End API Test")
    log.info("Target: %s", BASE_URL)
    log.info("Email:  %s", TEST_EMAIL)
    log.info("Log:    %s", LOG_FILE)

    # Persistent cookie jar across all requests
    with httpx.Client(
        base_url=BASE_URL,
        follow_redirects=True,
        timeout=30.0,
        headers={"Content-Type": "application/json"},
    ) as client:

        # ── 1. Health ──────────────────────────────────────────────────────
        test_health(client)

        # ── 2. Auth: login (sends email) ──────────────────────────────────
        test_auth_login(client)

        # ── 3. Auth: verify (get session cookie) ──────────────────────────
        session_cookie = test_auth_verify(client)
        if session_cookie:
            # Inject cookie into client jar for subsequent requests
            client.cookies.set("deckgen_session", session_cookie, domain=None)

        # ── 4. /me ────────────────────────────────────────────────────────
        test_me(client)

        # ── 5. Create game ────────────────────────────────────────────────
        game_id = test_create_game(client)

        if game_id:
            # ── 6. Get game state ──────────────────────────────────────────
            test_get_game(client, game_id)

            # ── 7. SSE deck stream ─────────────────────────────────────────
            test_deck_stream(client, game_id)

            # ── 8. Roll dice ───────────────────────────────────────────────
            test_roll_dice(client, game_id)

            # ── 9. End turn ────────────────────────────────────────────────
            test_end_turn(client, game_id)
        else:
            log.warning("Game creation failed — skipping game-phase tests.")
            for label in ["GET game state", "SSE deck-stream", "roll-dice", "end-turn"]:
                _log_result(label, False, "skipped — no game_id")

        # ── 10. Logout ────────────────────────────────────────────────────
        test_logout(client)

    print_summary()


if __name__ == "__main__":
    main()
