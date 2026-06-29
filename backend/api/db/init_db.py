"""
Database initialization — supports SQLite (dev), MySQL, PostgreSQL.
Uses Peewee ORM (same as RAGFlow).
"""
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


def get_database():
    """Return a Peewee database instance based on DB_TYPE env var."""
    db_type = os.getenv("DB_TYPE", "sqlite").lower()

    if db_type == "sqlite":
        from peewee import SqliteDatabase
        db_path = os.getenv("DB_PATH", "./data/lt_assistant.db")
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        logger.info(f"Using SQLite: {db_path}")
        return SqliteDatabase(
            db_path,
            pragmas={"journal_mode": "wal", "foreign_keys": 1, "cache_size": -64 * 1000},
        )

    if db_type == "mysql":
        from playhouse.pool import PooledMySQLDatabase
        return PooledMySQLDatabase(
            os.getenv("DB_NAME", "lt_assistant"),
            host=os.getenv("DB_HOST", "localhost"),
            port=int(os.getenv("DB_PORT", 3306)),
            user=os.getenv("DB_USER", "root"),
            password=os.getenv("DB_PASSWORD", ""),
            charset="utf8mb4",
            max_connections=20,
            stale_timeout=300,
        )

    if db_type == "postgresql":
        from playhouse.pool import PooledPostgresqlDatabase
        return PooledPostgresqlDatabase(
            os.getenv("DB_NAME", "lt_assistant"),
            host=os.getenv("DB_HOST", "localhost"),
            port=int(os.getenv("DB_PORT", 5432)),
            user=os.getenv("DB_USER", "postgres"),
            password=os.getenv("DB_PASSWORD", ""),
            max_connections=20,
            stale_timeout=300,
        )

    raise ValueError(f"Unsupported DB_TYPE: {db_type}. Use sqlite | mysql | postgresql")


def init_database():
    """Initialize DB connection and create tables."""
    from api.db import db_models

    db = get_database()
    db_models.DB.initialize(db)

    # Create all tables if they don't exist
    with db_models.DB:
        db_models.DB.create_tables(db_models.ALL_MODELS, safe=True)

    logger.info("Database tables ready")

    # Ensure the default tenant exists (required for document→knowledgebase→tenant JOIN)
    _ensure_default_tenant(db_models)


def _ensure_default_tenant(db_models):
    """Create the 'default' tenant row if it doesn't exist."""
    try:
        from api.db.db_models import Tenant
        exists = Tenant.select().where(Tenant.id == "default").count()
        if not exists:
            Tenant.insert({
                "id": "default",
                "name": "L&T Files Assistant",
                "llm_id": "",
                "embd_id": "",
                "asr_id": "",
                "img2txt_id": "",
                "rerank_id": "",
                "parser_ids": "naive:General,qa:Q&A,resume:Resume,manual:Manual,table:Table,paper:Paper,book:Book,laws:Laws,presentation:Presentation,picture:Picture,one:One,audio:Audio,email:Email,tag:Tag",
                "credit": 512,
                "status": "1",
            }).execute()
            logger.info("Default tenant created")
    except Exception as e:
        logger.warning(f"Could not create default tenant: {e}")
