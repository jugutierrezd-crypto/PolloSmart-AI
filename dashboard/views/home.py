"""Turn overview backed by the existing financial report and order read model."""
from datetime import datetime

import pandas as pd
import streamlit as st

from app.services.analytics import Analytics
from dashboard.order_queries import BOGOTA, active_order_count, attention_orders
from dashboard.ui import BRAND, refresh_region, waiting_threshold
from dashboard.views.orders import cop
from dashboard.views.reports import metric_row


def home(path, *, expiry):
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
            st.caption('Sin historial de finalización se usa la fecha de creación del pedido.')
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
            flagged = attention_orders(path, datetime.now(BOGOTA), threshold)
            if not flagged:
                st.info('No hay pedidos activos que requieran atención.')
            for order in flagged:
                reason = 'Solicitud de cancelación pendiente' if order['pending'] else 'Umbral de espera alcanzado'
                order_id = order['id']
                if st.button(f'Ver #{order_id} · {reason}', key=f'attention-{order_id}'):
                    # A fragment cannot update widgets created outside it; apply on the full run.
                    st.session_state.attention_target = order_id
                    st.rerun()

    refresh_region(attention, expiry=expiry, automatic=True)
