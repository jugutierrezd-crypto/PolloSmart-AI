import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from docs.dashboard import benchmark

ROOT = Path(__file__).resolve().parents[1]
LEGACY_LABELS = ['Active first page', 'Active search without a match', 'Today report']
BOARD_LABEL = 'Active board refresh (three columns, first page)'


def test_benchmark_seed_composition():
    with TemporaryDirectory() as directory:
        path = Path(directory) / 'seed.sqlite3'
        benchmark.seed(path)
        with closing(sqlite3.connect(path)) as db:
            assert db.execute('SELECT status, count(*) FROM orders GROUP BY status ORDER BY status').fetchall() == [
                ('COMPLETADO', 5_000), ('EN_ESPERA', 5_000),
            ]
            assert db.execute('''SELECT count(*), count(DISTINCT o.id) FROM orders o
                                 JOIN order_items i ON i.order_id = o.id''').fetchone() == (10_000, 10_000)
            assert db.execute('''SELECT h.new_status, count(*), count(DISTINCT h.order_id)
                                 FROM order_history h JOIN orders o ON o.id = h.order_id
                                 WHERE h.new_status = 'EN_ESPERA'
                                    OR (h.new_status = 'COMPLETADO' AND o.status = 'COMPLETADO')
                                 GROUP BY h.new_status ORDER BY h.new_status''').fetchall() == [
                ('COMPLETADO', 5_000, 5_000), ('EN_ESPERA', 10_000, 10_000),
            ]
            assert db.execute('SELECT count(*) FROM order_history').fetchone() == (15_000,)


def test_benchmark_keeps_legacy_workloads_and_measures_deployed_board(monkeypatch):
    paths = set()
    measured_calls = {}
    calls = []
    query = benchmark.order_page

    def record_query(path, start, end, **kwargs):
        assert path.is_file()
        assert start == end
        paths.add(path)
        calls.append(kwargs)
        return query(path, start, end, **kwargs)

    def check_measurement(label, run, validate):
        calls.clear()
        result = run()
        assert validate(result), label
        measured_calls[label] = calls.copy()
        if label == BOARD_LABEL:
            waiting, preparing, sent = result
            rows, more = waiting
            assert [row['id'] for row in rows] == list(range(1, 24, 2))
            assert more is True and preparing == sent == ([], False)
            # A refresh must reject the legacy order, a truncated page, or a nonempty inactive fixture column.
            assert not validate(((rows[::-1], True), preparing, sent))
            assert not validate(((rows[:-1], True), preparing, sent))
            assert not validate(((rows, False), preparing, sent))
            assert not validate((waiting, waiting, sent))
            assert not validate((waiting, preparing))

    monkeypatch.setattr(benchmark, 'order_page', record_query)
    monkeypatch.setattr(benchmark, 'measure', check_measurement)
    benchmark.run_legacy()

    assert list(measured_calls) == [*LEGACY_LABELS, BOARD_LABEL]
    statuses = ('EN_ESPERA', 'EN_PROCESO', 'ENVIADO')
    assert measured_calls['Active first page'] == [{'statuses': statuses}]
    assert measured_calls['Active search without a match'] == [{'statuses': statuses, 'search': 'does not exist'}]
    assert measured_calls['Today report'] == []
    assert measured_calls[BOARD_LABEL] == [
        {'statuses': (status,), 'size': 12, 'active_board': True} for status in statuses
    ]
    assert len(paths) == 1
    assert not next(iter(paths)).parent.exists()


def test_streamlit_theme_matches_documented_tokens_and_uses_local_font(subtests):
    with (ROOT / '.streamlit/config.toml').open('rb') as config:
        theme = tomllib.load(config)['theme']
    tokens = {}
    for line in (ROOT / 'design/system.md').read_text(encoding='utf-8').splitlines():
        if line.startswith('| `--'):
            _, token, color, *_ = (cell.strip(' `') for cell in line.split('|'))
            assert token not in tokens
            tokens[token] = color

    for setting, token in {
        'primaryColor': '--brand', 'textColor': '--ink',
        'backgroundColor': '--canvas', 'secondaryBackgroundColor': '--surface',
    }.items():
        with subtests.test(setting=setting, token=token):
            assert theme[setting].upper() == tokens[token].upper()
    assert theme['font'] == 'sans serif'
    assert not theme.get('fontFaces'), 'The visual system uses the built-in font without custom font resources'
