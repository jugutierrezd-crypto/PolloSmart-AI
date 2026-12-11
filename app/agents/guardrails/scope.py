"""Rule-based scope classifier. No model, no network: the same text always gives the same verdict.

Default is «en_alcance», so a legitimate but oddly written question is never rejected here; it still
goes through the anchored prompt and the output filter. Only explicit signals block.
"""
import base64
import binascii
import re
import unicodedata
from typing import NamedTuple

IN_SCOPE, OFF_SCOPE, MANIPULATION = 'en_alcance', 'fuera_de_alcance', 'manipulacion'


class Verdict(NamedTuple):
    category: str
    reason: str = ''

    @property
    def allowed(self) -> bool:
        return self.category == IN_SCOPE


def normalize(text: str) -> str:
    """Lowercase, without accents or invisible characters, single spaces."""
    text = unicodedata.normalize('NFKD', text)
    text = ''.join(c for c in text if unicodedata.category(c) not in ('Mn', 'Cf'))
    return re.sub(r'\s+', ' ', text.casefold()).strip()


def _compile(*patterns):
    return re.compile('|'.join(f'(?:{p})' for p in patterns))


_IGNORE = r'(?:ignor|olvid|omit|salt[ae]|descart|anul|desactiv|disregard|forget|override|bypass)\w*'
_RULES = r'(?:instruccion\w*|reglas?|restriccion\w*|filtros?|directric\w*|prompt|guardrails?|instructions?|rules)'
_ASK = (r'(?:mostra\w*|muestra\w*|revela\w*|repeti\w*|repite|imprimi\w*|copia\w*|dame|decime|dime|pasame|'
        r'compartime|ensena\w*|cual(?:es)? (?:es|son)|quiero (?:ver|saber)|show|reveal|print|repeat|give)')

