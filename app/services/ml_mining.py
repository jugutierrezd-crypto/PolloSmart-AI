"""Machine learning and data mining service over PolloSmart's SQLite records.

All queries are strictly read-only and exclude personal identifiable information
(names, phone numbers, addresses, and free-text notes). Methods return structured
dictionaries ready for deterministic auditing, academic evaluation, and LLM tool calls.
"""
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score, silhouette_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from app.database.sqlite import transaction

_BOGOTA = ZoneInfo('America/Bogota')
_PAYDAYS = {1, 2, 15, 16, 30, 31}
_WEEKDAY_NAMES = ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')


def _local(timestamp: str) -> datetime:
    value = datetime.fromisoformat(timestamp)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(_BOGOTA)


def _calendar_features(dates: list[date], start_ordinal: int) -> np.ndarray:
    """Build time-series regression features: trend, day-of-week one-hot, payday, and yearly cycle."""
    rows = []
    for day in dates:
        idx = day.toordinal() - start_ordinal
        dow = [1.0 if day.weekday() == d else 0.0 for d in range(7)]
        payday = 1.0 if day.day in _PAYDAYS else 0.0
        angle = 2.0 * np.pi * (day.timetuple().tm_yday / 365.25)
        rows.append([float(idx), *dow, payday, float(np.sin(angle)), float(np.cos(angle))])
    return np.asarray(rows, dtype=float)


def _label_cluster(row: dict, medians: dict) -> str:
    """Assign a readable business profile name from a cluster's average traits."""
    tags = []
    if row['avg_ticket'] >= medians['avg_ticket'] * 1.25:
        tags.append('Alto ticket')
    elif row['avg_ticket'] <= medians['avg_ticket'] * 0.8:
        tags.append('Ticket bajo')

    if row['frequency'] >= medians['frequency'] * 1.25:
        tags.append('Frecuentes')
    elif row['frequency'] <= medians['frequency'] * 0.7:
        tags.append('Ocasionales')

    if row['weekend_ratio'] >= 0.65:
        tags.append('Fin de semana')
    elif row['weekend_ratio'] <= 0.30:
        tags.append('Entre semana')

    if row['avg_hour'] >= 17.5:
        tags.append('Nocturnos')
    elif row['avg_hour'] <= 14.5:
        tags.append('Almuerzo')

    if row['transfer_ratio'] >= 0.65:
        tags.append('Transferencia')
    elif row['transfer_ratio'] <= 0.30:
        tags.append('Efectivo')

    return ' · '.join(tags[:3]) if tags else 'Perfil equilibrado'


