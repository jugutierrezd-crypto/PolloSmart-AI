"""Deterministic reconstructions of the three independent verifier schedules."""
import os
import sqlite3
from contextlib import closing

import pytest

from app.database.sqlite import initialize


def version(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute('PRAGMA user_version').fetchone()[0]


def make_closed_wal(path):
    initialize(path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('PRAGMA journal_mode = WAL').fetchone() == ('wal',)
        db.execute('PRAGMA user_version = 3')
    assert list(path.parent.iterdir()) == [path]


def test_readiness_cannot_validate_transient_inode(tmp_path, monkeypatch):
    configured = tmp_path / 'configured.sqlite3'
    ready = tmp_path / 'ready.sqlite3'
    parked = tmp_path / 'parked.sqlite3'
    initialize(configured)
    initialize(ready)
    with closing(sqlite3.connect(configured)) as db:
        db.execute('PRAGMA user_version = 4')
    original = configured.stat()
    before = configured.read_bytes(), ready.read_bytes()
    connect = sqlite3.connect

    def swap_at_read_only_open(path, *args, **kwargs):
        if path != f'{configured.as_uri()}?mode=ro':
            return connect(path, *args, **kwargs)
        configured.rename(parked)
        ready.rename(configured)
        try:
            db = connect(path, *args, **kwargs)
            assert db.execute('PRAGMA user_version').fetchone() == (3,)
            return db
        finally:
            configured.rename(ready)
            parked.rename(configured)
            assert os.path.samestat(original, configured.stat())

    monkeypatch.setattr(sqlite3, 'connect', swap_at_read_only_open)
    with pytest.raises(ValueError, match='^Unsupported database schema$'):
        initialize(configured)
    assert (configured.read_bytes(), ready.read_bytes()) == before
    assert os.path.samestat(original, configured.stat())
    assert set(tmp_path.iterdir()) == {configured, ready}


def test_wal_version_cannot_change_between_validation_and_lock_release(tmp_path, monkeypatch):
    path = tmp_path / 'wal.sqlite3'
    make_closed_wal(path)
    connect = sqlite3.connect
    attempts = []

    def try_future_commit():
        with closing(connect(path, timeout=0)) as writer, writer:
            try:
                writer.execute('PRAGMA user_version = 4')
            except sqlite3.OperationalError as error:
                assert error.sqlite_errorcode == sqlite3.SQLITE_BUSY
                attempts.append('blocked')
            else:
                attempts.append('committed')

    class GenerationCursor(sqlite3.Cursor):
        def fetchone(self):
            row = super().fetchone()
            # Capture the value SQLite returned before committing an unseen change.
            try_future_commit()
            return row

    class CheckingConnection(sqlite3.Connection):
        generations = 0
        checked_under_lock = False

        def execute(self, sql, *args):
            if sql == 'PRAGMA main.data_version':
                self.generations += 1
                if self.generations == 2:
                    return self.cursor(factory=GenerationCursor).execute(sql, *args)
            cursor = super().execute(sql, *args)
            if sql == 'PRAGMA user_version' and self.in_transaction:
                self.checked_under_lock = True
            return cursor

        def commit(self):
            if self.checked_under_lock:
                # Attempt the competing commit immediately before SQLite releases our lock.
                try_future_commit()
            return super().commit()

    with monkeypatch.context() as patches:
        patches.setattr(sqlite3, 'connect', lambda *a, **kw: connect(*a, factory=CheckingConnection, **kw))
        assert initialize(path) is None
    assert (attempts, version(path)) == (['blocked'], 3)
    assert list(tmp_path.iterdir()) == [path]


def test_initialize_clean_closed_wal_leaves_no_sidecars(tmp_path):
    path = tmp_path / 'wal.sqlite3'
    make_closed_wal(path)
    before = path.read_bytes()
    assert initialize(path) is None
    assert set(tmp_path.iterdir()) == {path}
    assert path.read_bytes() == before
