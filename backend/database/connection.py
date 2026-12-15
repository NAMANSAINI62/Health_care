import os
import logging
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from config import settings

logger = logging.getLogger("database")

database_url = settings.DATABASE_URL
if database_url.startswith("postgresql://"):
    database_url = database_url.replace("postgresql://", "postgresql+asyncpg://", 1)

Base = declarative_base()

def get_engine(url: str):
    return create_async_engine(
        url,
        echo=False,
        future=True,
        pool_size=10,
        max_overflow=20,
        pool_pre_ping=True,
        pool_recycle=300,
        connect_args={"statement_cache_size": 0},
    )

engine = get_engine(database_url)
AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

async def init_db_tables():
    """Initializes tables on PostgreSQL database."""
    from sqlalchemy import text
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(
                text(
                    "ALTER TABLE complaints "
                    "ADD COLUMN IF NOT EXISTS user_id INTEGER REFERENCES users(id) ON DELETE CASCADE"
                )
            )
            await conn.execute(
                text(
                    "ALTER TABLE complaints "
                    "ADD COLUMN IF NOT EXISTS extra_fields JSONB DEFAULT '{}'::jsonb"
                )
            )
            await conn.execute(
                text("CREATE INDEX IF NOT EXISTS idx_complaints_user_updated ON complaints (user_id, updated_at DESC)")
            )
            await conn.execute(
                text("CREATE INDEX IF NOT EXISTS idx_chat_complaint_created ON complaint_chat_messages (complaint_id, created_at ASC)")
            )
            await conn.execute(
                text("CREATE INDEX IF NOT EXISTS idx_audit_complaint_changed ON complaint_field_audit (complaint_id, changed_at DESC)")
            )
            # Allow multiple accounts to share the same username while keeping email strictly unique
            await conn.execute(text("ALTER TABLE users DROP CONSTRAINT IF EXISTS users_username_key"))
            await conn.execute(text("DROP INDEX IF EXISTS ix_users_username"))
            await conn.execute(text("CREATE INDEX IF NOT EXISTS ix_users_username ON users (username)"))
        logger.info("PostgreSQL database connected and tables initialized.")
    except Exception as e:
        logger.warning(f"Could not connect to database on startup ({e}). Will retry on incoming requests.")


async def seed_default_qa_manager():
    """Seeds a pre-provisioned QA Manager account from env vars (no public admin signup allowed)."""
    from sqlalchemy.future import select
    from database.models import User
    from auth.security import get_password_hash

    admin_email = os.getenv("ADMIN_EMAIL", "manager@pharma.com").strip().lower()
    admin_password = os.getenv("ADMIN_PASSWORD", "naman@123")
    admin_username = os.getenv("ADMIN_USERNAME", "Naman_Manager")

    try:
        async with AsyncSessionLocal() as session:
            res = await session.execute(select(User).where(User.email == admin_email))
            existing = res.scalars().first()
            if not existing:
                session.add(User(
                    username=admin_username,
                    email=admin_email,
                    hashed_password=get_password_hash(admin_password),
                    role="qa_manager",
                    is_active=True,
                ))
                await session.commit()
                logger.info(f"Seeded default QA Manager account: {admin_email}")
            elif existing.role != "qa_manager":
                existing.role = "qa_manager"
                await session.commit()
    except Exception as e:
        logger.warning(f"Could not seed QA Manager account: {e}")

async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()
