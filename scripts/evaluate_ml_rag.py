"""Reproducible evaluation report for PolloSmart's ML models and Agentic RAG pipeline.

Usage:
    python -m scripts.evaluate_ml_rag --db data/pollosmart-demo-ml.sqlite3
    python -m scripts.evaluate_ml_rag --db data/pollosmart-demo-ml.sqlite3 --live-ollama
    python -m scripts.evaluate_ml_rag --db data/pollosmart-demo-ml.sqlite3 --json-out data/eval_report.json
"""
import argparse
import asyncio
import json
from pathlib import Path

from langchain_community.document_loaders import PyPDFLoader

from app.agents.customer.agentic_rag import DEFAULT_PDF
from app.services.ml_mining import DataMiningService


def evaluate_offline(db_path: Path | str, *, horizon_days: int = 30, pdf_path: Path | str = DEFAULT_PDF) -> dict:
    """Compute all deterministic ML metrics and verify the RAG knowledge PDF."""
    svc = DataMiningService(db_path)
    pdf = Path(pdf_path)
    pdf_pages = len(PyPDFLoader(str(pdf)).load()) if pdf.is_file() else 0
    return {
        'database': str(db_path),
        'knowledge_pdf': {'path': str(pdf), 'exists': pdf.is_file(), 'pages': pdf_pages},
        'forecast': svc.forecast_demand(horizon_days=horizon_days),
        'segmentation': svc.segment_customers(max_k=6),
        'patterns': svc.mine_purchase_patterns(top_n=6),
    }


def evaluate_live_ollama(db_path: Path | str, *, pdf_path: Path | str = DEFAULT_PDF) -> dict:
    """Run live checks against local Ollama for both customer Agentic RAG and admin assistant."""
    from app.agents.admin.mining_assistant import AdminMiningAssistant
    from app.agents.customer.agentic_rag import KnowledgeBase, OllamaAgenticRAG
    from app.services.customer_orders import CustomerOrders
    from app.services.restaurant import Restaurant
    from app.telegram_bot.conversations import CustomerConversation

    kb = KnowledgeBase(pdf_path=pdf_path)
    kb.ensure_ready()
    retrieval_checks = {
        'cobertura_palermo': 'Palermo' in kb.search('cobertura domicilio Palermo', k=3),
        'horarios_sabado': '22:00' in kb.search('horario de atención sábados', k=3),
        'cancelaciones': 'cancel' in kb.search('política de cancelaciones pedido', k=3).casefold(),
    }

    async def _customer_checks():
        rag = OllamaAgenticRAG(kb)
        bot = CustomerConversation(CustomerOrders(Restaurant(db_path), 5000), provider=rag)
        out = {}
        for key, prompt in (
            ('coverage_and_hours', '¿Entregan en el barrio Palermo y hasta qué hora atienden los sábados?'),
            ('recommendation_price', '¿Qué me recomendás para 4 personas sin gaseosa y cuánto cuesta?'),
            ('out_of_scope', '¿Cuál es la capital de Francia?'),
        ):
            reply = await bot.respond(999_999_999, {}, message=prompt)
            out[key] = {'text': reply.text, 'buttons': [list(b) for b in reply.buttons]}
        return out

    customer_results = asyncio.run(_customer_checks())
    admin = AdminMiningAssistant(db_path, direct=False)  # This check is about the live model.
    admin_results = {}
    for key, prompt in (
        ('forecast_next_month', '¿Cuántos pedidos se esperan el siguiente mes de acuerdo a los registros?'),
        ('customer_segments', '¿Qué perfiles de clientes tenemos según PCA y K-Means y cuál es el Silhouette Score?'),
        ('out_of_scope', '¿Cuál es la capital de Japón?'),
    ):
        res = admin.ask(prompt)
        admin_results[key] = {
            'in_scope': res['in_scope'],
            'tools': [t['tool'] for t in res['trace']],
            'answer': res['answer'],
        }
    return {
        'retrieval_checks': retrieval_checks,
        'customer_agentic_rag': customer_results,
        'admin_mining_assistant': admin_results,
    }


