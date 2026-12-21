from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Shared declarative base for all Diwan ORM models.

    Import your models into this module so alembic's autogenerate sees them:
        from diwan.db.models import Trade, Zone  # noqa: F401
    """
