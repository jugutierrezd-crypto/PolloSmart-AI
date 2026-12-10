"""Turn overview backed by the existing financial report and order read model."""
from datetime import datetime

import pandas as pd
import streamlit as st

from app.services.analytics import Analytics
from dashboard.order_queries import BOGOTA, active_order_count, attention_orders, new_order_count
from dashboard.ui import BRAND, refresh_region, waiting_threshold
from dashboard.views.orders import attention_reason, cop, request_attention_navigation
from dashboard.views.reports import COMPLETION_FALLBACK_CAPTION, expense_form, metric_row


def home(path, *, expiry, expense_entry=False):
    st.caption('Administración · Medellín, Colombia')
    st.button('Actualizar resumen')
    today = datetime.now(BOGOTA).date()
    report = Analytics(path).report(today, today)
    totals = report['totals']
    sales = totals['completed_sales']
    expenses = totals['operating_expenses']
    losses = totals['cancellation_costs']
    incomplete = report['completeness']['incomplete_order_items']
    net = None if incomplete or not (totals['completed_orders'] or expenses or losses) else (
        sales - totals['product_cost'] - expenses - losses)

    with st.container(border=True):
        st.subheader('Resumen del turno')
        st.caption('Hoy · Bogotá · Ventas completadas en COP · Pedidos activos de todas las fechas')
        metric_row([('Ventas', cop(sales)), ('Utilidad estimada', cop(net)),
                    ('Pedidos activos', active_order_count(path)),
                    ('Pollos equivalentes vendidos', '—' if incomplete else f"{totals['chicken_quarters'] / 4:g}")])
        if incomplete:
            st.warning('Hay líneas históricas incompletas. No se muestran la utilidad ni los pollos equivalentes.')
        if report['completeness']['completion_date_fallbacks']:
            st.caption(COMPLETION_FALLBACK_CAPTION)
        st.caption('La utilidad estimada descuenta costos directos, gastos registrados y costos de cancelación.')
        st.subheader('Ventas por franja')
        if report['by_hour']:
            sales_by_hour = pd.DataFrame([(f'{hour:02d}:00', metrics['completed_sales'])
                                          for hour, metrics in report['by_hour'].items()],
                                         columns=['Hora (Bogotá)', 'Ventas (COP)'])
            st.bar_chart(sales_by_hour, x='Hora (Bogotá)', y='Ventas (COP)', color=BRAND)
        else:
            st.info('No hay ventas completadas para graficar hoy.')

    def attention():
        with st.container(border=True):
            st.subheader('Pedidos que requieren atención')
            threshold = waiting_threshold()
            st.caption(f'Solicitudes activas y pedidos en espera de {threshold} minutos o más.')
            now = datetime.now(BOGOTA)
            fresh = new_order_count(path, now, threshold)
            if fresh:
                st.warning("1 pedido nuevo espera que lo aceptes en Pedidos." if fresh == 1
                           else f"{fresh} pedidos nuevos esperan que los aceptes en Pedidos.", icon="🆕")
            flagged, total = attention_orders(path, now, threshold)
            if not total:
                st.info('No hay pedidos activos que requieran atención.')
                return
            remaining = total - len(flagged)
            count = '1 pedido requiere atención.' if total == 1 else f'{total} pedidos requieren atención.'
            if remaining:
                count += f' Se muestran {len(flagged)}; {remaining} más en Pedidos.'
            st.caption(count)
            for order in flagged:
                order_id = order['id']
                if st.button(f'Ver #{order_id} · {attention_reason(order)}', key=f'attention-{order_id}'):
                    request_attention_navigation(order_id)
            if remaining and st.button('Ver cola de atención en Pedidos', key='attention-more'):
                request_attention_navigation()

    refresh_region(attention, expiry=expiry, automatic=True)
    if expense_entry:
        # Stays open after saving, so the confirmation is visible.
        with st.expander('Registrar gasto operativo', expanded='expense_notice' in st.session_state):
            expense_form(path, today, heading=False)
