import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from docs.dashboard import benchmark


@pytest.fixture
def database():
    with TemporaryDirectory() as directory:
        yield Path(directory) / 'synthetic.sqlite3'


def test_mixed_seed_composition(database):
    benchmark.seed_mixed(database)
    with closing(sqlite3.connect(database)) as db:
        groups = db.execute('''SELECT substr(created_at, 1, 10), status, count(*)
                               FROM orders GROUP BY 1, 2 ORDER BY 1, 2''').fetchall()
        assert groups == [(f'2025-01-{day:02}', status, count) for day in range(1, 11)
                          for status, count in [('CANCELADO', 240), ('COMPLETADO', 250),
                                                ('ENVIADO', 5), ('EN_ESPERA', 500), ('EN_PROCESO', 5)]]
        assert db.execute('PRAGMA foreign_key_check').fetchall() == []
        assert db.execute('SELECT count(*), count(DISTINCT order_id) FROM order_items').fetchone() == (10000, 10000)
        assert dict(db.execute('SELECT new_status, count(*) FROM order_history GROUP BY 1')) == {
            'EN_ESPERA': 10000, 'EN_PROCESO': 2600, 'ENVIADO': 2550,
            'COMPLETADO': 2500, 'CANCELADO': 2400,
        }


def test_mixed_workloads_and_validators(database, monkeypatch, capsys):
    benchmark.seed_mixed(database)
    measurements = []
    report_dates = []
    report = benchmark.Analytics.report

    def record_report(self, start, end):
        report_dates.append((start, end))
        return report(self, start, end)

    def check_measurement(label, run, validate):
        result = run()
        assert validate(result), label
        assert not validate(None), label
        if 'History page' in label:
            rows, more = result
            assert not validate((rows[::-1], more))
            assert not validate((rows, not more))
        if 'attention' in label:
            rows, total = result
            assert not validate((rows[:-1], total))
            assert not validate((rows, total - 1))
            assert not validate((rows[::-1], total))
        if 'CSV' in label:
            assert not validate(result.replace('total\n', 'customer_name\n', 1))
            assert not validate(result.replace('42000', 'Synthetic-private-note', 1))
        measurements.append(label)

    monkeypatch.setattr(benchmark.Analytics, 'report', record_report)
    monkeypatch.setattr(benchmark, 'measure', check_measurement)
    benchmark.run_mixed(database)
    assert measurements == [
        'Mixed | Active first page (three lanes)', 'Mixed | Active ID hit', 'Mixed | Active name miss',
        'Mixed | History page 1', 'Mixed | History page 400', 'Mixed | Overdue attention (exact total + first 5 of 5000)',
        'Mixed | Ready initialize', 'Mixed | Ready initialize under writer lock (SQLITE_BUSY, timeout=50 ms)',
        'Mixed | Statistics narrow range (comparison off, 1 report)',
        'Mixed | Statistics narrow range (comparison on, 2 reports)', 'Mixed | History CSV (4900 rows)',
    ]
    assert report_dates == [(date(2025, 1, day), date(2025, 1, day)) for day in (10, 10, 9)]
    plans = [line for line in capsys.readouterr().out.splitlines() if line.startswith('Plan | ')]
    assert Counter(line.split(':', 1)[0] for line in plans) == Counter({
        'Plan | Active first page (each lane)': 1, 'Plan | Active ID hit': 1, 'Plan | Active name miss': 1,
        'Plan | History page 1': 1, 'Plan | History page 400': 1, 'Plan | Overdue attention (exact total + first 5)': 1,
    })
    assert all('SELECT 1 [' in line for line in plans)
    assert sum('SELECT 2 [' in line for line in plans) == 5  # Four listings fetch items; attention fetches a count and page.


def test_ready_initialize_and_lock_probe_leave_database_unchanged(database):
    benchmark.seed_mixed(database)
    with closing(sqlite3.connect(database)) as db:
        before = list(db.iterdump())
        assert benchmark.ready_initialize(database) is True
        assert benchmark.writer_lock_probe(database) == sqlite3.SQLITE_BUSY
        assert benchmark.ready_initialize(database) is True
        assert db.execute('PRAGMA user_version').fetchone() == (3,)
        assert list(db.iterdump()) == before
        assert list(database.parent.iterdir()) == [database]


def test_v2_lock_probe_then_real_migration(database):
    benchmark.seed_v2(database)
    before = database.read_bytes()
    assert benchmark.writer_lock_probe(database) == sqlite3.SQLITE_BUSY
    assert database.read_bytes() == before
    assert list(database.parent.iterdir()) == [database]
    assert benchmark.migrate_next(iter([database])) == database
    assert benchmark.migration_matches(database)
