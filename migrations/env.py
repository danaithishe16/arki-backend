"""Alembic environment. Uses the app's settings and imports every module's models.

`alembic revision --autogenerate -m "..."` (or `make migration m="..."`) is helped by
`process_revision_directives` below:
- the revision id is the next number (0004, 0005, ...) instead of a random hash, so files sort in order;
- a PostgreSQL schema that does not exist yet is created at the top of upgrade() and dropped at the end
  of downgrade();
- if the models and the database already match, no empty file is written.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from alembic.operations import ops
from alembic.script import ScriptDirectory
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine

import app.db.models  # noqa: F401  (registers all module models on Base.metadata)
from app.core.config import settings
from app.db.base import Base

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)
target_metadata = Base.metadata


def _next_revision_id() -> str:
    """Head '0003' → '0004'. With no migrations yet → '0001'."""
    head = ScriptDirectory.from_config(config).get_current_head()
    return f"{int(head) + 1:04d}" if head and head.isdigit() else "0001"


def process_revision_directives(migration_context, revision, directives) -> None:
    script = directives[0]
    autogenerate = bool(config.cmd_opts and getattr(config.cmd_opts, "autogenerate", False))
    if autogenerate:
        if script.upgrade_ops.is_empty():
            directives[:] = []
            print("No changes in the models: no migration file was written.")
            return
        existing = set(inspect(migration_context.connection).get_schema_names())
        new_schemas = sorted(
            {
                op.schema
                for op in script.upgrade_ops.ops
                if isinstance(op, ops.CreateTableOp) and op.schema and op.schema not in existing
            }
        )
        for schema in reversed(new_schemas):
            script.upgrade_ops.ops.insert(0, ops.ExecuteSQLOp(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
        for schema in new_schemas:
            script.downgrade_ops.ops.append(ops.ExecuteSQLOp(f"DROP SCHEMA IF EXISTS {schema}"))
    if not (config.cmd_opts and getattr(config.cmd_opts, "rev_id", None)):
        script.rev_id = _next_revision_id()


def run_migrations_offline() -> None:
    context.configure(url=settings.database_url, target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_schemas=True,
        process_revision_directives=process_revision_directives,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(settings.database_url)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
