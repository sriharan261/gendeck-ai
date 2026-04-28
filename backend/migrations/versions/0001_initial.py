"""initial

Revision ID: 0001
Revises:
Create Date: 2026-04-27
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ========== users ==========
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("email", sa.String(320), unique=True),
        sa.Column("is_guest", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_admin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("display_name", sa.String(80)),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("deleted_at", postgresql.TIMESTAMP(timezone=True)),
        sa.CheckConstraint(
            "is_guest = TRUE OR email IS NOT NULL",
            name="users_email_required_for_non_guest",
        ),
    )
    op.create_index(
        "ix_users_email_unique",
        "users",
        ["email"],
        unique=True,
        postgresql_where=sa.text("email IS NOT NULL"),
    )
    op.create_index(
        "ix_users_active",
        "users",
        ["id"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    # ========== magic_links ==========
    op.create_table(
        "magic_links",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", postgresql.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("consumed_at", postgresql.TIMESTAMP(timezone=True)),
        sa.Column("ip_address", postgresql.INET()),
        sa.Column("user_agent", sa.Text()),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("expires_at > created_at", name="magic_links_expiry_future"),
    )
    op.create_index("ix_magic_links_token_hash", "magic_links", ["token_hash"])
    op.create_index("ix_magic_links_user_id", "magic_links", ["user_id"])
    op.create_index(
        "ix_magic_links_expires_at",
        "magic_links",
        ["expires_at"],
        postgresql_where=sa.text("consumed_at IS NULL"),
    )

    # ========== games ==========
    op.create_table(
        "games",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "owner_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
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
        sa.Column(
            "discard_pile_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("pending_dice_json", postgresql.JSONB()),
        sa.Column("chapter_titles_json", postgresql.JSONB(), nullable=False),
        sa.Column("theme_input_json", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("player_name", sa.String(40), nullable=False, server_default=""),
        sa.Column("player_class_preference", sa.String(20)),
        sa.Column("winner_id", postgresql.UUID(as_uuid=True)),
        sa.Column("error_message", sa.Text()),
        sa.Column(
            "created_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "status IN ('generating', 'ready', 'active', 'ended', 'failed')",
            name="games_status_values",
        ),
        sa.CheckConstraint(
            "phase IN ('roll', 'card', 'ai_thinking', 'ended')",
            name="games_phase_values",
        ),
        sa.CheckConstraint("chapter >= 1", name="games_chapter_positive"),
        sa.CheckConstraint("round_number >= 1", name="games_round_positive"),
        sa.CheckConstraint("turn_number >= 0", name="games_turn_non_negative"),
        sa.CheckConstraint("jsonb_typeof(deck_json) = 'object'", name="games_deck_is_object"),
        sa.CheckConstraint(
            "jsonb_typeof(players_json) = 'array'", name="games_players_is_array"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(card_deck_order_json) = 'array'", name="games_card_order_is_array"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(discard_pile_json) = 'array'", name="games_discard_is_array"
        ),
        sa.CheckConstraint(
            "jsonb_typeof(chapter_titles_json) = 'array'", name="games_chapter_titles_is_array"
        ),
    )
    op.create_index(
        "ix_games_owner_updated",
        "games",
        ["owner_user_id", sa.text("updated_at DESC")],
    )
    op.create_index("ix_games_owner_status", "games", ["owner_user_id", "status"])

    # ========== turns ==========
    op.create_table(
        "turns",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "game_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("games.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("turn_number", sa.Integer(), nullable=False),
        sa.Column("event_json", postgresql.JSONB(), nullable=False),
        sa.Column(
            "occurred_at",
            postgresql.TIMESTAMP(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("game_id", "turn_number", name="turns_unique_per_game"),
        sa.CheckConstraint(
            "jsonb_typeof(event_json) = 'object'", name="turns_event_is_object"
        ),
        sa.CheckConstraint("turn_number >= 0", name="turns_number_non_negative"),
    )
    op.create_index("ix_turns_game_order", "turns", ["game_id", "turn_number"])


def downgrade() -> None:
    op.drop_table("turns")
    op.drop_table("games")
    op.drop_table("magic_links")
    op.drop_table("users")
