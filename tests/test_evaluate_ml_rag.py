"""Tests for the reproducible ML and RAG evaluation script."""
import json
from datetime import date

from scripts import evaluate_ml_rag
from scripts.seed_demo import seed

END = date(2026, 11, 30)


def test_evaluate_ml_rag_cli_and_json_export(tmp_path, capsys):
    db = tmp_path / 'eval_demo.sqlite3'
    out_json = tmp_path / 'report.json'
    seed(db, days=90, end=END, weekday_orders=5, weekend_orders=9, customers=32,
         profile='realistic', seed_value=2026)

    evaluate_ml_rag.main(['--db', str(db), '--horizon', '30', '--json-out', str(out_json)])
    stdout = capsys.readouterr().out
    assert 'Evaluación PolloSmart ML & Agentic RAG' in stdout
    assert 'Pronóstico de demanda' in stdout
    assert 'Segmentación no supervisada' in stdout
    assert 'Silhouette=' in stdout
    assert 'Patrones de compra' in stdout
    assert out_json.is_file()

    saved = json.loads(out_json.read_text(encoding='utf-8'))
    assert saved['knowledge_pdf']['exists'] is True and saved['knowledge_pdf']['pages'] >= 1
    assert saved['forecast']['status'] == 'ok'
    assert saved['segmentation']['status'] == 'ok' and saved['segmentation']['silhouette_score'] > 0.3
    assert saved['patterns']['status'] == 'ok'
