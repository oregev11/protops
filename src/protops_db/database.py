"""protops-db configuration and session setup, sourced entirely from env vars."""

from sqlalchemy import Connection, Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from protops_config.config import DatabaseConfig


def get_database_url() -> str:
    return DatabaseConfig.from_env().url


def make_engine(database_url: str | None = None) -> Engine:
    return create_engine(database_url or get_database_url(), future=True)


def make_session_factory(bind: Engine | Connection) -> sessionmaker[Session]:
    return sessionmaker(bind=bind, autoflush=False, expire_on_commit=False)
