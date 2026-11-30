from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, create_engine, event


def verify_sqlite_backup(path: Path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as backup:
        if backup.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("The SQLite backup failed verification")


def backup_sqlite(source: Path, target: Path):
    target.touch(mode=0o600, exist_ok=False)
    try:
        with (closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as existing,
              closing(sqlite3.connect(target)) as backup):
            existing.backup(backup)
        verify_sqlite_backup(target)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


def expire_pending_overflow(database, table, now, *, limit=250):
    """Keep critical and recent deliveries first while retaining expired audit rows."""
    database.execute(
        f"""UPDATE {table} SET status='expired', updated=?
            WHERE rowid IN (SELECT rowid FROM {table} WHERE status='pending'
                            ORDER BY critical DESC, created DESC, rowid DESC LIMIT -1 OFFSET ?)""",
        (now, limit),
    )


@contextmanager
def database_session(path: Path, *, revision="head"):
    """Migrate the local schema before opening an application transaction connection."""
    engine = create_engine(URL.create("sqlite", database=str(path)))
    @event.listens_for(engine, "connect")
    def sqlite_pragmas(connection, _):
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA journal_mode=WAL").fetchone()
        connection.execute("PRAGMA foreign_keys=ON")

    config = Config()
    config.set_main_option("script_location", str(Path(__file__).with_name("migrations")).replace("%", "%%"))
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            config.attributes["connection"] = connection
            scripts = ScriptDirectory.from_config(config)
            current = MigrationContext.configure(connection).get_current_heads()
            target = scripts.get_revision(revision)
            if current != ((target.revision,) if target else ()):
                has_schema = connection.exec_driver_sql(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' LIMIT 1"
                ).first()
                if has_schema:
                    # The writer lock keeps the verified snapshot at the exact pre-upgrade state.
                    directory = path.parent / "migration-backups"
                    directory.mkdir(mode=0o700, exist_ok=True)
                    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                    backup_sqlite(path, directory / f"{path.stem}-{stamp}-{uuid4().hex}.sqlite")
                command.upgrade(config, revision)
        connection = engine.raw_connection()
        try:
            yield connection
        finally:
            connection.close()
    finally:
        engine.dispose()


@contextmanager
def backend_lock(path: Path):
    """Keep one scanner and migration runner per local database."""
    import fcntl

    path = path.resolve()
    with path.with_name(path.name + ".lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(f"Another Binocular backend owns {path}") from error
        yield
