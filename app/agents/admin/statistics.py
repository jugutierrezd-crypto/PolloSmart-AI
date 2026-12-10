"""Read-only data of the Statistics page for the admin assistant.

Every figure comes from `Analytics`; this module only picks, names and trims it. Each result carries its
period, units, source and limitations. No SQL here, no customer data and nothing that writes.
"""
from datetime import date
from pathlib import Path

from app.agents.admin.periods import PeriodError, resolve, today_in_bogota
from app.services.analytics import (Analytics, cancellation_rate, previous_period, profit, ranked_products,
                                    sales_by_category)
from app.services.catalog import Catalog

SOURCE = 'registros de PolloSmart (SQLite)'
WEEKDAYS = ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')
MAX_DAYS = 62  # Longer series keep the most recent days; totals always cover the whole period.


def _percent(ratio):
    return None if ratio is None else round(ratio * 100.0, 1)


class AdminData:
    def __init__(self, db_path: Path | str, *, today: date | None = None):
        self.db_path = Path(db_path)
        self.analytics = Analytics(self.db_path)
        self._today = today

    @property
    def today(self) -> date:
        return self._today or today_in_bogota()

    def _products(self) -> dict[int, dict]:
        return {p['id']: p for p in Catalog(self.db_path).list_products()}

    def product_names(self) -> list[str]:
        return [p['name'] for p in self._products().values()]

    def _meta(self, report, start, end, units, *limitations):
        dates = sorted(report['by_date']) if report else []
        notes = list(limitations)
        if report and report['completeness']['incomplete_order_items']:
            notes.append(f"Hay {report['completeness']['incomplete_order_items']} pedidos enviados con líneas "
                         'incompletas: no se calcula la utilidad.')
        if report and report['completeness']['completion_date_fallbacks']:
            notes.append('A algunos pedidos les falta la fecha de envío: se usa la de creación.')
        return {'period': {'start': start or (dates[0] if dates else None),
                           'end': end or (dates[-1] if dates else None)},
                'units': units, 'source': SOURCE, 'limitations': notes}

    def _line(self, product_id, item, products):
        product = products.get(product_id, {})
        return {'name': product.get('name', f'Producto #{product_id}'), 'category': product.get('category', ''),
                'units': item['quantity'], 'sales_cop': item['item_sales'],
                'gross_margin_cop': item['item_sales'] - item['product_cost']}

    def _guarded(self, build, periodo, fecha_inicio, fecha_fin):
        try:
            start, end = resolve(periodo, fecha_inicio, fecha_fin, today=self.today)
            return build(start, end)
        except PeriodError as error:
            return {'status': 'invalid_period', 'reason': str(error), 'source': SOURCE}

    def resumen_negocio(self, periodo='', fecha_inicio='', fecha_fin='') -> dict:
        def build(start, end):
            report = self.analytics.report(start, end)
            collections = self.analytics.collections(start, end)
            products = self._products()
            totals = report['totals']
            sales, orders = totals['completed_sales'], totals['completed_orders']
            incomplete = report['completeness']['incomplete_order_items']
            gross, net = profit(report)
            peak_hours = sorted(report['demand_by_hour'].items(), key=lambda item: item[1], reverse=True)[:5]
            return {
                **self._meta(report, start, end, 'COP, pedidos, unidades',
                             'Solo cuenta como venta lo enviado y solo los gastos y pagos registrados.'),
                'completed_orders': orders,
                'completed_sales_cop': sales,
                'product_cost_cop': totals['product_cost'],
                'equivalent_chickens': None if incomplete else round(totals['chicken_quarters'] / 4.0, 2),
                'gross_profit_cop': gross,
                'operating_expenses_cop': totals['operating_expenses'],
                'cancellation_costs_cop': totals['cancellation_costs'],
                'net_profit_cop': net,
                'net_margin_pct': _percent(net / sales) if net is not None and sales else None,
                'average_ticket_cop': int(round(sales / orders)) if orders else None,
                'payments_received_cop': totals['payments_received'],
                'refunds_cop': totals['refunds'],
                'collections_due_cop': collections['due'],
                'collections_pending_orders': collections['orders'],
                'cancellation_count': report['cancellation_count'],
                'cancellation_rate_pct': _percent(cancellation_rate(report)),
                'cancelled_value_cop': report['cancelled_value'],
                'orders_by_state': report['by_state'],
                'incomplete_order_items': incomplete,
                'top_products': [self._line(k, v, products) for k, v in ranked_products(report)],
                'top_margin_products': [self._line(k, v, products)
                                        for k, v in ranked_products(report, margin=True)],
                'peak_hours': [{'hour': f'{hour:02d}:00', 'orders': count} for hour, count in peak_hours],
            }

        return self._guarded(build, periodo, fecha_inicio, fecha_fin)

    def cobranza(self, periodo='', fecha_inicio='', fecha_fin='') -> dict:
        def build(start, end):
            found = self.analytics.collections(start, end)
            days = sorted(found['by_day'].items())
            return {
                'period': {'start': start, 'end': end},
                'units': 'COP, pedidos', 'source': SOURCE,
                'limitations': ['Pedidos confirmados y no cancelados sin cobrar del todo, por fecha de '
                                'confirmación. Depende de que registres cada pago.'],
                'due_cop': found['due'],
                'pending_orders': found['orders'],
                'sent_due_cop': found['sent_due'],
                'sent_orders': found['sent_orders'],
                'with_receipt': found['with_receipt'],
                'due_all_dates_cop': self.analytics.collections()['due'],
                'by_method': [{'method': method, 'orders': v['orders'], 'due_cop': v['due']}
                              for method, v in found['by_method'].items()],
                'by_day': [{'date': day, 'method': method, 'orders': v['orders'], 'due_cop': v['due']}
                           for (day, method), v in days[-MAX_DAYS:]],
                'days_omitted': max(0, len(days) - MAX_DAYS),
            }

        return self._guarded(build, periodo, fecha_inicio, fecha_fin)

    def productos(self, periodo='', fecha_inicio='', fecha_fin='') -> dict:
        def build(start, end):
            report = self.analytics.report(start, end)
            products = self._products()
            by_weekday, by_hour = {}, {}
            for (weekday, hour), units in report['sold_by_weekday_hour'].items():
                by_weekday[weekday] = by_weekday.get(weekday, 0) + units
                by_hour[hour] = by_hour.get(hour, 0) + units
            categories = sales_by_category(report, {k: p['category'] for k, p in products.items()})
            totals = report['totals']
            return {
                **self._meta(report, start, end, 'unidades, COP',
                             'Ventas por producto antes de descuentos y domicilio; la ganancia no descuenta '
                             'gastos. La categoría es la actual de la carta.'),
                'units_sold': sum(item['quantity'] for item in report['by_product'].values()),
                'equivalent_chickens': (None if report['completeness']['incomplete_order_items']
                                        else round(totals['chicken_quarters'] / 4.0, 2)),
                'products': [self._line(k, v, products)
                             for k, v in ranked_products(report, len(report['by_product']))],
                'most_profitable': [self._line(k, v, products)
                                    for k, v in ranked_products(report, margin=True)],
                'categories': [{'category': name, 'units': v['quantity'], 'sales_cop': v['item_sales'],
                                'gross_margin_cop': v['gross_margin']} for name, v in categories.items()],
                'units_by_weekday': [{'day': WEEKDAYS[d], 'units': u} for d, u in sorted(by_weekday.items())],
                'units_by_hour': [{'hour': f'{h:02d}:00', 'units': u} for h, u in sorted(by_hour.items())],
            }

        return self._guarded(build, periodo, fecha_inicio, fecha_fin)

    def ventas_por_dia(self, periodo='', fecha_inicio='', fecha_fin='') -> dict:
        def build(start, end):
            report = self.analytics.report(start, end)
            days = [{'date': day, 'completed_orders': v['completed_orders'],
                     'completed_sales_cop': v['completed_sales'], 'payments_received_cop': v['payments_received']}
                    for day, v in report['by_date'].items() if v['completed_orders'] or v['payments_received']]
            return {
                **self._meta(report, start, end, 'COP, pedidos',
                             'Ventas por fecha de envío y pagos por fecha de cobro; no se suman.'),
                'completed_orders': report['totals']['completed_orders'],
                'completed_sales_cop': report['totals']['completed_sales'],
                'payments_received_cop': report['totals']['payments_received'],
                'days': days[-MAX_DAYS:],
                'days_omitted': max(0, len(days) - MAX_DAYS),
            }

        return self._guarded(build, periodo, fecha_inicio, fecha_fin)

    def comparar_periodos(self, periodo='', fecha_inicio='', fecha_fin='') -> dict:
        def figures(start, end):
            report = self.analytics.report(start, end)
            totals = report['totals']
            return {'start': start, 'end': end,
                    'completed_orders': totals['completed_orders'],
                    'completed_sales_cop': totals['completed_sales'],
                    'payments_received_cop': totals['payments_received'],
                    'net_profit_cop': profit(report)[1],
                    'cancellation_count': report['cancellation_count']}

        def build(start, end):
            if not (start and end):
                raise PeriodError('Para comparar elegí un período con inicio y fin, por ejemplo «este mes».')
            before = previous_period(date.fromisoformat(start), date.fromisoformat(end))
            if before is None:
                raise PeriodError('El período anterior queda fuera del calendario.')
            return {
                'period': {'start': start, 'end': end}, 'units': 'COP, pedidos', 'source': SOURCE,
                'limitations': ['Compara con el período anterior de igual duración.'],
                'selected': figures(start, end),
                'previous': figures(*(day.isoformat() for day in before)),
            }

        return self._guarded(build, periodo or ('' if fecha_inicio or fecha_fin else 'ultimos_7_dias'),
                             fecha_inicio, fecha_fin)
