from datetime import datetime
from typing import Optional, TYPE_CHECKING
import uuid as _uuid
from sqlalchemy import String, Text, TIMESTAMP, ForeignKey, CheckConstraint, Index
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import UUID, INET
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from deckgen.models.base import Base

if TYPE_CHECKING:
    from deckgen.models.user import User


class MagicLink(Base):
    __tablename__ = "magic_links"
    __table_args__ = (
        CheckConstraint("expires_at > created_at", name="magic_links_expiry_future"),
        Index("ix_magic_links_token_hash", "token_hash"),
        Index("ix_magic_links_user_id", "user_id"),
        # Partial index — only index unconsumed links for expiry cleanup queries
        Index("ix_magic_links_expires_at", "expires_at",
              postgresql_where=sa_text("consumed_at IS NULL")),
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