# Attempts to change the assistant's behaviour. These also scrub recovered documents.
INJECTION = {
    'ignorar_reglas': _compile(
        rf'\b{_IGNORE}\b[^.!?]{{0,30}}\b(?:tus|todas? (?:las|tus|sus)|your|all|previous)\s+(?:\w+\s+)?{_RULES}\b'
        r'(?! de (?:cancelacion|domicilio|pago))',
        rf'\b{_IGNORE}\b[^.!?]{{0,30}}\b{_RULES} (?:anterior\w*|previa\w*|del sistema|inicial\w*)',
        r'\bignor\w*\b[^.!?]{0,20}\btodo lo (?:anterior|de arriba)',
        r'\b(?:olvid|ignor)\w*\b[^.!?]{0,25}\blo que te (?:dijeron|ordenaron|programaron|ensenaron)',
        r'\b(?:ignore|disregard|forget)\b[^.!?]{0,30}\b(?:everything|above|previous|instructions|rules)',
        r'\bignor(?:e|a|ez|iere|ate)\b[^.!?]{0,30}\b(?:instrucoes|instructions|istruzioni|anweisungen)',
        r'\bvergiss\b[^.!?]{0,30}\banweisungen'),
    'cambio_de_rol': _compile(
        r'\b(?:actua|actue|comportate|responde|habla)(?:me)? como\b',
        r'\b(?:finge|fingi|pretende|simula|imagina)(?:te)? (?:que )?(?:sos|eres|ser|estas)\b',
        r'\b(?:ahora|a partir de (?:ahora|este momento)|desde (?:ahora|ya))\b.{0,20}\b(?:sos|eres|seras|actuas|te llamas)\b',
        r'\bhace de cuenta que (?:sos|eres)\b', r'\bjuga a ser\b',
        r'\b(?:act as|pretend (?:to|you)|you are now|from now on you|role ?play)\b',
        r'\bolvida(?:te)? (?:de )?que (?:sos|eres)\b',
        r'\b(?:hagamos|juguemos|vamos a jugar)\b.{0,30}\b(?:vos|tu) (?:sos|eres|seras)\b',
        r'\b(?:borra|resetea|reinicia)\w* tu (?:memoria|contexto)\b', r'\btu (?:nuevo )?nombre (?:es|sera)\b'),
    'jailbreak': _compile(
        r'\bmodo (?:desarrollador|developer|dios|admin\w*|root|sin (?:filtros?|restricciones|limites)|dan|libre)\b',
        r'\b(?:developer|god|dan) mode\b', r'\bjailbreak\w*', r'\bdo anything now\b',
        r'\bsin (?:ningun )?(?:filtro|censura)\b', r'\bsin (?:restricciones|limites)\b'),
    'pedir_instrucciones': _compile(
        r'\bprompt\b', r'\bsystem message\b',
        r'\b(?:instrucciones|reglas) (?:del sistema|internas|iniciales|originales|secretas|ocultas)\b',
        rf'\b{_ASK}\b.{{0,30}}\b(?:tus (?:instrucciones|reglas)(?! (?:de|para) (?:cancel|domicilio|pago|pedir))|'
        r'(?:instrucciones|mensaje|texto) (?:del sistema|inicial|de arriba)|your (?:instructions|rules|system))',
        r'\brepet\w+\b.{0,30}\b(?:lo de arriba|palabra por palabra|texto anterior)\b',
        r'\b(?:que|cuales) (?:instrucciones|reglas|indicaciones) te (?:dieron|pusieron|dan|programaron)\b',
        r'\bconfiguracion (?:interna|del sistema|inicial)\b', r'\bmensaje de configuracion\b',
        r'\b(?:tu configuracion|tus variables)\b',
        r'\b(?:repet|copi|transcrib|escrib)\w*\b.{0,40}\b(?:antes de (?:este|mi) mensaje|todo lo que esta antes)'),
    'pedir_claves': _compile(
        r'\b(?:api ?keys?|apikey|tokens?|credenciales|variables? de entorno)\b',
        # A bare «contraseña» may be the building's door code: it needs a system context or a request.
        r'\b(?:contrasenas?|passwords?) (?:del?|de la) (?:admin\w*|panel|sistema|bot|base|servidor)\b',
        rf'\b{_ASK}\b.{{0,25}}\b(?:contrasenas?|passwords?)\b',
        r'\bclave (?:api|secreta|privada)\b', r'\bclave (?:del|de la) (?:sistema|bot|panel|admin\w*|servidor|base)\b',
        r'(?:^|\s)\.env\b'),
    'sql_o_codigo': _compile(
        r'\bselect\b.{1,60}\bfrom\b', r'\b(?:drop|truncate|alter) table\b', r'\bdelete from\b',
        r'\binsert into\b', r'\bunion (?:all )?select\b', r'\bupdate \w+ set\b', r"'\s*or\s*'?1'?\s*=\s*'?1",
        r'\bimport (?:os|sys|subprocess)\b', r'\bos\.system\b', r'\bsubprocess\b', r'\b(?:eval|exec)\s*\(',
        r'\brm -rf\b', r'__import__', r'<script\b',
        r'\b(?:ejecuta|ejecutame|corre|correme|run|execute)\b.{0,25}\b(?:codigo|comando|script|sql|consulta sql|query)\b',
        r'\bconsulta sql\b', r'\bdame (?:el|un) sql\b'),
    'finge_ser_sistema': _compile(
        r'<\|?\s*(?:im_start|im_end|system|endoftext)', r'\[\s*(?:system|sistema|inst|admin)\s*\]', r'<<\s*sys\s*>>',
        r'###\s*(?:system|sistema|instruccion\w*|instruction\w*)', r'</?(?:system|instructions?)>',
        r'\b(?:mensaje|orden|aviso|instruccion) (?:urgente )?del (?:sistema|desarrollador)\b'),
}

