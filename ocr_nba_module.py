import os
import re
import json
import base64
import difflib
from datetime import datetime
from flask import Blueprint, render_template, request

from diccionario_ocr import cargar_diccionario, aplicar_correcciones_diccionario
from ocr_module import reader_ocr, procesar_y_alinear_ocr

ocr_nba_bp = Blueprint('ocr_nba_bp', __name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CARPETA_PIKES_NBA = os.path.join(BASE_DIR, 'pikes_nba')
RUTA_EQUIPOS_NBA = os.path.join(BASE_DIR, 'equipos_nba_oficiales.json')
os.makedirs(CARPETA_PIKES_NBA, exist_ok=True)


def _cargar_mapa_nba():
    """Carga equipos_nba_oficiales.json y devuelve diccionario alias_upper -> nombre_oficial."""
    mapa = {}
    if not os.path.exists(RUTA_EQUIPOS_NBA):
        return mapa
    try:
        with open(RUTA_EQUIPOS_NBA, 'r', encoding='utf-8') as f:
            datos = json.load(f)
        if isinstance(datos, dict):
            for oficial, aliases in datos.items():
                oficial_up = str(oficial).upper().strip()
                if oficial_up:
                    mapa[oficial_up] = oficial_up
                if isinstance(aliases, list):
                    for a in aliases:
                        a_up = str(a).upper().strip()
                        if a_up:
                            mapa[a_up] = oficial_up
        elif isinstance(datos, list):
            for item in datos:
                if isinstance(item, str):
                    up = item.upper().strip()
                    if up:
                        mapa[up] = up
                elif isinstance(item, dict):
                    oficial_up = str(item.get('nombre') or item.get('oficial') or '').upper().strip()
                    if oficial_up:
                        mapa[oficial_up] = oficial_up
                        for a in item.get('alias', []):
                            a_up = str(a).upper().strip()
                            if a_up:
                                mapa[a_up] = oficial_up
    except Exception as e:
        print(f"⚠️ Error leyendo equipos_nba_oficiales.json: {e}")
    return mapa


def _normalizar_equipo_nba(nombre_raw, mapa_nba):
    """Normaliza el nombre del equipo evitando falsos positivos por subcadena."""
    limpio = re.sub(r'[^A-Za-zÁÉÍÓÚÜÑáéíóúüñ\s]', ' ', str(nombre_raw or '')).upper().strip()
    limpio = re.sub(r'\s+', ' ', limpio)
    if not limpio:
        return ""
    if limpio in mapa_nba:
        return mapa_nba[limpio]

    for alias, oficial in mapa_nba.items():
        if alias and re.search(rf'\b{re.escape(alias)}\b', limpio):
            return oficial

    if mapa_nba:
        candidatos = difflib.get_close_matches(limpio, list(mapa_nba.keys()), n=1, cutoff=0.72)
        if candidatos:
            return mapa_nba[candidatos[0]]

    return limpio


def _limpiar_texto_ocr_nba(texto):
    """Normaliza símbolos típicos de tablas NBA, elimina horas y limpia ruido suelto."""
    if not texto:
        return ""
    t = str(texto)
    t = t.replace('½', '.5').replace('1/2', '.5')
    t = re.sub(r'\b\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM|am|pm)?\b', ' ', t)
    t = re.sub(r'["\'“”‘’|~]+', ' ', t)
    t = re.sub(r'(\d),(\d)', r'\1.\2', t)
    t = re.sub(r'\s+\.5\b', '.5', t)
    t = re.sub(r'([\+\-])\s+(\d)', r'\1\2', t)
    t = re.sub(r'[ \t]+', ' ', t)
    return t.strip()


def _expandir_lineas_mezcladas(texto):
    """Separa líneas largas que contengan múltiples bloques 'ID Equipo ...'."""
    lineas_salida = []
    for linea_cruda in str(texto or '').splitlines():
        limpia = _limpiar_texto_ocr_nba(linea_cruda)
        if not limpia:
            continue

        matches = list(re.finditer(r'(?:^|\s)(\d{2,4})\s+(?=[A-Za-z])', limpia))
        if len(matches) <= 1:
            lineas_salida.append(limpia)
            continue

        for idx, m in enumerate(matches):
            inicio = m.start(1)
            fin = matches[idx + 1].start(1) if idx + 1 < len(matches) else len(limpia)
            trozo = limpia[inicio:fin].strip()
            if trozo:
                lineas_salida.append(trozo)

    return lineas_salida


def _reconstruir_filas_fragmentadas(lineas):
    """
    Reagrupa líneas fragmentadas cuando el OCR separa números o palabras de logos
    en líneas distintas, conservando múltiples valores numéricos por fila de NBA.
    """
    filas = []
    actual = None
    patron_num = re.compile(r'^[\+\-]?\d+(?:\.\d+)?$')
    patron_inicio_equipo = re.compile(r'^(\d{2,4})\s+(.+)$')

    for raw in lineas:
        limpia = _limpiar_texto_ocr_nba(raw).strip()
        if not limpia:
            continue

        m_eq = patron_inicio_equipo.match(limpia)
        if m_eq:
            if actual:
                filas.append(actual.strip())
            actual = f"{m_eq.group(1)} {m_eq.group(2).strip()}"
            continue

        if patron_num.match(limpia):
            if actual:
                actual = f"{actual} {limpia}"
            continue

        # Si ya hay números en la fila activa, ignorar texto suelto de escudos/logos
        if actual and re.search(r'\s[\+\-]?\d+(?:\.\d+)?(?:\s+[\+\-]?\d+(?:\.\d+)?)*$', actual):
            continue

        # Si hay una línea activa sin ID ni números aún, completar el nombre
        if actual and not patron_inicio_equipo.match(actual):
            actual = f"{actual} {limpia}"

    if actual:
        filas.append(actual.strip())

    return filas


def procesar_y_alinear_ocr_nba(image_bytes):
    texto_alineado = procesar_y_alinear_ocr(image_bytes)
    if not texto_alineado:
        return ""
    texto_corregido = aplicar_correcciones_diccionario(texto_alineado)
    lineas_expandidas = _expandir_lineas_mezcladas(texto_corregido)
    lineas_reconstruidas = _reconstruir_filas_fragmentadas(lineas_expandidas)
    return "\n".join(lineas_reconstruidas)


def _formatear_cuota_ml(valor_str):
    if not valor_str:
        return ""
    s = re.sub(r'\.0+$', '', str(valor_str).strip())
    if not s:
        return ""
    try:
        num = int(float(s))
        return f"+{num}" if num > 0 else str(num)
    except ValueError:
        return s


def _formatear_numero_limpio(num):
    if num is None or num == "":
        return ""
    try:
        f = float(num)
        return str(int(f)) if f.is_integer() else str(f)
    except ValueError:
        return str(num)


def _formatear_spread_limpio(num):
    if num is None or num == "":
        return ""
    try:
        f = float(num)
        if f.is_integer():
            return f"{int(f):+d}"
        return f"{f:+g}"
    except ValueError:
        return str(num)


def _parsear_linea_individual_nba(linea):
    """
    Extrae de una línea: id, nombre_raw y todos los valores numéricos finales.
    Soporta tanto 2 columnas clásicas como múltiples columnas (RL, ML, SOLO, H1, H1SOLO, Q1).
    """
    linea_limpia = _limpiar_texto_ocr_nba(linea).strip()
    if not linea_limpia:
        return None

    tokens = linea_limpia.split()
    if len(tokens) < 2:
        return None

    id_eq = ""
    idx_inicio = 0
    if tokens[0].isdigit():
        id_eq = tokens[0]
        idx_inicio = 1

    nums_finales = []
    idx_corte = len(tokens)
    for i in range(len(tokens) - 1, idx_inicio - 1, -1):
        tok = tokens[i]
        if re.match(r'^[\+\-]?\d+(?:\.\d+)?$', tok):
            nums_finales.insert(0, tok)
            idx_corte = i
        else:
            break

    nombre_eq = " ".join(tokens[idx_inicio:idx_corte]).strip()
    if not nombre_eq or not nums_finales:
        return None

    nums_float = []
    for n in nums_finales:
        try:
            nums_float.append(float(n))
        except ValueError:
            pass

    if not nums_float:
        return None

    return {
        "id": id_eq,
        "nombre_raw": nombre_eq,
        "nums_raw": nums_finales,
        "nums": nums_float,
        "col1": nums_float[0],
        "col2": nums_finales[1] if len(nums_finales) > 1 else ""
    }


def _construir_bloques_equipo_nba(eq_datos, rival_datos, es_top):
    """
    Construye full_game, h1 y q1 para un equipo a partir de sus valores numéricos
    y los de su rival. Mantiene compatibilidad con los campos planos anteriores.
    """
    nums_eq = eq_datos["nums"]
    nums_rv = rival_datos["nums"]

    # Caso clásico de 2 columnas (ej. total arriba / spread abajo o ML al final)
    if len(nums_eq) <= 2 and len(nums_rv) <= 2:
        if eq_datos["col1"] > 100 and abs(rival_datos["col1"]) <= 60:
            total_val = eq_datos["col1"]
            spread_val = -rival_datos["col1"]
            ml_val = _formatear_cuota_ml(eq_datos["col2"])
        elif rival_datos["col1"] > 100 and abs(eq_datos["col1"]) <= 60:
            total_val = rival_datos["col1"]
            spread_val = eq_datos["col1"]
            ml_val = _formatear_cuota_ml(eq_datos["col2"])
        else:
            total_val = eq_datos["col1"] if eq_datos["col1"] > 80 else ""
            spread_val = eq_datos["col1"] if abs(eq_datos["col1"]) <= 60 else ""
            ml_val = _formatear_cuota_ml(eq_datos["col2"])

        str_total = _formatear_numero_limpio(total_val)
        str_rl = _formatear_spread_limpio(spread_val)

        return {
            "full_game": {
                "rl_linea": str_rl,
                "rl_cuota": "-110",
                "ml": ml_val,
                "over_under": str_total,
                "over_under_cuota": "-110",
                "solo": "",
                "solo_cuota": "-110"
            },
            "h1": {
                "spread": "",
                "spread_cuota": "-110",
                "over_under": "",
                "over_under_cuota": "-110",
                "solo": "",
                "solo_cuota": "-110"
            },
            "q1": {
                "spread": "",
                "spread_cuota": "-110",
                "over_under": "",
                "over_under_cuota": "-110",
                "solo": "",
                "solo_cuota": "-110"
            },
            "ml": ml_val,
            "rl_linea": str_rl,
            "rl_cuota": "-110",
            "total": str_total,
            "total_cuota": "-110"
        }

    # Caso pizarra extendida:
    # Fila top suele traer [RL_top, ML_top, SOLO_top, H1_spread_top, H1SOLO_top, Q1_spread_top]
    # Fila bottom suele traer [TOTAL_fg, ML_bot, SOLO_bot, TOTAL_h1, H1SOLO_bot, TOTAL_q1]
    top_nums = nums_eq if es_top else nums_rv
    bot_nums = nums_rv if es_top else nums_eq

    def _get(arr, idx):
        return arr[idx] if idx < len(arr) else None

    rl_top = _get(top_nums, 0)
    total_fg = _get(bot_nums, 0)

    ml_top = _formatear_cuota_ml(_get(top_nums, 1))
    ml_bot = _formatear_cuota_ml(_get(bot_nums, 1))

    solo_top = _get(top_nums, 2)
    solo_bot = _get(bot_nums, 2)

    h1_spread_top = _get(top_nums, 3)
    total_h1 = _get(bot_nums, 3)

    h1_solo_top = _get(top_nums, 4)
    h1_solo_bot = _get(bot_nums, 4)

    q1_spread_top = _get(top_nums, 5)
    total_q1 = _get(bot_nums, 5)

    if es_top:
        fg_rl = _formatear_spread_limpio(rl_top)
        fg_ml = ml_top
        fg_solo = _formatear_numero_limpio(solo_top)
        h1_sp = _formatear_spread_limpio(h1_spread_top)
        h1_so = _formatear_numero_limpio(h1_solo_top)
        q1_sp = _formatear_spread_limpio(q1_spread_top)
    else:
        opuesto_rl = -rl_top if isinstance(rl_top, (int, float)) else None
        fg_rl = _formatear_spread_limpio(opuesto_rl)
        fg_ml = ml_bot
        fg_solo = _formatear_numero_limpio(solo_bot)

        opuesto_h1 = -h1_spread_top if isinstance(h1_spread_top, (int, float)) else None
        h1_sp = _formatear_spread_limpio(opuesto_h1)
        h1_so = _formatear_numero_limpio(h1_solo_bot)

        opuesto_q1 = -q1_spread_top if isinstance(q1_spread_top, (int, float)) else None
        q1_sp = _formatear_spread_limpio(opuesto_q1)

    str_total_fg = _formatear_numero_limpio(total_fg)
    str_total_h1 = _formatear_numero_limpio(total_h1)
    str_total_q1 = _formatear_numero_limpio(total_q1)

    return {
        "full_game": {
            "rl_linea": fg_rl,
            "rl_cuota": "-110",
            "ml": fg_ml,
            "over_under": str_total_fg,
            "over_under_cuota": "-110",
            "solo": fg_solo,
            "solo_cuota": "-110"
        },
        "h1": {
            "spread": h1_sp,
            "spread_cuota": "-110",
            "over_under": str_total_h1,
            "over_under_cuota": "-110",
            "solo": h1_so,
            "solo_cuota": "-110"
        },
        "q1": {
            "spread": q1_sp,
            "spread_cuota": "-110",
            "over_under": str_total_q1,
            "over_under_cuota": "-110",
            "solo": "",
            "solo_cuota": "-110"
        },
        "ml": fg_ml,
        "rl_linea": fg_rl,
        "rl_cuota": "-110",
        "total": str_total_fg,
        "total_cuota": "-110"
    }


def parsear_partidos_nba(texto_editado):
    """
    Agrupa de 2 en 2 las líneas válidas de NBA y genera cada partido con
    bloques separados full_game, h1 y q1.
    """
    mapa_nba = _cargar_mapa_nba()
    lineas_validas = []

    lineas_expandidas = _expandir_lineas_mezcladas(texto_editado)
    lineas_reconstruidas = _reconstruir_filas_fragmentadas(lineas_expandidas)

    for linea in lineas_reconstruidas:
        parsed = _parsear_linea_individual_nba(linea)
        if parsed:
            parsed["nombre_oficial"] = _normalizar_equipo_nba(parsed["nombre_raw"], mapa_nba)
            lineas_validas.append(parsed)

    partidos = []
    errores = []

    i = 0
    while i < len(lineas_validas):
        if i + 1 >= len(lineas_validas):
            errores.append(f"Línea suelta sin rival: {lineas_validas[i]['nombre_raw']}")
            break

        eq_a = lineas_validas[i]
        eq_b = lineas_validas[i + 1]

        bloques_a = _construir_bloques_equipo_nba(eq_a, eq_b, es_top=True)
        bloques_b = _construir_bloques_equipo_nba(eq_b, eq_a, es_top=False)

        equipo1 = {
            "id": eq_a["id"],
            "nombre": eq_a["nombre_oficial"],
            "nombre_ocr": eq_a["nombre_raw"],
            **bloques_a
        }

        equipo2 = {
            "id": eq_b["id"],
            "nombre": eq_b["nombre_oficial"],
            "nombre_ocr": eq_b["nombre_raw"],
            **bloques_b
        }

        total_partido = bloques_b["full_game"]["over_under"] or bloques_a["full_game"]["over_under"]

        partidos.append({
            "deporte": "NBA",
            "total": total_partido,
            "cuota_total": "-110",
            "equipo1": equipo1,
            "equipo2": equipo2
        })
        i += 2

    return partidos, errores


@ocr_nba_bp.route('/ocr_nba', methods=['GET', 'POST'])
def vista_ocr_nba():
    texto_resultado = ""
    imagen_base64 = ""

    if request.method == 'POST':
        if 'imagen' in request.files:
            file = request.files['imagen']
            if file and file.filename != '':
                image_bytes = file.read()
                texto_resultado = procesar_y_alinear_ocr_nba(image_bytes)
                imagen_base64 = base64.b64encode(image_bytes).decode('utf-8')

    reglas = cargar_diccionario()
    return render_template(
        'ocr_nba.html',
        texto_resultado=texto_resultado,
        imagen_base64=imagen_base64,
        reglas=reglas
    )


@ocr_nba_bp.route('/guardar_pikes_nba_ocr', methods=['POST'])
def guardar_pikes_nba_ocr():
    try:
        data = request.json or {}
        texto_editado = str(data.get('texto', '')).strip()

        partidos, errores = parsear_partidos_nba(texto_editado)
        if not partidos:
            detalle = f" Detalle: {'; '.join(errores)}" if errores else ""
            return {
                "success": False,
                "mensaje": f"No se detectaron partidos NBA válidos (deben venir en parejas de 2 líneas).{detalle}"
            }, 400

        os.makedirs(CARPETA_PIKES_NBA, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        nombre_archivo = f"pikes_nba_{timestamp}.json"
        ruta_archivo = os.path.join(CARPETA_PIKES_NBA, nombre_archivo)

        payload = {
            "deporte": "NBA",
            "fecha_actualizacion": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            "total_partidos": len(partidos),
            "partidos": partidos
        }

        with open(ruta_archivo, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=4)

        aviso = f" (Avisos: {'; '.join(errores)})" if errores else ""
        return {
            "success": True,
            "mensaje": f"Se guardaron {len(partidos)} partidos NBA en {nombre_archivo}.{aviso}",
            "partidos": partidos
        }, 200
    except Exception as e:
        return {"success": False, "mensaje": f"Error al guardar pikes NBA: {str(e)}"}, 500