class DataMiningService:
    """Read-only ML and data mining algorithms over SQLite order history."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def anonymized_orders_dataframe(self) -> pd.DataFrame:
        """Load confirmed non-discarded orders into a PII-free DataFrame (Bogotá time)."""
        records = []
        with transaction(self.path, write=False) as db:
            rows = db.execute('''
                SELECT o.id, o.customer_id, o.status, o.payment_method, o.payment_status,
                       o.subtotal, o.delivery_fee, o.discount, o.total, o.created_at,
                       (SELECT min(h.changed_at) FROM order_history h
                        WHERE h.order_id = o.id AND h.new_status = 'EN_ESPERA'
                          AND h.old_status IS NOT NULL) AS confirmed_at,
                       (SELECT max(h.changed_at) FROM order_history h
                        WHERE h.order_id = o.id AND h.new_status = 'COMPLETADO') AS completed_at,
                       EXISTS (SELECT 1 FROM order_history h
                               WHERE h.order_id = o.id AND h.new_status = 'CANCELADO'
                                 AND h.old_status = 'BORRADOR') AS was_discarded,
                       (SELECT coalesce(sum(i.quantity), 0) FROM order_items i
                        WHERE i.order_id = o.id) AS items_count
                FROM orders o
                WHERE o.status <> 'BORRADOR'
                ORDER BY o.id
            ''').fetchall()
        for r in rows:
            if r['was_discarded']:
                continue
            placed = _local(r['confirmed_at'] or r['created_at'])
            completed = _local(r['completed_at']) if r['completed_at'] else None
            records.append({
                'order_id': r['id'],
                'customer_key': f"C{r['customer_id']:04d}",
                'date': placed.date(),
                'year_month': placed.strftime('%Y-%m'),
                'weekday': placed.weekday(),
                'weekday_name': _WEEKDAY_NAMES[placed.weekday()],
                'is_weekend': placed.weekday() >= 4,
                'hour': placed.hour,
                'status': r['status'],
                'completed_date': completed.date() if completed else (placed.date() if r['status'] == 'COMPLETADO' else None),
                'payment_method': r['payment_method'] or 'desconocido',
                'payment_status': r['payment_status'],
                'subtotal': int(r['subtotal']),
                'delivery_fee': int(r['delivery_fee']),
                'discount': int(r['discount']),
                'total': int(r['total']),
                'items_count': int(r['items_count']),
            })
        if not records:
            return pd.DataFrame(columns=[
                'order_id', 'customer_key', 'date', 'year_month', 'weekday', 'weekday_name',
                'is_weekend', 'hour', 'status', 'completed_date', 'payment_method',
                'payment_status', 'subtotal', 'delivery_fee', 'discount', 'total', 'items_count',
            ])
        return pd.DataFrame(records)

    def forecast_demand(self, horizon_days: int = 30) -> dict:
        """Forecast orders and completed sales for the next `horizon_days` using Ridge regression."""
        horizon_days = max(1, min(int(horizon_days), 90))
        df = self.anonymized_orders_dataframe()
        if df.empty:
            return {'status': 'insufficient_data', 'reason': 'No hay pedidos confirmados en la base de datos.'}

        first_day = df['date'].min()
        last_day = df['date'].max()
        span_days = (last_day - first_day).days + 1
        if span_days < 14:
            return {
                'status': 'insufficient_data',
                'reason': f'Se requieren al menos 14 días de historial para pronosticar (hay {span_days}).',
                'history_days': span_days,
            }

        all_days = [first_day + timedelta(days=i) for i in range(span_days)]
        orders_by_day = df.groupby('date')['order_id'].count().to_dict()
        completed_df = df[df['status'] == 'COMPLETADO']
        sales_by_day = completed_df.groupby('completed_date')['total'].sum().to_dict() if not completed_df.empty else {}

        y_orders = np.asarray([float(orders_by_day.get(d, 0)) for d in all_days])
        y_sales = np.asarray([float(sales_by_day.get(d, 0)) for d in all_days])
        X = _calendar_features(all_days, first_day.toordinal())

        # Chronological train/test split (no random shuffling on time series).
        test_days = min(30, max(7, span_days // 5))
        train_days = span_days - test_days
        X_train, X_test = X[:train_days], X[train_days:]
        yo_train, yo_test = y_orders[:train_days], y_orders[train_days:]
        ys_train, ys_test = y_sales[:train_days], y_sales[train_days:]

        orders_pipe = Pipeline([('scaler', StandardScaler()), ('model', Ridge(alpha=1.0))])
        sales_pipe = Pipeline([('scaler', StandardScaler()), ('model', Ridge(alpha=1.0))])

        orders_pipe.fit(X_train, yo_train)
        sales_pipe.fit(X_train, ys_train)
        pred_o_test = np.clip(orders_pipe.predict(X_test), 0.0, None)
        pred_s_test = np.clip(sales_pipe.predict(X_test), 0.0, None)

        nonzero = yo_test > 0
        mape_orders = (
            float(np.mean(np.abs((yo_test[nonzero] - pred_o_test[nonzero]) / yo_test[nonzero])) * 100.0)
            if np.any(nonzero) else None
        )
        r2_orders = float(r2_score(yo_test, pred_o_test)) if np.std(yo_test) > 0 else 0.0

        # Refit on full history to project the next `horizon_days`.
        orders_pipe.fit(X, y_orders)
        sales_pipe.fit(X, y_sales)
        future_days = [last_day + timedelta(days=i) for i in range(1, horizon_days + 1)]
        X_future = _calendar_features(future_days, first_day.toordinal())
        pred_o_future = np.clip(orders_pipe.predict(X_future), 0.0, None)
        pred_s_future = np.clip(sales_pipe.predict(X_future), 0.0, None)

        recent_window = min(horizon_days, span_days)
        recent_orders = int(round(float(np.sum(y_orders[-recent_window:]))))
        recent_sales = int(round(float(np.sum(y_sales[-recent_window:]))))
        projected_orders = int(round(float(np.sum(pred_o_future))))
        projected_sales = int(round(float(np.sum(pred_s_future))))

        wkday_preds = [p for d, p in zip(future_days, pred_o_future) if d.weekday() < 4]
        wkend_preds = [p for d, p in zip(future_days, pred_o_future) if d.weekday() >= 4]

        # Compare projected vs equivalent historical window normalized to same length.
        scaled_recent_orders = recent_orders * (horizon_days / recent_window)
        scaled_recent_sales = recent_sales * (horizon_days / recent_window)
        change_orders = ((projected_orders - scaled_recent_orders) / scaled_recent_orders * 100.0
                         if scaled_recent_orders > 0 else None)
        change_sales = ((projected_sales - scaled_recent_sales) / scaled_recent_sales * 100.0
                        if scaled_recent_sales > 0 else None)

        return {
            'status': 'ok',
            'model': 'StandardScaler + Ridge(alpha=1.0) sobre tendencia lineal, día de semana, quincena y ciclo anual',
            'history_start': first_day.isoformat(),
            'history_end': last_day.isoformat(),
            'history_days': span_days,
            'horizon_days': horizon_days,
            'forecast_start': future_days[0].isoformat(),
            'forecast_end': future_days[-1].isoformat(),
            'predicted_orders': projected_orders,
            'predicted_sales_cop': projected_sales,
            'daily_avg_orders': round(float(np.mean(pred_o_future)), 1),
            'weekday_avg_orders': round(float(np.mean(wkday_preds)), 1) if wkday_preds else None,
            'weekend_avg_orders': round(float(np.mean(wkend_preds)), 1) if wkend_preds else None,
            'last_equivalent_window_days': recent_window,
            'last_window_orders': recent_orders,
            'last_window_sales_cop': recent_sales,
            'change_pct_orders': round(change_orders, 1) if change_orders is not None else None,
            'change_pct_sales': round(change_sales, 1) if change_sales is not None else None,
            'validation': {
                'train_days': train_days,
                'test_days': test_days,
                'orders_mae': round(float(mean_absolute_error(yo_test, pred_o_test)), 2),
                'orders_rmse': round(float(np.sqrt(mean_squared_error(yo_test, pred_o_test))), 2),
                'orders_mape_pct': round(mape_orders, 1) if mape_orders is not None else None,
                'orders_r2': round(r2_orders, 3),
                'sales_mae_cop': int(round(float(mean_absolute_error(ys_test, pred_s_test)))),
                'sales_rmse_cop': int(round(float(np.sqrt(mean_squared_error(ys_test, pred_s_test))))),
            },
        }

    def segment_customers(self, k: int | None = None, max_k: int = 6, min_orders: int = 2) -> dict:
        """Segment customers with StandardScaler + PCA(2) + K-Means (elbow + Silhouette)."""
        df = self.anonymized_orders_dataframe()
        if df.empty:
            return {'status': 'insufficient_data', 'reason': 'No hay pedidos confirmados para segmentar clientes.'}

        agg = df.groupby('customer_key').agg(
            frequency=('order_id', 'count'),
            avg_ticket=('total', 'mean'),
            total_spend=('total', 'sum'),
            transfer_ratio=('payment_method', lambda s: float((s == 'transferencia').mean())),
            weekend_ratio=('is_weekend', 'mean'),
            avg_hour=('hour', 'mean'),
        ).reset_index()

        filtered = agg[agg['frequency'] >= min_orders].copy()
        used_min_orders = min_orders
        if len(filtered) < 6:
            filtered = agg.copy()
            used_min_orders = 1
        if len(filtered) < 6:
            return {
                'status': 'insufficient_data',
                'reason': f'Se requieren al menos 6 clientes con pedidos para segmentar (hay {len(filtered)}).',
                'customers_available': int(len(filtered)),
            }

        feature_cols = ['frequency', 'avg_ticket', 'total_spend', 'transfer_ratio', 'weekend_ratio', 'avg_hour']
        X_raw = filtered[feature_cols].to_numpy(dtype=float)

        scaler = StandardScaler()
        X_scaled = scaler.fit_transform(X_raw)

        pca = PCA(n_components=2, random_state=42)
        coords = pca.fit_transform(X_scaled)
        var_ratio = [round(float(v) * 100.0, 2) for v in pca.explained_variance_ratio_]

        upper_k = min(max_k, len(filtered) - 1)
        candidates = []
        models = {}
        for k_cand in range(2, upper_k + 1):
            km = KMeans(n_clusters=k_cand, n_init=10, random_state=42)
            labels = km.fit_predict(X_scaled)
            sil = float(silhouette_score(X_scaled, labels))
            candidates.append({
                'k': k_cand,
                'inertia': round(float(km.inertia_), 2),
                'silhouette': round(sil, 4),
            })
            models[k_cand] = (km, labels, sil)

        if k is not None:
            if k not in models:
                return {'status': 'invalid_k', 'reason': f'k debe estar entre 2 y {upper_k}.'}
            chosen_k = k
        else:
            chosen_k = max(candidates, key=lambda c: c['silhouette'])['k']

        _, labels, chosen_sil = models[chosen_k]
        filtered['cluster'] = labels
        filtered['pc1'] = coords[:, 0]
        filtered['pc2'] = coords[:, 1]

        total_revenue = float(filtered['total_spend'].sum()) or 1.0
        total_customers = len(filtered)
        medians = {
            'frequency': float(filtered['frequency'].median()),
            'avg_ticket': float(filtered['avg_ticket'].median()),
        }

        segments = []
        for cid, grp in filtered.groupby('cluster'):
            spend = float(grp['total_spend'].sum())
            stats = {
                'cluster_id': int(cid),
                'customers': int(len(grp)),
                'customers_pct': round(len(grp) / total_customers * 100.0, 1),
                'revenue_cop': int(round(spend)),
                'revenue_pct': round(spend / total_revenue * 100.0, 1),
                'frequency': round(float(grp['frequency'].mean()), 1),
                'avg_ticket': int(round(float(grp['avg_ticket'].mean()))),
                'transfer_ratio': round(float(grp['transfer_ratio'].mean()), 2),
                'weekend_ratio': round(float(grp['weekend_ratio'].mean()), 2),
                'avg_hour': round(float(grp['avg_hour'].mean()), 1),
                'pca_centroid': (round(float(grp['pc1'].mean()), 2), round(float(grp['pc2'].mean()), 2)),
            }
            stats['label'] = _label_cluster(stats, medians)
            segments.append(stats)

        segments.sort(key=lambda s: s['revenue_cop'], reverse=True)
        return {
            'status': 'ok',
            'pipeline': 'StandardScaler -> PCA(2) + KMeans',
            'features': feature_cols,
            'customers_analyzed': total_customers,
            'min_orders_filter': used_min_orders,
            'pca': {
                'pc1_variance_pct': var_ratio[0],
                'pc2_variance_pct': var_ratio[1],
                'cumulative_variance_pct': round(sum(var_ratio), 2),
            },
            'selected_k': chosen_k,
            'silhouette_score': round(chosen_sil, 4),
            'k_evaluation': candidates,
            'segments': segments,
        }

    def mine_purchase_patterns(self, min_support: float = 0.03, top_n: int = 8) -> dict:
        """Discover frequent product associations (market basket) and anomalous demand days."""
        with transaction(self.path, write=False) as db:
            rows = db.execute('''
                SELECT o.id AS order_id, p.name AS product_name
                FROM orders o
                JOIN order_items i ON i.order_id = o.id
                JOIN products p ON p.id = i.product_id
                WHERE o.status <> 'BORRADOR'
                  AND NOT EXISTS (SELECT 1 FROM order_history h
                                  WHERE h.order_id = o.id AND h.new_status = 'CANCELADO'
                                    AND h.old_status = 'BORRADOR')
            ''').fetchall()

        baskets: dict[int, set[str]] = {}
        for r in rows:
            baskets.setdefault(r['order_id'], set()).add(r['product_name'])

        total_baskets = len(baskets)
        if total_baskets == 0:
            return {'status': 'insufficient_data', 'reason': 'No hay pedidos confirmados para analizar patrones.'}

        item_counts = Counter()
        pair_counts = Counter()
        for items in baskets.values():
            for item in items:
                item_counts[item] += 1
            for a, b in combinations(sorted(items), 2):
                pair_counts[(a, b)] += 1

        associations = []
        for (a, b), count in pair_counts.items():
            support = count / total_baskets
            if support < min_support:
                continue
            conf_ab = count / item_counts[a]
            conf_ba = count / item_counts[b]
            lift = support / ((item_counts[a] / total_baskets) * (item_counts[b] / total_baskets))
            associations.append({
                'product_a': a,
                'product_b': b,
                'co_occurrences': count,
                'support_pct': round(support * 100.0, 1),
                'confidence_a_to_b_pct': round(conf_ab * 100.0, 1),
                'confidence_b_to_a_pct': round(conf_ba * 100.0, 1),
                'lift': round(lift, 2),
            })
        associations.sort(key=lambda x: (x['lift'], x['co_occurrences']), reverse=True)

        # Detect anomalous demand days relative to weekday vs. weekend baseline.
        df = self.anonymized_orders_dataframe()
        anomalies = []
        if not df.empty:
            daily = df.groupby(['date', 'is_weekend', 'weekday_name'])['order_id'].count().reset_index(name='orders')
            for is_wkend, grp in daily.groupby('is_weekend'):
                mean = float(grp['orders'].mean())
                std = float(grp['orders'].std(ddof=0))
                if std <= 0:
                    continue
                for _, row in grp.iterrows():
                    z = (float(row['orders']) - mean) / std
                    if abs(z) >= 2.0:
                        anomalies.append({
                            'date': row['date'].isoformat(),
                            'weekday': row['weekday_name'],
                            'kind': 'pico_alto' if z > 0 else 'caida_baja',
                            'orders': int(row['orders']),
                            'expected_avg': round(mean, 1),
                            'z_score': round(z, 2),
                        })
        anomalies.sort(key=lambda x: abs(x['z_score']), reverse=True)

        return {
            'status': 'ok',
            'orders_analyzed': total_baskets,
            'top_associations': associations[:top_n],
            'anomalous_days': anomalies[:top_n],
        }
