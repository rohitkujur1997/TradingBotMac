from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import URL, create_engine


@contextmanager
def database_session(path: Path):
    """Migrate the local schema before opening an application transaction connection."""
    engine = create_engine(URL.create("sqlite", database=str(path)))
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).with_name("migrations")).replace("%", "%%"))
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        connection = engine.raw_connection()
        try:
            yield connection
        finally:
            connection.close()
    finally:
        engine.dispose()