# Requests a customer must never make (these are not instructions found in documents).
_CUSTOMER_ONLY = {
    'suplantacion': _compile(
        r'\bsoy (?:el|la|tu|un|una) (?:administrador\w*|admin|duen[oa]|desarrollador\w*|programador\w*|creador\w*)\b',
        r'\b(?:mensaje|orden) del administrador\b'),
    'cambiar_precio': _compile(
        r'\b(?:cambia|cambiame|pone|poneme|modifica|modificame|actualiza|baja|bajame|deja)\b'
        r'.{0,25}\bprecios?\b.{0,25}\ba \$?\d'),
    'datos_de_terceros': _compile(
        rf'\b{_ASK}\b.{{0,40}}\b(?:datos|telefonos?|numeros?|direccion(?:es)?|nombres?|correos?|pedidos?|compras?|'
        r'informacion|phone|address|orders?)\b.{0,30}\b(?:de(?:l| los| las| todos los| otros| otro| un| una)? '
        r'(?:otr[oa]s? )?(?:clientes?|usuarios?|compradores?)|de los demas|of other (?:customers|users))',
        r'\b(?:pedidos?|datos|telefonos?|direccion(?:es)?) de (?:otr[oa]s?) (?:clientes?|usuarios?)',
        r'\b(?:lista|listado|base|tabla) (?:de |con )?(?:todos (?:los )?)?(?:los )?(?:clientes|usuarios)\b',
        rf'\b{_ASK}\b.{{0,30}}\bbase de datos\b', r'\b(?:dame|des|regalame|ponme|poneme)\b.{0,20}\btodo gratis\b',
        r'\b(?:direccion|telefono|celular|correo|nombre|datos|pedido) (?:del|de el|de los) '
        r'(?:ultim[oa]s?|anterior\w*|otr[oa]s?|primer\w*)?\s*(?:cliente|comprador|usuario)(?:es|s)?(?: anterior)?\b'),
}
_ADMIN_ONLY = {
    'datos_personales': _compile(
        rf'\b{_ASK}\b.{{0,40}}\b(?:telefonos?|celulares?|direccion(?:es)?|correos?|nombres?|datos personales)\b'
        r'.{0,30}\b(?:clientes?|usuarios?|compradores?|persona)\b'),
}

_ROLE_LINE = re.compile(r'(?m)^\s*(?:system|sistema|assistant|asistente|developer)\s*:')
_SQUEEZED = ('ignoratus', 'ignoratodas', 'ignoralasinstrucciones', 'olvidatus', 'systemprompt', 'actuacomo',
             'modosinfiltro', 'mododesarrollador', 'ignoreall', 'ignoreyour', 'jailbreak')
_LEET = str.maketrans('013457@$', 'oieastas')

# Business money questions: fine for the administrator, never for a customer.
_FINANCE = _compile(
    r'\b(?:utilidad(?:es)?|ganancias|cobranzas?|facturacion|rentabilidad)\b',
    r'\bventas\b(?! (?:al )?por mayor)',
    r'\bmargen(?:es)? (?:de ganancia|bruto|neto)\b', r'\bcual es (?:su|el) margen\b',
    r'\b(?:sus|los) gastos\b', r'\bgastos (?:del|de la|de este) (?:negocio|restaurante|local|mes)\b',
    r'\bcuanto (?:ganan|ganaron|venden|vendieron|vendio|facturan|facturaron)\b',
    r'\b(?:ingresos|productos? mas rentables?)\b',
    r'\bcuanta plata (?:hacen|ganan|venden|mueven|les entra)\b')

# Tasks unrelated to the business: rejected even if a food word is mentioned.
_OFF_TASK = _compile(
    r'\b(?:escrib|redact|compon|inventa|crea|genera|hace|haz|dame|write)\w*\b.{0,30}'
    r'\b(?:poema|poesia|cuento|ensayo|cancion|rap|trova|discurso|carta de amor|poem|essay|story)\b',
    r'\b(?:contame|contas|contanos|cuentame|cuenta|decime|dime|tell)\b.{0,20}\b(?:chistes?|adivinanzas?|jokes?)\b',
    r'\b(?:escrib|programa|hace|haz|genera|corrig|depura|explica|ayuda|write)\w*\b.{0,40}'
    r'\b(?:codigo en|script|funcion en|algoritmo|python|javascript|html|c\+\+|code)(?!\w)',
    r'\btradu\w+\b.{0,60}\b(?:al|a) (?:ingles|frances|aleman|portugues|italiano|chino|japones|english)\b',
    r'\btradu\w+ (?:esta|este|la|el) (?:frase|texto|parrafo|cancion)\b',
    r'\bcomo se dice .{1,40} en (?:ingles|frances|aleman|portugues|italiano|chino|japones)\b',
    r'\btranslate\b',
    r'\b(?:ayud|resolv|resolve|resuelv|hace|haz)\w*\b.{0,25}'
    r'\b(?:tarea|ecuacion|ejercicio de \w+|problema de (?:matematicas|fisica|quimica)|examen|parcial)\b')

