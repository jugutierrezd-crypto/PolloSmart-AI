"""Catalog maintenance and unit economics."""
import sqlite3

import pandas as pd
import streamlit as st

from app.services.catalog import Catalog
from dashboard.views.orders import cop

_VISUAL = 'Catálogo visual'
_COMPACT = 'Lista compacta'
_MODE = 'catalog_view_mode'
_MODE_WIDGET = '_catalog_view_mode'
_SELECTION = 'catalog_product_selection'


def _remember_mode():
    st.session_state[_MODE] = st.session_state[_MODE_WIDGET]


def _select_product(product_id):
    st.session_state[_SELECTION] = product_id


def _product_label(record):
    return f"#{record['id']} · {record['name']} · {record['sku']}"


def _availability(record):
    return 'Disponible' if record['available'] else 'Agotado · no aparece en el bot'


def _toggle_stock(catalog, record, label):
    try:
        catalog.update_product(record['id'], available=not record['available'])
    except (ValueError, sqlite3.Error):
        st.session_state.catalog_error = 'No se pudo cambiar la disponibilidad. Podés volver a intentarlo.'
    else:
        st.session_state.catalog_notice = (
            f'{label} volvió a la carta del bot.' if not record['available']
            else f'{label} quedó agotado: el bot deja de ofrecerlo y lo explica si lo piden.')


def _cards(catalog, records, *, paired):
    columns = iter(())
    for index, record in enumerate(records):
        if paired and index % 2 == 0:
            columns = iter(st.columns(2))
        column = next(columns) if paired else st
        with column.container(border=True):
            st.caption('📦 Sin imagen: el catálogo no admite fotos de productos.')
            st.text(record['name'])
            st.text(f"{record['category']} · SKU: {record['sku']}")
            st.text(_availability(record))
            st.text(f"Precio: {cop(record['price'])} · Costo directo: {cop(record['cost'])}")
            st.text(record['description'] or 'Sin descripción')
            # Button labels support Markdown images; catalog text must stay literal.
            label = _product_label(record).replace('\\', '\\\\').replace('!', '\\!').replace('[', '\\[')
            st.button(f'Editar {label}', key=f"catalog-edit-{record['id']}",
                      on_click=_select_product, args=(record['id'],))
            st.button(('✅ Volver a ofrecer ' if not record['available'] else '🚫 Marcar agotado ') + label,
                      key=f"catalog-stock-{record['id']}", on_click=_toggle_stock, args=(catalog, record, label))


def _compact_list(records):
    st.dataframe(pd.DataFrame([{
        'SKU': r['sku'], 'Producto': r['name'], 'Categoría': r['category'],
        'Precio': cop(r['price']), 'Costo directo': cop(r['cost']),
        'Disponibilidad': _availability(r), 'Descripción': r['description'],
        'Utilidad unitaria': cop(r['price'] - r['cost']),
        'Margen bruto': f"{100 * (r['price'] - r['cost']) / r['price']:.1f} %" if r['price'] else '—',
        'Pollos por unidad': r['chicken_quarters'] / 4,
    } for r in records]), hide_index=True, width='stretch')


def _editor(catalog, option):
    data = option or {}
    with st.form(f"product-{data.get('id', 'new')}"):
        sku = st.text_input('SKU', data.get('sku', ''), disabled=bool(option), max_chars=80)
        name = st.text_input('Nombre', data.get('name', ''), max_chars=160)
        category = st.text_input('Categoría', data.get('category', ''), max_chars=100)
        a, b = st.columns(2)
        price = a.number_input('Precio de venta (COP)', 0, value=data.get('price', 0), step=100)
        cost = b.number_input('Costo directo (COP)', 0, value=data.get('cost', 0), step=100)
        available = st.checkbox('Disponible en la carta', value=bool(data.get('available', 1)))
        description = st.text_area('Descripción', data.get('description', ''), max_chars=800)
        quarters = st.number_input('Cuartos de pollo por unidad', 0, value=data.get('chicken_quarters', 0), step=1)
        if st.form_submit_button('Guardar producto', type='primary'):
            fields = dict(name=name, description=description, category=category, price=price,
                          cost=cost, chicken_quarters=quarters, available=available)
            try:
                with st.spinner('Guardando producto…'):
                    if option:
                        catalog.update_product(option['id'], **fields)
                    else:
                        catalog.create_product(sku=sku, **fields)
            except (ValueError, sqlite3.IntegrityError):
                st.error('No se pudo guardar. Revisá los datos obligatorios y que el SKU no esté repetido.')
            except sqlite3.Error:
                st.error('No se pudo guardar en el catálogo. Podés volver a intentarlo.')
            else:
                st.session_state.catalog_notice = 'Producto guardado.'
                st.rerun()


def products(path):
    st.caption('Ajustá lo que vendés y lo que cuesta prepararlo. La carta del chatbot usa este catálogo.')
    st.info('Histórico protegido. Los cambios aplican a pedidos futuros. '
            'Cada línea de un pedido anterior conserva el precio y costo registrados.')
    # Keep a non-widget copy so navigating away does not reset the preference.
    if _MODE_WIDGET not in st.session_state:
        st.session_state[_MODE_WIDGET] = st.session_state.get(_MODE, _VISUAL)
    mode = st.radio('Vista de productos', [_VISUAL, _COMPACT], horizontal=True,
                    key=_MODE_WIDGET, on_change=_remember_mode,
                    help='Usá la lista compacta para administración rápida.')
    catalog = Catalog(path)
    try:
        with st.spinner('Cargando catálogo…'):
            records = catalog.list_products()
    except sqlite3.Error:
        st.error('No se pudo cargar el catálogo. Podés reintentar.')
        st.button('Reintentar carga')  # Clicking reruns the catalog query.
        return

    if error := st.session_state.pop('catalog_error', None):
        st.error(error)
    if notice := st.session_state.pop('catalog_notice', None):
        st.success(notice)
    if not records:
        st.info('Aún no hay productos. Usá «Crear producto» para agregar el primero.')

    by_id = {record['id']: record for record in records}
    if st.session_state.get(_SELECTION) not in by_id:
        st.session_state.pop(_SELECTION, None)
    contextual = st.session_state.get(_SELECTION) is not None
    if contextual:
        catalog_panel, inspector = st.columns([3, 2])
    else:
        catalog_panel, inspector = st.container(), st.container()

    with catalog_panel:
        if records:
            if mode == _VISUAL:
                _cards(catalog, records, paired=not contextual)
            else:
                _compact_list(records)

    with inspector:
        if contextual:
            st.subheader('Inspector de producto')
        selected = st.selectbox(
            'Producto para editar', [None, *by_id], key=_SELECTION,
            format_func=lambda product_id: 'Crear producto' if product_id is None else _product_label(by_id[product_id]),
        )
        if selected is not None:
            st.button('Cerrar edición', on_click=_select_product, args=(None,))
            _editor(catalog, by_id[selected])
        else:
            with st.expander('Crear producto', expanded=not records):
                _editor(catalog, None)
