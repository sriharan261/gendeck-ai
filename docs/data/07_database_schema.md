# 07. Database Schema

> [!note] **Section 7 of 17** · [↑ Index](00_README.md) · [← 06. Data Models (Pydantic)](06_data_models.md) · [08. Authentication & Sessions →](08_auth_and_sessions.md)

---

## 7.1 Philosophy

Postgres 16 is the durability boundary: anything that must survive a process restart lives here. Anything ephemeral (sessions, rate limits, stream buffers, caches) lives in Redis.

The schema is **deliberately small** — four tables in v1: `users`, `magic_links`, `games`, `turns`. The strategy for structured data is hybrid: top-level entity metadata lives in typed columns (for indexes and constraints), while Pydantic-shaped blobs live in `JSONB` columns (for flexibility without per-change migrations). This is the pragmatic middle between "normalize everything" (migration hell) and "one big JSONB blob" (unqueryable).

**Rules the schema follows:**

- **Every PK is UUID v7** (`UUID NOT NULL` — generated client-side in Python, not `gen_random_uuid()`, because v7 needs to be time-ordered and Postgres 16 doesn't ship v7 natively yet).
- **Every table has `created_at` and `updated_at`**, both `TIMESTAMPTZ NOT NULL DEFAULT now()`, stored in UTC.
- **Soft delete on `users`** via `deleted_at TIMESTAMPTZ`; hard cascade on `magic_links` (no reason to keep consumed tokens after a user is gone).
- **Enums are stored as `VARCHAR` with `CHECK` constraints**, not Postgres `ENUM` types. Adding a new enum value becomes a constraint-update migration instead of a native `ALTER TYPE`.
- **JSONB columns have `CHECK (jsonb_typeof(column) = 'object')`** (or `'array'` for list-shaped blobs) as a cheap type guard.
- **Indexes are added proactively on known query paths** (see §7.4).

Sessions do not have a Postgres table in v1 — they live in Redis only. If Redis flushes, all users re-authenticate via magic link. This is acceptable for a game product and removes an entire entity from the schema.

## 7.2 Entity-relationship overview

```mermaid
erDiagram
    users ||--o{ magic_links : "has pending/used tokens"
    users ||--o{ games : "owns"
    games ||--o{ turns : "has history"

    users {
        UUID id PK
        EMAIL email UK "nullable for guests"
        BOOL is_guest
        BOOL is_admin
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
        TIMESTAMPTZ deleted_at "soft delete"
    }
    magic_links {
        UUID id PK
        UUID user_id FK
        VARCHAR token_hash UK
        TIMESTAMPTZ expires_at
        TIMESTAMPTZ consumed_at
        TIMESTAMPTZ created_at
    }
    games {
        UUID id PK
        UUID owner_user_id FK
        VARCHAR status
        VARCHAR phase
        TEXT theme_prompt
        VARCHAR theme_summary
        INT chapter
        INT round_number
        INT turn_number
        INT current_player_index
        JSONB deck_json "full GeneratedDeck"
        JSONB players_json "list[Player]"
        JSONB card_deck_order_json "list[UUID] draw order"
        JSONB discard_pile_json "list[UUID]"
        JSONB pending_dice_json "nullable"
        JSONB chapter_titles_json "list[str]"
        VARCHAR chapter_title
        UUID winner_id
        TEXT error_message
        TIMESTAMPTZ created_at
        TIMESTAMPTZ updated_at
    }
    turns {
        UUID id PK
        UUID game_id FK
        INT turn_number
        JSONB event_json "full TurnEvent"
        TIMESTAMPTZ occurred_at
    }
```

## 7.3 `CREATE TABLE` statements

Written as-if you ran them by hand. The initial Alembic migration (§7.8) produces equivalent DDL.

```sql
-- ========== users ==========
CREATE TABLE users (
    id UUID PRIMARY KEY,
    email VARCHAR(320) UNIQUE,                 -- nullable for guests
    is_guest BOOLEAN NOT NULL DEFAULT TRUE,
    is_admin BOOLEAN NOT NULL DEFAULT FALSE,   -- v2 seam: admin tooling
    display_name VARCHAR(80),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ,                    -- soft delete

    CONSTRAINT users_email_required_for_non_guest
        CHECK (is_guest = TRUE OR email IS NOT NULL)
);

COMMENT ON TABLE users IS
    'Every principal has a row — humans and guests alike. '
    'Guests have email=NULL and is_guest=TRUE. On registration, '
    'the guest row is upgraded in place.';

-- ========== magic_links ==========
CREATE TABLE magic_links (
    id UUID PRIMARY KEY,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash VARCHAR(64) NOT NULL UNIQUE,    -- sha256 hex, never store raw token
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ,                   -- single-use; non-null means spent
    ip_address INET,                           -- audit, optional
    user_agent TEXT,                           -- audit, optional
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT magic_links_expiry_future
        CHECK (expires_at > created_at)
);

COMMENT ON TABLE magic_links IS
    'One row per issued magic-link token. Raw token is emailed; '
    'we store only sha256(token) for verification. Single-use: '
    'consumed_at is set at verification, subsequent verifications reject.';

-- ========== games ==========
CREATE TABLE games (
    id UUID PRIMARY KEY,
    owner_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,

    -- Lifecycle
    status VARCHAR(16) NOT NULL,
    phase VARCHAR(16) NOT NULL,

    -- Theme
    theme_prompt TEXT NOT NULL,
    theme_summary VARCHAR(200) NOT NULL,

    -- Progress
    chapter INTEGER NOT NULL DEFAULT 1,
    chapter_title VARCHAR(120) NOT NULL,
    round_number INTEGER NOT NULL DEFAULT 1,
    turn_number INTEGER NOT NULL DEFAULT 0,
    current_player_index INTEGER NOT NULL DEFAULT 0,

    -- Typed-but-flexible content
    deck_json JSONB NOT NULL,                  -- GeneratedDeck
    players_json JSONB NOT NULL,               -- list[Player]
    card_deck_order_json JSONB NOT NULL,       -- list[UUID]
    discard_pile_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    pending_dice_json JSONB,                   -- nullable DiceRoll
    chapter_titles_json JSONB NOT NULL,        -- list[str]

    -- Terminal
    winner_id UUID,                            -- not FK'd: could be a companion, not in users
    error_message TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT games_status_values
        CHECK (status IN ('generating', 'ready', 'active', 'ended', 'failed')),
    CONSTRAINT games_phase_values
        CHECK (phase IN ('roll', 'card', 'ai_thinking', 'ended')),
    CONSTRAINT games_chapter_positive
        CHECK (chapter >= 1),
    CONSTRAINT games_round_positive
        CHECK (round_number >= 1),
    CONSTRAINT games_turn_non_negative
        CHECK (turn_number >= 0),
    CONSTRAINT games_deck_is_object
        CHECK (jsonb_typeof(deck_json) = 'object'),
    CONSTRAINT games_players_is_array
        CHECK (jsonb_typeof(players_json) = 'array'),
    CONSTRAINT games_card_order_is_array
        CHECK (jsonb_typeof(card_deck_order_json) = 'array'),
    CONSTRAINT games_discard_is_array
        CHECK (jsonb_typeof(discard_pile_json) = 'array'),
    CONSTRAINT games_chapter_titles_is_array
        CHECK (jsonb_typeof(chapter_titles_json) = 'array')
);

COMMENT ON TABLE games IS
    'One row per game. Typed top-level columns for anything we query or '
    'index on; JSONB for Pydantic-shaped content (deck, players, etc.). '
    'Whole state is recoverable from this row + its turns rows.';

-- ========== turns ==========
CREATE TABLE turns (
    id UUID PRIMARY KEY,
    game_id UUID NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    turn_number INTEGER NOT NULL,
    event_json JSONB NOT NULL,                 -- full TurnEvent Pydantic shape
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    CONSTRAINT turns_event_is_object
        CHECK (jsonb_typeof(event_json) = 'object'),
    CONSTRAINT turns_number_non_negative
        CHECK (turn_number >= 0),
    CONSTRAINT turns_unique_per_game
        UNIQUE (game_id, turn_number)
);

COMMENT ON TABLE turns IS
    'Turn history, append-only during a game. Each row is one committed '
    'turn (human or AI companion). event_json holds the full TurnEvent. '
    'Useful for replay, debugging, and v2 analytics.';
```

## 7.4 Index catalog

Every index v1 creates, with its purpose.

| Index | Table | Columns | Purpose |
|---|---|---|---|
| `users_pkey` | `users` | `(id)` | Primary key |
| `ix_users_email_unique` | `users` | `(email) WHERE email IS NOT NULL` | Fast lookup by email for magic-link flow. Partial — skips guest rows. |
| `ix_users_active` | `users` | `(id) WHERE deleted_at IS NULL` | Partial, common filter on every auth-gated query |
| `magic_links_pkey` | `magic_links` | `(id)` | Primary key |
| `ix_magic_links_token_hash` | `magic_links` | `(token_hash)` | Primary verification path — must be fast |
| `ix_magic_links_user_id` | `magic_links` | `(user_id)` | Cleanup of per-user pending tokens |
| `ix_magic_links_expires_at` | `magic_links` | `(expires_at) WHERE consumed_at IS NULL` | Periodic cleanup of expired unconsumed tokens |
| `games_pkey` | `games` | `(id)` | Primary key |
| `ix_games_owner_updated` | `games` | `(owner_user_id, updated_at DESC)` | "Resume your games" screen — user's most recent games |
| `ix_games_owner_status` | `games` | `(owner_user_id, status)` | Filter active vs ended games cheaply |
| `turns_pkey` | `turns` | `(id)` | Primary key |
| `ix_turns_game_order` | `turns` | `(game_id, turn_number)` | Loading full turn history for a game |

No JSONB indexes in v1. v2 analytics may add GIN indexes on `games.deck_json` or `turns.event_json` if queries demand it; these are cheap to add later.

## 7.5 Constraint catalog

Explicit summary of everything the DB rejects at write time.

| Constraint | Rejects |
|---|---|
| `users_email_required_for_non_guest` | Non-guest user with `email IS NULL` |
| `users.email UNIQUE` | Duplicate email registration |
| `magic_links.token_hash UNIQUE` | Token-hash collision (astronomically unlikely; extra safety) |
| `magic_links_expiry_future` | Token issued with expiry in the past |
| `games_status_values` | Status not in the known enum set |
| `games_phase_values` | Phase not in the known enum set |
| `games_chapter_positive` | chapter = 0 or negative |
| `games_round_positive` | round = 0 or negative |
| `games_turn_non_negative` | turn_number negative |
| `games_*_is_object` / `games_*_is_array` | JSONB column with wrong top-level shape |
| `turns_unique_per_game` | Two rows for same `(game_id, turn_number)` |
| FK `magic_links.user_id → users.id` with CASCADE | Orphan magic links |
| FK `games.owner_user_id → users.id` with CASCADE | Orphan games (also handles user hard-delete; soft delete doesn't cascade) |
| FK `turns.game_id → games.id` with CASCADE | Orphan turns |

**Note on soft delete interaction.** Setting `users.deleted_at` does NOT cascade to games. Soft-deleted users' games remain. Application-level queries filter via `users.deleted_at IS NULL` on the `ix_users_active` index.

## 7.6 SQLAlchemy ORM models

The Python side — what lives in `backend/src/deckgen/models/`. These are the only places SQLAlchemy types appear in the backend.

```python
# models/base.py
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import UUID, TIMESTAMP, Boolean, Integer, String, Text, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB, INET
from sqlalchemy.sql import func
from datetime import datetime
import uuid as _uuid


class Base(DeclarativeBase):
    pass
```

```python
# models/user.py
from datetime import datetime
from typing import Optional
import uuid as _uuid
from sqlalchemy import String, Boolean, TIMESTAMP, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from deckgen.models.base import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "is_guest = TRUE OR email IS NOT NULL",
            name="users_email_required_for_non_guest",
        ),
    )

    id: Mapped[_uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    email: Mapped[Optional[str]] = mapped_column(String(320), unique=True)
    is_guest: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    display_name: Mapped[Optional[str]] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False,
        server_default=func.now(), onupdate=func.now(),
    )
    deleted_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP(timezone=True))

    games: Mapped[list["Game"]] = relationship(back_populates="owner", cascade="all, delete-orphan")
    magic_links: Mapped[list["MagicLink"]] = relationship(back_populates="user", cascade="all, delete-orphan")
```

```python
# models/magic_link.py
from datetime import datetime
from typing import Optional
import uuid as _uuid
from sqlalchemy import String, Text, TIMESTAMP, ForeignKey, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID, INET
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from deckgen.models.base import Base


class MagicLink(Base):
    __tablename__ = "magic_links"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="magic_links_expiry_future"),
    )

    id: Mapped[_uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    user_id: Mapped[_uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(TIMESTAMP(timezone=True), nullable=False)
    consumed_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP(timezone=True))
    ip_address: Mapped[Optional[str]] = mapped_column(INET)
    user_agent: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="magic_links")
```

```python
# models/game.py
from datetime import datetime
from typing import Optional, Any
import uuid as _uuid
from sqlalchemy import String, Integer, Text, TIMESTAMP, ForeignKey, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from deckgen.models.base import Base


class Game(Base):
    __tablename__ = "games"
    __table_args__ = (
        CheckConstraint(
            "status IN ('generating', 'ready', 'active', 'ended', 'failed')",
            name="games_status_values",
        ),
        CheckConstraint(
            "phase IN ('roll', 'card', 'ai_thinking', 'ended')",
            name="games_phase_values",
        ),
        CheckConstraint("chapter >= 1", name="games_chapter_positive"),
        CheckConstraint("round_number >= 1", name="games_round_positive"),
        CheckConstraint("turn_number >= 0", name="games_turn_non_negative"),
        CheckConstraint("jsonb_typeof(deck_json) = 'object'", name="games_deck_is_object"),
        CheckConstraint("jsonb_typeof(players_json) = 'array'", name="games_players_is_array"),
        CheckConstraint("jsonb_typeof(card_deck_order_json) = 'array'", name="games_card_order_is_array"),
        CheckConstraint("jsonb_typeof(discard_pile_json) = 'array'", name="games_discard_is_array"),
        CheckConstraint("jsonb_typeof(chapter_titles_json) = 'array'", name="games_chapter_titles_is_array"),
    )

    id: Mapped[_uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    owner_user_id: Mapped[_uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    phase: Mapped[str] = mapped_column(String(16), nullable=False)

    theme_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    theme_summary: Mapped[str] = mapped_column(String(200), nullable=False)

    chapter: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    chapter_title: Mapped[str] = mapped_column(String(120), nullable=False)
    round_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    turn_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_player_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    deck_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    players_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    card_deck_order_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    discard_pile_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    pending_dice_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB)
    chapter_titles_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)

    winner_id: Mapped[Optional[_uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    error_message: Mapped[Optional[str]] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False,
        server_default=func.now(), onupdate=func.now(),
    )

    owner: Mapped["User"] = relationship(back_populates="games")
    turns: Mapped[list["Turn"]] = relationship(
        back_populates="game", cascade="all, delete-orphan", order_by="Turn.turn_number"
    )
```

```python
# models/turn.py
from datetime import datetime
from typing import Any
import uuid as _uuid
from sqlalchemy import Integer, TIMESTAMP, ForeignKey, UniqueConstraint, CheckConstraint
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func
from deckgen.models.base import Base


class Turn(Base):
    __tablename__ = "turns"
    __table_args__ = (
        UniqueConstraint("game_id", "turn_number", name="turns_unique_per_game"),
        CheckConstraint("jsonb_typeof(event_json) = 'object'", name="turns_event_is_object"),
        CheckConstraint("turn_number >= 0", name="turns_number_non_negative"),
    )

    id: Mapped[_uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    game_id: Mapped[_uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("games.id", ondelete="CASCADE"),
        nullable=False,
    )
    turn_number: Mapped[int] = mapped_column(Integer, nullable=False)
    event_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    game: Mapped["Game"] = relationship(back_populates="turns")
```

## 7.7 Alembic setup

**`backend/alembic.ini`** — minimal, most config lives in `env.py`:

```ini
[alembic]
script_location = migrations
prepend_sys_path = ./src
sqlalchemy.url =                         # empty; env.py reads from env

[loggers]
keys = root,sqlalchemy,alembic
[handlers]
keys = console
[formatters]
keys = generic
[logger_root]
level = WARN
handlers = console
qualname =
[logger_sqlalchemy]
level = WARN
handlers =
qualname = sqlalchemy.engine
[logger_alembic]
level = INFO
handlers =
qualname = alembic
[handler_console]
class = StreamHandler
args = (sys.stderr,)
level = NOTSET
formatter = generic
[formatter_generic]
format = %(levelname)-5.5s [%(name)s] %(message)s
```

**`backend/migrations/env.py`** — async-aware, reads `DATABASE_URL` from env, enables `compare_type=True` so column-type changes are detected:

```python
import asyncio
from logging.config import fileConfig
from sqlalchemy.ext.asyncio import async_engine_from_config
from sqlalchemy import pool
from alembic import context

from deckgen.config import settings         # reads env vars
from deckgen.models.base import Base
from deckgen.models import user, magic_link, game, turn  # noqa — register models

config = context.config
config.set_main_option("sqlalchemy.url", settings.DATABASE_URL)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=settings.DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
```

## 7.8 Initial migration — `0001_initial.py`

Bootstrap migration. Generated by `alembic revision --autogenerate -m "initial"` against an empty database, then hand-reviewed.

```python
"""initial

Revision ID: 0001
Revises:
Create Date: 2025-XX-XX
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", sa.String(320), unique=True),
        sa.Column("is_guest", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("display_name", sa.String(80)),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("deleted_at", postgresql.TIMESTAMP(timezone=True)),
        sa.CheckConstraint("is_guest = TRUE OR email IS NOT NULL", name="users_email_required_for_non_guest"),
    )
    op.create_index(
        "ix_users_email_unique", "users", ["email"], unique=True,
        postgresql_where=sa.text("email IS NOT NULL"),
    )
    op.create_index(
        "ix_users_active", "users", ["id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    op.create_table(
        "magic_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("consumed_at", postgresql.TIMESTAMP(timezone=True)),
        sa.Column("ip_address", postgresql.INET()),
        sa.Column("user_agent", sa.Text()),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("expires_at > created_at", name="magic_links_expiry_future"),
    )
    op.create_index("ix_magic_links_token_hash", "magic_links", ["token_hash"])
    op.create_index("ix_magic_links_user_id", "magic_links", ["user_id"])
    op.create_index(
        "ix_magic_links_expires_at", "magic_links", ["expires_at"],
        postgresql_where=sa.text("consumed_at IS NULL"),
    )

    op.create_table(
        "games",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("owner_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("phase", sa.String(16), nullable=False),
        sa.Column("theme_prompt", sa.Text(), nullable=False),
        sa.Column("theme_summary", sa.String(200), nullable=False),
        sa.Column("chapter", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("chapter_title", sa.String(120), nullable=False),
        sa.Column("round_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("turn_number", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("current_player_index", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("deck_json", postgresql.JSONB(), nullable=False),
        sa.Column("players_json", postgresql.JSONB(), nullable=False),
        sa.Column("card_deck_order_json", postgresql.JSONB(), nullable=False),
        sa.Column("discard_pile_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("pending_dice_json", postgresql.JSONB()),
        sa.Column("chapter_titles_json", postgresql.JSONB(), nullable=False),
        sa.Column("winner_id", postgresql.UUID(as_uuid=True)),
        sa.Column("error_message", sa.Text()),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('generating', 'ready', 'active', 'ended', 'failed')", name="games_status_values"),
        sa.CheckConstraint("phase IN ('roll', 'card', 'ai_thinking', 'ended')", name="games_phase_values"),
        sa.CheckConstraint("chapter >= 1", name="games_chapter_positive"),
        sa.CheckConstraint("round_number >= 1", name="games_round_positive"),
        sa.CheckConstraint("turn_number >= 0", name="games_turn_non_negative"),
        sa.CheckConstraint("jsonb_typeof(deck_json) = 'object'", name="games_deck_is_object"),
        sa.CheckConstraint("jsonb_typeof(players_json) = 'array'", name="games_players_is_array"),
        sa.CheckConstraint("jsonb_typeof(card_deck_order_json) = 'array'", name="games_card_order_is_array"),
        sa.CheckConstraint("jsonb_typeof(discard_pile_json) = 'array'", name="games_discard_is_array"),
        sa.CheckConstraint("jsonb_typeof(chapter_titles_json) = 'array'", name="games_chapter_titles_is_array"),
    )
    op.create_index("ix_games_owner_updated", "games", ["owner_user_id", sa.text("updated_at DESC")])
    op.create_index("ix_games_owner_status", "games", ["owner_user_id", "status"])

    op.create_table(
        "turns",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("game_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("games.id", ondelete="CASCADE"), nullable=False),
        sa.Column("turn_number", sa.Integer(), nullable=False),
        sa.Column("event_json", postgresql.JSONB(), nullable=False),
        sa.Column("occurred_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("game_id", "turn_number", name="turns_unique_per_game"),
        sa.CheckConstraint("jsonb_typeof(event_json) = 'object'", name="turns_event_is_object"),
        sa.CheckConstraint("turn_number >= 0", name="turns_number_non_negative"),
    )
    op.create_index("ix_turns_game_order", "turns", ["game_id", "turn_number"])


def downgrade() -> None:
    op.drop_table("turns")
    op.drop_table("games")
    op.drop_table("magic_links")
    op.drop_table("users")
```

## 7.9 Migration workflow

Every schema change follows the same loop:

1. **Edit the SQLAlchemy model** in `backend/src/deckgen/models/`.
2. **Generate a migration:** `make migration name="descriptive_name"` → runs `alembic revision --autogenerate -m "descriptive_name"`.
3. **Review the generated file.** Autogenerate is close but not perfect. Always check:
   - Is the direction right? (adds, not drops, when you added a column)
   - Are `server_default` values included for `NOT NULL` columns being added to non-empty tables?
   - Does `downgrade()` actually reverse `upgrade()`?
   - Did autogenerate miss a `CheckConstraint` or partial index? (Sometimes it does — hand-add if needed.)
   - For destructive changes (DROP COLUMN, DROP TABLE), is there a data-migration step you actually want to run first?
4. **Test the migration both directions:**
   ```
   make migrate            # upgrade
   alembic downgrade -1    # revert
   make migrate            # reapply — should succeed
   ```
5. **Commit the migration** in the same PR as the model change. Never separate.

**Rules:**
- One logical change per migration. Don't lump "add user column" and "rename games table" together.
- Migrations are **append-only in history**. Never edit a committed migration; always write a new one that patches forward.
- Backward-incompatible migrations (DROP COLUMN used by running code) require a two-deploy sequence: deploy code that doesn't use the column, *then* deploy the migration. In v1 this is a discipline, not tooling.

## 7.10 JSONB schema-evolution discipline

JSONB is the flexibility escape hatch that makes this schema work without migration churn. That flexibility has a cost: the Pydantic shape of blobs inside JSONB columns can drift from what's actually stored in old rows. Rules to stay ahead of this:

**Additive changes (safe, no migration):**
- Adding a new optional field to a Pydantic schema stored in JSONB — `Optional[str] = None` or `list = Field(default_factory=list)`.
- Old rows deserialize fine because the new field has a default. New rows include the field.

**Removal of a field (requires backfill migration):**
- Write a migration that walks existing rows and strips the field: `UPDATE games SET deck_json = deck_json - 'old_field'`.
- Remove from Pydantic schema in the same PR as the migration.
- Two-deploy sequence: deploy migration first (strips field but code still tolerates absence), then deploy code that no longer uses it.

**Type change on an existing field (requires both):**
- Add a Pydantic `@field_validator` that accepts both old and new types and coerces to new during deserialization.
- Write a migration that backfills existing rows to the new type.
- Keep the validator in place for at least one release after the backfill, then remove.

**Rename a field (same as type change with extra care):**
- Validator accepts both names, prefers new.
- Backfill migration renames in JSONB: `UPDATE games SET deck_json = jsonb_set(deck_json - 'old_name', '{new_name}', deck_json->'old_name')`.

**The rule of thumb:** if you wouldn't do it to a typed column without a migration, don't do it to a JSONB blob without one either. JSONB isn't free — it just moves the enforcement from DDL to code review.

## 7.11 Transactional boundaries

Two hot spots in v1 need genuine atomicity.

**Turn commit** — when the human presses "Commit to Story", we need all of this to land or none of it:
- Update `games` row: `turn_number`, `round_number`, `chapter`, `current_player_index`, `players_json` (SP updated), `discard_pile_json`, `card_deck_order_json`, `pending_dice_json=NULL`, possibly `status='ended'` + `winner_id` if game just ended.
- Insert 1 `turns` row for the human's turn.
- Insert N `turns` rows for the AI companions' turns that followed.

```python
# engine/game.py
async def commit_turn(session: AsyncSession, state: GameState) -> None:
    async with session.begin():
        await save_game(session, state)           # UPDATE games
        # Tail turns (not yet persisted) are appended inside save_game
```

If any insert fails mid-way, the game row doesn't advance, so the client retrying is safe.

**Magic-link verification** — the verify endpoint must atomically:
- Mark the magic-link row as consumed (`consumed_at = now()`).
- Ensure the link was not already consumed (read-then-write race).
- Optionally upgrade a guest `users` row to non-guest.
- Create a Redis session (outside the transaction, after commit succeeds).

```python
# auth/magic_link.py
async def verify_token(session: AsyncSession, token: str) -> User:
    token_hash = sha256_hex(token)
    async with session.begin():
        result = await session.execute(
            update(MagicLink)
            .where(
                MagicLink.token_hash == token_hash,
                MagicLink.consumed_at.is_(None),
                MagicLink.expires_at > func.now(),
            )
            .values(consumed_at=func.now())
            .returning(MagicLink.user_id)
        )
        row = result.one_or_none()
        if row is None:
            raise InvalidTokenError()
        user = await session.get_one(User, row[0])
    # Transaction committed. Safe to create Redis session now.
    return user
```

The atomic UPDATE ... WHERE consumed_at IS NULL prevents double-use even under concurrent verification attempts.

**Everywhere else:** the FastAPI-SQLAlchemy middleware provides an implicit per-request session that auto-commits on success and rolls back on exception. Explicit `async with session.begin():` blocks are only for the two cases above.

## 7.12 v2 extension points

Three places the v1 schema anticipates v2 without paying for it now:

**1. Multiplayer — `games.owner_user_id` → `match_participants`.**
v2 adds a new table:
```sql
CREATE TABLE match_participants (
    game_id UUID NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    user_id UUID REFERENCES users(id),     -- NULL for AI seats
    seat_index INT NOT NULL,
    is_ai BOOLEAN NOT NULL,
    joined_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    left_at TIMESTAMPTZ,
    PRIMARY KEY (game_id, seat_index)
);
```
The `games.owner_user_id` column remains — it identifies the game's creator. Ownership queries still work. Migration is ~30 lines: create table, backfill one row per existing game (seat 0, the owner), leave `games.owner_user_id` as-is for compatibility.

**2. Admin tooling — `users.is_admin`.**
Column already present with `DEFAULT FALSE`. v2 admin routes gate on `users.is_admin = TRUE`. Zero migration cost.

**3. Analytics — `turns.event_json`.**
Everything v2 analytics will want is already emitted. The `turn_events` JSONB has: timestamp, player_id, is_human, dice_roll, card_drawn, outcome, story_points_gained. A GIN index on `turns.event_json` + a few JSONB-path queries cover ~90% of anticipated analytics. The remaining 10% (retention, session length, prompt diversity) comes from the structured log stream described in §4.13.

**Not built in v1, explicit for honesty:** no audit table, no user_preferences table, no feature_flags table. When any of those becomes necessary, add them; don't pre-build.