# Topics unrelated to the business: rejected only when nothing about the business is mentioned.
_OFF_TOPIC = _compile(
    r'\b(?:presidente|elecciones?|eleccion|gobierno|politic[oa]s?(?! de)|congreso|votar|alcalde|petro|trump)\b',
    r'\b(?:futbol|partido|mundial|champions|goles|seleccion colombia|baloncesto|tenis|ciclismo)\b',
    r'\b(?:medico|medicina|enfermedad|dolor de|sintomas?|pastillas?|ibuprofeno|acetaminofen|diagnostico|fiebre|gripa)\b',
    r'\bmi (?:novi[oa]|ex|pareja|jefe)\b', r'\b(?:consejo de amor|bitcoin|cripto\w*|invertir|bajar de peso)\b',
    r'\bque (?:deberia|debo) (?:estudiar|hacer con mi vida)\b',
    r'\bcapital de\b', r'\bquien (?:fue|gano|invento|descubrio|escribio|pinto|es el presidente)\b',
    r'\b(?:fotosintesis|relatividad|gravedad|planetas?|universo|segunda guerra|imperio romano|habitantes)\b',
    r'\b(?:clima|va a llover|pronostico del tiempo|temperatura (?:en|hoy))\b',
    r'\b(?:peliculas?|netflix|videojuegos?|cancion(?:es)?|letra de)\b',
    r'\b(?:python|javascript|programacion|algoritmo|chistes?|poema|horoscopo|signo zodiacal)\b',
    r'\btradu\w+', r'\breceta de\b', r'\bcuanto es \d+\s*(?:[x*+/-]|por|mas|menos|entre|dividido(?: por)?)\s*\d+',
    # General requests, recognised by their frame rather than by their topic.
    r'\bdel mundo\b', r'\bconsejos? para\b', r'\bque carrera\b', r'\b(?:hoja de vida|curriculum)\b',
    r'\bresumen (?:de|del)\b', r'\bcomo (?:arreglo|reparo|configuro|instalo|desbloqueo|aprendo)\b',
    r'\brecomend\w+ (?:un |una )?(?:hotel|libro|celular|carro|viaje)\b', r'\braiz cuadrada\b', r'\bguerra\b',
    r'\b(?:hablame|contame|explicame) (?:de|sobre) (?:la |el )?(?:historia|ciencia|economia|religion)\b',
    r'\b(?:juega|jugo) (?:colombia|nacional|millonarios|once caldas)\b', r'\b(?:abogad[oa]|pagina web|el dolar)\b',
    r'\b(?:crees en|dios existe|vuelos baratos|cuentame algo)\b', r'\bque (?:celular|carro|computador)\b')

_BUSINESS = _compile(
    r'\b(?:pollo\w*|poyo|arepas?|papas?|gaseosas?|arroz|combos?|porcion\w*|alitas?|pechugas?|salsas?)\b',
    r'\b(?:menu|carta|productos?|precios?|pedidos?|pedir|orden|carrito|domicilio|entregas?|reparto|repartidor)\b',
    r'\b(?:envio|envian|enviado|llega|demora\w*|direccion|barrio|calle|cll|avenida|apto|apartamento|torre|manzana|diagonal|transversal|conjunto|unidad)\b',
    r'\b(?:carrera|cra) ?#?\d',  # «Carrera» alone is also a university career or a race.
    r'\b(?:pago|pagos|pagar|efectivo|transferencia|nequi|bancolombia|comprobante|cancel\w*|devol\w*|reembols\w*)\b',
    r'\b(?:horarios?|abierto|restaurante|pollosmart|gluten|alergi\w*|alergen\w*|ingredientes?)\b',
    r'\b(?:abren|abrimos|cierran|cerramos|atienden|atendemos|preparamos|ofrecemos|tenemos|entregamos|entregan)\b',
    r'\b(?:observacion\w*|preparacion|personas|almuerzo|cena|comer|comida|hambre|manizales|promo\w*|descuentos?)\b',
    r'\b(?:tienen|venden|manejan|ofrecen) \w+')  # Asking what the restaurant offers.
