from datetime import datetime
from typing import Any, TYPE_CHECKING
import uuid as _uuid
from sqlalchemy import Integer, TIMESTAMP, ForeignKey, UniqueConstraint, CheckConstraint, Index
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from deckgen.models.base import Base

if TYPE_CHECKING:
    from deckgen.models.game import Game


class Turn(Base):
    __tablename__ = "turns"
    __table_args__ = (
        UniqueConstraint("game_id", "turn_number", name="turns_unique_per_game"),
        CheckConstraint("jsonb_typeof(event_json) = 'object'", name="turns_event_is_object"),
        CheckConstraint("turn_number >= 0", name="turns_number_non_negative"),
        Index("ix_turns_game_order", "game_id", "turn_number"),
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
