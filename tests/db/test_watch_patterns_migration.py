"""Миграция шаблонов имён для наблюдения: засев значениями по умолчанию, чистый откат."""

import os
import subprocess
from pathlib import Path

import pytest
from app.services.chat_watch_service import DEFAULT_NAME_PATTERNS
from sqlalchemy import create_engine, text
from sqlalchemy.engine.url import make_url

REPO_ROOT = Path(__file__).resolve().parents[2]

_url = make_url(
    os.getenv("TEST_DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/trigger_test")
).set(drivername="postgresql")
ADMIN_URL = _url.set(database="postgres").render_as_string(hide_password=False)
MIGR_DB = "trigger_migr_watch_test"
MIGR_URL = _url.set(database=MIGR_DB).render_as_string(hide_password=False)

PREVIOUS_REVISION = "a6c4e2f8b1d3"


def _alembic(*args: str) -> None:
    env = os.environ.copy()
    env["POSTGRES_URL"] = MIGR_URL
    result = subprocess.run(
        ["uv", "run", "alembic", *args], capture_output=True, text=True, cwd=str(REPO_ROOT), env=env
    )
    assert result.returncode == 0, f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"


@pytest.fixture
def migr_db():
    admin_engine = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{MIGR_DB}"'))
        conn.execute(text(f'CREATE DATABASE "{MIGR_DB}"'))
    admin_engine.dispose()
    yield MIGR_URL
    admin_engine = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{MIGR_DB}"'))
    admin_engine.dispose()


def _columns(conn, table: str) -> set[str]:
    rows = conn.execute(
        text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"), {"t": table}
    )
    return {r[0] for r in rows}


def test_upgrade_seeds_defaults_and_downgrade_drops(migr_db):
    _alembic("upgrade", PREVIOUS_REVISION)
    engine = create_engine(migr_db)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO users (id) VALUES (777)"))

    _alembic("upgrade", "head")
    with engine.begin() as conn:
        rows = conn.execute(text("SELECT pattern, is_enabled FROM watch_name_patterns ORDER BY id")).all()
        flag = conn.execute(text("SELECT can_edit_watch_rules FROM users WHERE id = 777")).scalar()
    assert tuple(r.pattern for r in rows) == DEFAULT_NAME_PATTERNS
    assert all(r.is_enabled for r in rows)
    assert flag is False

    _alembic("downgrade", PREVIOUS_REVISION)
    with engine.begin() as conn:
        assert "can_edit_watch_rules" not in _columns(conn, "users")
        assert _columns(conn, "watch_name_patterns") == set()

    _alembic("upgrade", "head")
    engine.dispose()
