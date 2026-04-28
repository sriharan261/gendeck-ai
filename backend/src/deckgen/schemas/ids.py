import uuid
import uuid_utils  # dep: uuid-utils (C-backed, fast)


def uuid_v7() -> uuid.UUID:
    """Time-ordered UUID v7. Used as default_factory on every entity.

    Better index locality in Postgres than v4 because rows inserted
    close in time sort close in the index — substantial perf win for
    the common "latest N games" / "recent turns" queries.
    """
    return uuid.UUID(bytes=uuid_utils.uuid7().bytes)
