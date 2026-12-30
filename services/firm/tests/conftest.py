"""Test fixtures.

DB tests run against a throwaway `orion_test` database on the local Supabase
Postgres (never the dev `postgres` database), rebuilt from the migrations in
supabase/migrations once per session.
"""

from __future__ import annotations

import os
from pathlib import Path

# Tests use the Postgres candle store unless a test opts into Parquet explicitly.
os.environ["ORION_CANDLES_DIR"] = ""
os.environ["ORION_SUPABASE_URL"] = ""
os.environ["ORION_AUTH_SECRET"] = ""  # sign-in off unless a test attaches an auth backend

import pytest
from sqlalchemy import create_engine, text

ADMIN_URL = os.environ.get(
    "ORION_TEST_ADMIN_URL", "postgresql+psycopg://postgres:postgres@127.0.0.1:56322/postgres"
)
TEST_DB = os.environ.get("ORION_TEST_DB", "orion_test")  # one per process when parts of the suite run side by side
MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"


@pytest.fixture(scope="session")
def engine():
    admin = create_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f"drop database if exists {TEST_DB} with (force)"))
            conn.execute(text(f"create database {TEST_DB}"))
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"local Postgres unavailable: {exc}")
    finally:
        admin.dispose()

    eng = create_engine(ADMIN_URL.rsplit("/", 1)[0] + f"/{TEST_DB}")
    with eng.begin() as conn:
        for path in sorted(MIGRATIONS.glob("*.sql")):
            conn.exec_driver_sql(path.read_text())
    yield eng
    eng.dispose()


@pytest.fixture
def clean_engine(engine):
    with engine.begin() as conn:
        conn.execute(text(
            "truncate config_versions, config_entities, activity_log, candles, agent_runs, positions, decisions, "
            "account_snapshots, day_halts, journal_entries, app_users, widget_keys, push_subscriptions, lt_orders, lt_theses, lt_screens, lt_holdings, lt_runs, "
            "chain_snapshots, recorder_runs, trd_positions, trd_signals, trd_runs, "
            "chain_snapshots, recorder_runs, sw_positions, sw_signals, sw_runs, cr_funding, cr_positions, cr_signals, cr_runs, "
            "rs_proposals, rs_runs, scan_runs cascade"
        ))
    return engine