def format_report(report: dict) -> str:
    """Render a concise human-readable academic evaluation summary."""
    lines = [f"=== Evaluación PolloSmart ML & Agentic RAG ({report['database']}) ==="]
    pdf = report['knowledge_pdf']
    lines.append(f"PDF de conocimiento: {pdf['path']} ({'OK' if pdf['exists'] else 'FALTA'}, {pdf['pages']} páginas)")

    fc = report['forecast']
    lines.append('\n1) Pronóstico de demanda (Ridge · validación cronológica)')
    if fc['status'] != 'ok':
        lines.append(f"   Estado: {fc['status']} — {fc.get('reason', '')}")
    else:
        v = fc['validation']
        lines.append(f"   Historial: {fc['history_start']} a {fc['history_end']} ({fc['history_days']} días)")
        lines.append(
            f"   Próximos {fc['horizon_days']} días ({fc['forecast_start']} a {fc['forecast_end']}): "
            f"{fc['predicted_orders']:,} pedidos ({fc['daily_avg_orders']}/día) · "
            f"${fc['predicted_sales_cop']:,} COP"
        )
        lines.append(
            f"   Validación ({v['train_days']} train / {v['test_days']} test): "
            f"MAE={v['orders_mae']} · RMSE={v['orders_rmse']} · "
            f"MAPE={v['orders_mape_pct']}% · R²={v['orders_r2']}"
        )

    seg = report['segmentation']
    lines.append('\n2) Segmentación no supervisada (StandardScaler -> PCA(2) + KMeans)')
    if seg['status'] != 'ok':
        lines.append(f"   Estado: {seg['status']} — {seg.get('reason', '')}")
    else:
        pca = seg['pca']
        lines.append(
            f"   Clientes analizados: {seg['customers_analyzed']} · "
            f"Varianza PCA: PC1={pca['pc1_variance_pct']}%, PC2={pca['pc2_variance_pct']}%, "
            f"Acumulada={pca['cumulative_variance_pct']}%"
        )
        lines.append(f"   Selección de k: k*={seg['selected_k']} (Silhouette={seg['silhouette_score']})")
        for row in seg['k_evaluation']:
            mark = ' <- elegido' if row['k'] == seg['selected_k'] else ''
            lines.append(f"     k={row['k']} | inercia={row['inertia']:>7.2f} | silhouette={row['silhouette']:.4f}{mark}")
        lines.append('   Perfiles hallados:')
        for s in seg['segments']:
            lines.append(
                f"     - [{s['cluster_id']}] {s['label']}: {s['customers']} clientes ({s['customers_pct']}%) · "
                f"${s['revenue_cop']:,} COP ({s['revenue_pct']}%) · freq={s['frequency']} · "
                f"ticket=${s['avg_ticket']:,} · transf={int(s['transfer_ratio'] * 100)}%"
            )

    pat = report['patterns']
    lines.append('\n3) Patrones de compra y anomalías')
    if pat['status'] != 'ok':
        lines.append(f"   Estado: {pat['status']} — {pat.get('reason', '')}")
    else:
        lines.append(f"   Pedidos analizados: {pat['orders_analyzed']}")
        for assoc in pat['top_associations'][:5]:
            lines.append(
                f"     - {assoc['product_a']} + {assoc['product_b']}: "
                f"n={assoc['co_occurrences']} · soporte={assoc['support_pct']}% · lift={assoc['lift']}"
            )
        lines.append(f"   Días atípicos detectados (|z| >= 2.0): {len(pat['anomalous_days'])}")

    if 'live_ollama' in report:
        live = report['live_ollama']
        lines.append('\n4) Verificación en vivo con Ollama')
        lines.append(f"   RAG ChromaDB checks: {live['retrieval_checks']}")
        lines.append(f"   Bot guardrail fuera de dominio: {live['customer_agentic_rag']['out_of_scope']['text']}")
        lines.append(
            f"   Admin tools usadas (pronóstico): {live['admin_mining_assistant']['forecast_next_month']['tools']}"
        )
        lines.append(
            f"   Admin guardrail fuera de dominio (in_scope): {live['admin_mining_assistant']['out_of_scope']['in_scope']}"
        )

    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description='Evaluación reproducible de ML y Agentic RAG de PolloSmart.')
    parser.add_argument('--db', required=True, help='Ruta de la base SQLite a evaluar.')
    parser.add_argument('--horizon', type=int, default=30, help='Días de pronóstico (por defecto 30).')
    parser.add_argument('--pdf', default=str(DEFAULT_PDF), help='Ruta al PDF de políticas/catálogo.')
    parser.add_argument('--live-ollama', action='store_true', help='Ejecutar también pruebas en vivo con Ollama.')
    parser.add_argument('--json-out', help='Guardar el reporte completo en JSON.')
    args = parser.parse_args(argv)

    report = evaluate_offline(args.db, horizon_days=args.horizon, pdf_path=args.pdf)
    if args.live_ollama:
        report['live_ollama'] = evaluate_live_ollama(args.db, pdf_path=args.pdf)
    print(format_report(report))
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
        print(f'\nReporte JSON guardado en: {out_path}')


if __name__ == '__main__':
    main()