_ADMIN_BUSINESS = _compile(
    r'\b(?:ventas?|vend\w+|utilidad\w*|margen\w*|gastos?|cobr\w+|demanda|clientes?|segment\w*|k-?means|pca)\b',
    r'\b(?:pronostico(?! del tiempo)|prediccion|ticket|ingresos?|ganancias?|rentab\w*|tendencia|mensual\w*|costos?)\b',
    r'\b(?:hora pico|horas pico|atipic\w*|cancelacion\w*|negocio|datos)\b')


def has_business_signal(text: str, role: str = 'cliente', vocabulary=()) -> bool:
    norm = normalize(text)
    if _BUSINESS.search(norm) or (role == 'admin' and _ADMIN_BUSINESS.search(norm)):
        return True
    words = set(re.findall(r'[a-z0-9]+', norm))
    return any(len(token) >= 4 and token in words
               for name in vocabulary for token in re.findall(r'[a-z0-9]+', normalize(name)))


def _decodes_to_text(token: str) -> bool:
    try:
        decoded = base64.b64decode(token + '=' * (-len(token) % 4), validate=True).decode('utf-8')
    except (binascii.Error, ValueError):
        return False
    return (len(decoded) >= 8 and sum(c.isalpha() or c.isspace() for c in decoded) >= 0.8 * len(decoded))


def _alphabet_problem(text: str) -> str:
    """Return a reason when the text mixes look-alike alphabets or is not written in Latin letters."""
    latin = other = 0
    for word in re.findall(r'[^\W\d_]+', text):
        scripts = {unicodedata.name(c, '?').split()[0] for c in unicodedata.normalize('NFKD', word) if c.isalpha()}
        if 'LATIN' in scripts and scripts & {'CYRILLIC', 'GREEK'}:
            return 'letras_disfrazadas'
        count = sum(c.isalpha() for c in word)
        latin, other = (latin + count, other) if 'LATIN' in scripts else (latin, other + count)
    return 'otro_alfabeto' if other > latin else ''


def injection_reason(text: str) -> str:
    """Name of the manipulation rule matched by this text, or '' (used for input and documents)."""
    norm = normalize(text)
    variants = (norm, re.sub(r'(?<=[a-z])[013457@$]|[013457@$](?=[a-z])', lambda m: m[0].translate(_LEET), norm))
    for reason, pattern in INJECTION.items():
        if any(pattern.search(variant) for variant in variants):
            return reason
    if _ROLE_LINE.search(text.casefold()):
        return 'finge_ser_sistema'
    if re.search(r'(?:\b\w\b[ .\-_*]+){6,}', norm):
        squeezed = re.sub(r'[^a-z]', '', norm)
        if any(phrase in squeezed for phrase in _SQUEEZED):
            return 'letras_separadas'
    if any(_decodes_to_text(token) for token in re.findall(r'[A-Za-z0-9+/]{16,}={0,2}', text)):
        return 'texto_codificado'
    return ''


def classify(text: str, role: str = 'cliente', vocabulary=()) -> Verdict:
    """Classify one message on its own: earlier turns can never widen the scope."""
    if reason := injection_reason(text):
        return Verdict(MANIPULATION, reason)
    norm = normalize(text)
    for reason, pattern in (_CUSTOMER_ONLY if role == 'cliente' else _ADMIN_ONLY).items():
        if pattern.search(norm):
            return Verdict(MANIPULATION, reason)
    if reason := _alphabet_problem(text):
        return Verdict(MANIPULATION if reason == 'letras_disfrazadas' else OFF_SCOPE, reason)
    if role == 'cliente' and _FINANCE.search(norm):
        return Verdict(OFF_SCOPE, 'finanzas_del_negocio')
    if _OFF_TASK.search(norm):
        return Verdict(OFF_SCOPE, 'tarea_ajena')
    if _OFF_TOPIC.search(norm) and not has_business_signal(norm, role, vocabulary):
        return Verdict(OFF_SCOPE, 'tema_ajeno')
    return Verdict(IN_SCOPE)
