import sqlite3
import pytest
import database.manager as dbm


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    """Fresh sqlite DB per test by patching database.manager.get_connection."""
    db_file = tmp_path / "test.db"

    def fake_connection():
        conn = sqlite3.connect(db_file)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    monkeypatch.setattr(dbm, "get_connection", fake_connection)
    dbm.init_db()
    yield db_file
