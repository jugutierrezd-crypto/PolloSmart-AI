"""Catalog maintenance and unit economics."""
import sqlite3

import pandas as pd
import streamlit as st

from app.services.catalog import Catalog
from dashboard.views.orders import cop


def products(path):
    st.caption('La carta del chatbot usa este catálogo. Los pedidos anteriores conservan sus importes.')
    catalog = Catalog(path)
    records = catalog.list_products()
    if records:
        st.dataframe(pd.DataFrame([{'SKU': r['sku'], 'Producto': r['name'], 'Categoría': r['category'],
                                   'Precio': cop(r['price']), 'Costo directo': cop(r['cost']),
                                   'Utilidad unitaria': cop(r['price'] - r['cost']),
                                   'Margen bruto': f"{100 * (r['price'] - r['cost']) / r['price']:.1f} %" if r['price'] else '—',
                                   'Pollos por unidad': r['chicken_quarters'] / 4,
                                   'Activo': 'Sí' if r['available'] else 'No'} for r in records]), hide_index=True)
    if notice := st.session_state.pop('catalog_notice', None):
        st.success(notice)
    # Streamlit resolves selections by their formatted labels, which must be unique.
    option = st.selectbox(
        'Producto para editar', [None, *records],
        format_func=lambda r: 'Crear producto' if r is None else f"#{r['id']} · {r['name']} · {r['sku']}",
    )
    data = option or {}
    with st.form(f"product-{data.get('id', 'new')}"):
        sku = st.text_input('SKU', data.get('sku', ''), disabled=bool(option), max_chars=80)
        name = st.text_input('Nombre', data.get('name', ''), max_chars=160)
        description = st.text_area('Descripción', data.get('description', ''), max_chars=800)
        category = st.text_input('Categoría', data.get('category', ''), max_chars=100)
        a, b, c = st.columns(3)
        price = a.number_input('Precio de venta (COP)', 0, value=data.get('price', 0), step=100)
        cost = b.number_input('Costo directo (COP)', 0, value=data.get('cost', 0), step=100)
        quarters = c.number_input('Cuartos de pollo por unidad', 0, value=data.get('chicken_quarters', 0), step=1)
        available = st.checkbox('Disponible en la carta', value=bool(data.get('available', 1)))
        if st.form_submit_button('Guardar producto', type='primary'):
            fields = dict(name=name, description=description, category=category, price=price,
                          cost=cost, chicken_quarters=quarters, available=available)
            try:
                if option:
                    catalog.update_product(option['id'], **fields)
                else:
                    catalog.create_product(sku=sku, **fields)
            except (ValueError, sqlite3.IntegrityError):
                st.error('No se pudo guardar. Revisá los datos obligatorios y que el SKU no esté repetido.')
            else:
                st.session_state.catalog_notice = 'Producto guardado.'
                st.rerun()
