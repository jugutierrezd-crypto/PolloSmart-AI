"""Generate the PolloSmart restaurant policies and commercial guide PDF for RAG ingestion."""
from pathlib import Path
import textwrap

DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / 'docs' / 'knowledge' / 'catalogo_y_politicas.pdf'

SECTIONS = (
    (
        'PolloSmart - Guía Comercial y Políticas del Restaurante',
        (
            'PolloSmart es un restaurante especializado en pollo asado al carbón, combos familiares y '
            'acompañamientos tradicionales con servicio a domicilio en Manizales.',
            'Nota importante sobre precios y disponibilidad: los precios oficiales y los productos '
            'disponibles o agotados se consultan siempre en tiempo real desde la carta viva del sistema. '
            'Este documento describe porciones, recomendaciones, cobertura, horarios, pagos y políticas.',
        ),
    ),
    (
        '1. Horarios de Atención',
        (
            'Lunes a jueves: 11:00 a 21:30 (última toma de pedidos a las 21:15).',
            'Viernes, sábados, domingos y festivos: 11:00 a 22:00 (última toma de pedidos a las 21:45).',
            'Horas pico habituales: almuerzos entre 12:00 y 14:00, y cenas entre 18:30 y 20:30.',
            'Durante horas pico la preparación y el despacho pueden tardar unos minutos adicionales.',
        ),
    ),
    (
        '2. Cobertura de Domicilio',
        (
            'Realizamos entregas a domicilio en Manizales en los sectores de: Palermo, El Cable, Milán, '
            'La Estrella, Centro, Chipre, Alta Suiza, La Sultana, San Jorge, Villa Pilar, La Rambla, '
            'Versalles, Belén y barrios aledaños dentro del perímetro urbano.',
            'No realizamos domicilios fuera del perímetro urbano ni en veredas rurales sin confirmación '
            'previa con administración.',
            'El valor del domicilio se calcula automáticamente al abrir el pedido según la tarifa vigente '
            'del sistema y aparece discriminado en el resumen antes de confirmar.',
        ),
    ),
    (
        '3. Guía de Productos, Porciones y Recomendaciones',
        (
            'Pollo entero: pieza entera asada al carbón, ideal para 3 a 4 personas. Se suele combinar '
            'con porción de papas, porción de arepas y gaseosa familiar.',
            'Medio pollo: media pieza asada al carbón, recomendado para 2 personas o un almuerzo abundante.',
            'Cuarto de pollo: un cuarto de pieza asada al carbón, ideal para 1 persona.',
            'Combo familiar: incluye un pollo entero acompañado para compartir en familia (recomendado '
            'para 4 personas; es nuestra opción principal para reuniones de fin de semana).',
            'Porción de papas: papas en porción individual; acompaña muy bien cualquier pieza de pollo.',
            'Porción de arepas: arepas de maíz blanco asadas, naturalmente libres de gluten (pueden tener '
            'trazas por manipulación en cocina compartida).',
            'Porción de arroz: arroz blanco casero en porción individual (sujeto a disponibilidad diaria).',
            'Gaseosa personal y Gaseosa familiar: bebidas frías para acompañar pedidos individuales o '
            'familiares.',
            'Recomendación para 4 personas sin gaseosa: un Pollo entero o un Combo familiar más una o '
            'dos porciones de papas y arepas.',
            'Recomendación para 2 personas: Medio pollo más una porción de papas o arepas y bebidas a gusto.',
        ),
    ),
    (
        '4. Ingredientes, Salsas y Alérgenos',
        (
            'El pollo se marina con especias naturales (ajo, comino, orégano, sal y limón) y se asa al carbón.',
            'A pedido del cliente en el campo de observaciones se puede solicitar sin salsa, poco condimento '
            'o piezas específicas sujetas a disponibilidad.',
            'Alérgenos: las arepas son de maíz, pero toda la cocina manipula productos con gluten, condimentos '
            'y salsas elaboradas con huevo o lácteos; personas con alergias severas deben indicarlo en las '
            'observaciones antes de confirmar.',
        ),
    ),
    (
        '5. Métodos de Pago y Comprobantes',
        (
            'Aceptamos dos modalidades: Efectivo (se paga al recibir el domicilio) y Transferencia bancaria '
            '(Bancolombia o Nequi según los datos vigentes que se muestran al confirmar el pedido).',
            'El bot nunca cobra automáticamente ni procesa tarjetas en el chat. Todo pedido confirmado '
            'ingresa como pago pendiente hasta que el restaurante verifica la recepción del dinero.',
            'Si se elige transferencia, el cliente puede enviar la foto o PDF del comprobante directamente '
            'en el chat de Telegram; el sistema lo asocia automáticamente a su pedido pendiente.',
        ),
    ),
    (
        '6. Estados del Pedido y Política de Cancelaciones',
        (
            'Todo pedido sigue el flujo: Borrador (carrito sin confirmar) -> En espera (confirmado por el '
            'cliente) -> En preparación (aceptado por cocina) -> Enviado (despachado). Enviado es el '
            'último estado.',
            'El avance puede consultarse en cualquier momento con /estado o preguntando cómo va el pedido.',
            'Cancelaciones: un borrador se puede descartar libremente. Un pedido En espera puede ser '
            'cancelado directamente por el cliente titular. Si ya está En preparación, el cliente envía '
            'una solicitud de cancelación con motivo (una por pedido) y el administrador decide si la '
            'aprueba o la rechaza. Un pedido Enviado no se puede cancelar desde el bot: el cliente debe '
            'comunicarse con el restaurante.',
            'Descuentos y promociones: el bot no aplica cupones arbitrarios ni modifica precios de la carta.',
        ),
    ),
)


