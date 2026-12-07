"""Alembic migration helpers shared by tests, the `migrate` role, and
anything else that needs to run migrations against protops-db."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, make_url


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def alembic_config(repo_root: Path | None = None) -> Config:
    repo_root = repo_root or _default_repo_root()
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "alembic"))
    return cfg


def upgrade_head(repo_root: Path | None = None) -> None:
    command.upgrade(alembic_config(repo_root), "head")


def enable_login(engine: Engine, url: str) -> None:
    """Give the role named in `url` a login with `url`'s password.

    Used by the `migrate` role for CONSOLE_DATABASE_URL: the
    migration creates `protops_console` NOLOGIN; the password is config.
    """
    parsed = make_url(url)
    if not parsed.username or not parsed.password:
        raise ValueError("console URL needs a username and a password")
    with engine.begin() as conn:
        superuser = conn.exec_driver_sql(
            "SELECT rolsuper FROM pg_roles WHERE rolname = %s", (parsed.username,)
        ).scalar_one_or_none()
        if superuser:
            raise ValueError(f"console login {parsed.username!r} is a superuser; it must be least-privilege")
        role = conn.dialect.identifier_preparer.quote(parsed.username)
        # psycopg2 interpolates the password client-side; ALTER ROLE can't take bind params.
        conn.exec_driver_sql(f"ALTER ROLE {role} LOGIN PASSWORD %s", (parsed.password,))
