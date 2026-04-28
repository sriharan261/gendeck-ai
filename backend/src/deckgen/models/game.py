from datetime import datetime
from typing import Optional, Any, TYPE_CHECKING
import uuid as _uuid
from sqlalchemy import String, Integer, Text, TIMESTAMP, ForeignKey, CheckConstraint, Index
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from deckgen.models.base import Base

if TYPE_CHECKING:
    from deckgen.models.user import User
    from deckgen.models.turn import Turn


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
        CheckConstraint(
            "jsonb_typeof(card_deck_order_json) = 'array'", name="games_card_order_is_array"
        ),
        CheckConstraint(
            "jsonb_typeof(discard_pile_json) = 'array'", name="games_discard_is_array"
        ),
        CheckConstraint(
            "jsonb_typeof(chapter_titles_json) = 'array'", name="games_chapter_titles_is_array"
        ),
        # Composite indexes from migration — match ix_games_owner_* names exactly
        Index("ix_games_owner_status", "owner_user_id", "status"),
        Index("ix_games_owner_updated", "owner_user_id",
              sa_text("updated_at DESC")),
    )

    id: Mapped[_uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    owner_user_id: Mapped[_uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    phase: Mapped[str] = mapped_column(String(16), nullable=False)

    theme_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    theme_summary: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    theme_input_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=sa_text("'{}'::jsonb"))
    player_name: Mapped[str] = mapped_column(String(40), nullable=False, server_default=sa_text("''"))
    player_class_preference: Mapped[Optional[str]] = mapped_column(String(20))

    chapter: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("1"))
    chapter_title: Mapped[str] = mapped_column(String(120), nullable=False)
    round_number: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("1"))
    turn_number: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))
    current_player_index: Mapped[int] = mapped_column(Integer, nullable=False, server_default=sa_text("0"))

    deck_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    players_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    card_deck_order_json: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    discard_pile_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=sa_text("'[]'::jsonb")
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
        back_populates="game",
        cascade="all, delete-orphan",
        order_by="Turn.turn_number",
    )