def _pdf_escape(text: str) -> str:
    return text.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')


def _build_pages(sections) -> list[list[tuple[int, str]]]:
    """Pack heading/body lines into A4-sized pages."""
    pages: list[list[tuple[int, str]]] = []
    current: list[tuple[int, str]] = []
    max_lines = 44

    def push(size: int, line: str) -> None:
        nonlocal current
        if len(current) >= max_lines:
            pages.append(current)
            current = []
        current.append((size, line))

    for idx, (title, paragraphs) in enumerate(sections):
        if idx > 0:
            push(10, '')
        push(14 if idx == 0 else 12, title)
        push(10, '')
        for paragraph in paragraphs:
            for wrapped in textwrap.wrap(paragraph, width=88):
                push(10, wrapped)
            push(10, '')
    if current:
        pages.append(current)
    return pages


def write_knowledge_pdf(output: Path = DEFAULT_OUTPUT) -> Path:
    """Write a minimal valid PDF 1.4 with real selectable text (extractable by PyPDFLoader)."""
    pages = _build_pages(SECTIONS)
    objects: list[bytes] = []

    def add_obj(data: bytes) -> int:
        objects.append(data)
        return len(objects)

    catalog_id = add_obj(b'')  # 1
    pages_id = add_obj(b'')    # 2
    font_regular_id = add_obj(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>')
    font_bold_id = add_obj(b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>')

    page_ids = []
    for lines in pages:
        stream_ops = ['BT', '50 780 Td']
        y_step = 15
        for size, text in lines:
            font = '/F2' if size >= 12 else '/F1'
            encoded = _pdf_escape(text)
            stream_ops.append(f'{font} {size} Tf')
            if encoded:
                stream_ops.append(f'({encoded}) Tj')
            stream_ops.append(f'0 -{y_step} Td')
        stream_ops.append('ET')
        stream_bytes = '\n'.join(stream_ops).encode('cp1252')
        content_id = add_obj(
            f'<< /Length {len(stream_bytes)} >>\nstream\n'.encode('ascii')
            + stream_bytes
            + b'\nendstream'
        )
        page_id = add_obj(
            f'<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 595 842] '
            f'/Resources << /Font << /F1 {font_regular_id} 0 R /F2 {font_bold_id} 0 R >> >> '
            f'/Contents {content_id} 0 R >>'.encode('ascii')
        )
        page_ids.append(page_id)

    kids = ' '.join(f'{pid} 0 R' for pid in page_ids)
    objects[catalog_id - 1] = f'<< /Type /Catalog /Pages {pages_id} 0 R >>'.encode('ascii')
    objects[pages_id - 1] = f'<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>'.encode('ascii')

    buf = bytearray(b'%PDF-1.4\n')
    offsets = [0]
    for obj_num, body in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f'{obj_num} 0 obj\n'.encode('ascii'))
        buf.extend(body)
        buf.extend(b'\nendobj\n')
    xref_pos = len(buf)
    buf.extend(f'xref\n0 {len(objects) + 1}\n'.encode('ascii'))
    buf.extend(b'0000000000 65535 f \n')
    for off in offsets[1:]:
        buf.extend(f'{off:010d} 00000 n \n'.encode('ascii'))
    buf.extend(
        f'trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n'
        f'startxref\n{xref_pos}\n%%EOF\n'.encode('ascii')
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(bytes(buf))
    return output


if __name__ == '__main__':
    target = write_knowledge_pdf()
    print(f'PDF generado: {target} ({target.stat().st_size} bytes)')
