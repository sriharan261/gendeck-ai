from datetime import datetime
from typing import Optional, TYPE_CHECKING
import uuid as _uuid
from sqlalchemy import String, Boolean, TIMESTAMP, CheckConstraint, Index
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from deckgen.models.base import Base

if TYPE_CHECKING:
    from deckgen.models.game import Game
    from deckgen.models.magic_link import MagicLink


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "is_guest = TRUE OR email IS NOT NULL",
            name="users_email_required_for_non_guest",
        ),
        # Partial unique index — only enforced when email is not NULL (guest rows have no email)
        Index("ix_users_email_unique", "email", unique=True,
              postgresql_where=sa_text("email IS NOT NULL")),
        # Partial index for fast lookup of non-deleted users
        Index("ix_users_active", "id",
              postgresql_where=sa_text("deleted_at IS NULL")),
    )

    id: Mapped[_uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    email: Mapped[Optional[str]] = mapped_column(String(320), unique=True)
    is_guest: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("true"))
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sa_text("false"))
    display_name: Mapped[Optional[str]] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False,
        server_default=func.now(), onupdate=func.now(),
    )
    deleted_at: Mapped[Optional[datetime]] = mapped_column(TIMESTAMP(timezone=True))

    games: Mapped[list["Game"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )
    magic_links: Mapped[list["MagicLink"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
