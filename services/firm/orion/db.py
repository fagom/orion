from functools import lru_cache

from sqlalchemy import Engine, create_engine

from orion.settings import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_pre_ping=True, pool_size=5, max_overflow=5)
