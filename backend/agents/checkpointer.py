import logging
from typing import Optional
from config import settings
from langgraph.checkpoint.memory import MemorySaver

logger = logging.getLogger(__name__)

_checkpointer_cm = None
_checkpointer = None


def _sync_pg_uri(url: str) -> str:
    """Converts SQLAlchemy asyncpg URL to standard postgresql:// URI for psycopg/AsyncPostgresSaver."""
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql://", 1)
    return url


async def init_checkpointer():
    """Initializes LangGraph AsyncPostgresSaver on Supabase PostgreSQL, falling back to MemorySaver."""
    global _checkpointer_cm, _checkpointer
    if _checkpointer is not None:
        return _checkpointer

    pg_uri = _sync_pg_uri(settings.DATABASE_URL)
    try:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

        _checkpointer_cm = AsyncPostgresSaver.from_conn_string(pg_uri)
        _checkpointer = await _checkpointer_cm.__aenter__()
        await _checkpointer.setup()
        logger.info("LangGraph AsyncPostgresSaver initialized and checkpoint tables ready.")
    except Exception as e:
        logger.warning(f"AsyncPostgresSaver unavailable ({e}); falling back to MemorySaver.")
        _checkpointer_cm = None
        _checkpointer = MemorySaver()

    return _checkpointer


def get_checkpointer():
    """Returns the active checkpointer (or MemorySaver if not yet initialized)."""
    global _checkpointer
    if _checkpointer is None:
        _checkpointer = MemorySaver()
    return _checkpointer


async def close_checkpointer():
    """Cleanly closes AsyncPostgresSaver connection pool on shutdown."""
    global _checkpointer_cm, _checkpointer
    if _checkpointer_cm is not None:
        try:
            await _checkpointer_cm.__aexit__(None, None, None)
        except Exception as e:
            logger.warning(f"Error closing AsyncPostgresSaver: {e}")
    _checkpointer_cm = None
    _checkpointer = None
