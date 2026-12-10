"""Unit tests for the machine learning and data mining service (app/services/ml_mining.py)."""
from datetime import date

import pytest

from app.database.sqlite import initialize
from app.services.ml_mining import DataMiningService
from scripts.seed_demo import seed

END = date(2026, 11, 30)


@pytest.fixture(scope='module')
def realistic_db(tmp_path_factory):
    path = tmp_path_factory.mktemp('ml') / 'realistic_ml.sqlite3'
    seed(path, days=90, end=END, weekday_orders=6, weekend_orders=11, customers=40,
         profile='realistic', seed_value=2026)
    return path


def test_empty_database_returns_insufficient_data_cleanly(tmp_path):
    db = tmp_path / 'empty.sqlite3'
    initialize(db)
    svc = DataMiningService(db)
    assert svc.anonymized_orders_dataframe().empty
    assert svc.forecast_demand()['status'] == 'insufficient_data'
    assert svc.segment_customers()['status'] == 'insufficient_data'
    assert svc.mine_purchase_patterns()['status'] == 'insufficient_data'


def test_short_history_and_few_customers_guardrails(tmp_path):
    db = tmp_path / 'short.sqlite3'
    seed(db, days=5, end=END, weekday_orders=2, weekend_orders=3, customers=5, drafts=2)
    svc = DataMiningService(db)
    fc = svc.forecast_demand(30)
    assert fc['status'] == 'insufficient_data'
    seg = svc.segment_customers()
    assert seg['status'] == 'insufficient_data'


def test_anonymized_dataframe_excludes_pii_and_drafts(realistic_db):
    svc = DataMiningService(realistic_db)
    df = svc.anonymized_orders_dataframe()
    assert not df.empty
    forbidden = {'name', 'customer_name', 'phone', 'customer_phone', 'address', 'notes', 'telegram_id'}
    assert forbidden.isdisjoint(set(df.columns))
    assert 'BORRADOR' not in set(df['status'])
    assert all(k.startswith('C') for k in df['customer_key'].head(10))


def test_forecast_demand_returns_metrics_and_weekend_lift(realistic_db):
    svc = DataMiningService(realistic_db)
    result = svc.forecast_demand(horizon_days=30)
    assert result['status'] == 'ok'
    assert result['horizon_days'] == 30
    assert result['predicted_orders'] > 100
    assert result['predicted_sales_cop'] > 0
    assert result['weekend_avg_orders'] > result['weekday_avg_orders']
    val = result['validation']
    assert val['train_days'] > 0 and val['test_days'] >= 7
    assert val['orders_mae'] >= 0 and val['orders_rmse'] >= val['orders_mae']
    # Horizon clamping guardrail (max 90 days).
    assert svc.forecast_demand(horizon_days=500)['horizon_days'] == 90


def test_segment_customers_runs_pca_and_kmeans_with_good_separation(realistic_db):
    svc = DataMiningService(realistic_db)
    result = svc.segment_customers(max_k=6)
    assert result['status'] == 'ok'
    assert result['customers_analyzed'] >= 20
    assert 0 < result['pca']['cumulative_variance_pct'] <= 100.0
    assert result['selected_k'] in range(2, 7)
    assert result['silhouette_score'] > 0.35
    assert len(result['k_evaluation']) == 5
    assert sum(seg['customers'] for seg in result['segments']) == result['customers_analyzed']
    assert abs(sum(seg['revenue_pct'] for seg in result['segments']) - 100.0) <= 0.5
    # Explicit k works and out-of-range k is cleanly rejected.
    forced = svc.segment_customers(k=4)
    assert forced['status'] == 'ok' and forced['selected_k'] == 4 and len(forced['segments']) == 4
    assert svc.segment_customers(k=99)['status'] == 'invalid_k'


def test_mine_purchase_patterns_finds_associations(realistic_db):
    svc = DataMiningService(realistic_db)
    result = svc.mine_purchase_patterns(min_support=0.02, top_n=6)
    assert result['status'] == 'ok'
    assert result['orders_analyzed'] > 100
    assert len(result['top_associations']) >= 1
    top = result['top_associations'][0]
    assert top['lift'] > 1.0
    assert 0 < top['support_pct'] <= 100.0
    assert isinstance(result['anomalous_days'], list)
