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
    en líneas distintas (ej. '325 New Orleans', '-2', '-127', 'sacramento', 'KIngs', '334 Sacramento').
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
                partes = actual.split()
                nums_ya = [p for p in partes[-2:] if patron_num.match(p)]
                if len(nums_ya) < 2:
                    actual = f"{actual} {limpia}"
            continue

        # Si la fila activa ya tiene números asignados, ignorar texto suelto (como textos de escudos)
        if actual and re.search(r'\s[\+\-]?\d+(?:\.\d+)?(?:\s+[\+\-]?\d+(?:\.\d+)?)?$', actual):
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
    return str(int(num)) if float(num).is_integer() else str(num)


def _parsear_linea_individual_nba(linea):
    """
    Extrae de una línea: id, nombre_raw, col1 (float), col2 (str).
    Ejemplos:
      '2884 Charlotte 219 203'   -> {'id': '2884', 'nombre_raw': 'Charlotte', 'col1': 219.0, 'col2': '203'}
      '321 Atlanta -6.5 -245'    -> {'id': '321', 'nombre_raw': 'Atlanta', 'col1': -6.5, 'col2': '-245'}
      '334 Sacramento 229'       -> {'id': '334', 'nombre_raw': 'Sacramento', 'col1': 229.0, 'col2': ''}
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
        if re.match(r'^[\+\-]?\d+(?:\.\d+)?$', tok) and len(nums_finales) < 2:
            nums_finales.insert(0, tok)
            idx_corte = i
        else:
            break

    nombre_eq = " ".join(tokens[idx_inicio:idx_corte]).strip()
    if not nombre_eq or not nums_finales:
        return None

    try:
        col1 = float(nums_finales[0])
    except ValueError:
        return None

    col2 = nums_finales[1] if len(nums_finales) > 1 else ""
    return {
        "id": id_eq,
        "nombre_raw": nombre_eq,
        "col1": col1,
        "col2": col2
    }


def parsear_partidos_nba(texto_editado):
    """
    Agrupa de 2 en 2 las líneas válidas de NBA y resuelve para cada partido:
    - Total (Altas/Bajas, cuota -110)
    - Favorito (RL negativo, cuota -110, ML)
    - Hembra (RL positivo invertido, cuota -110, ML)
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

        if eq_a["col1"] > 100 and abs(eq_b["col1"]) <= 60:
            linea_total = eq_a
            linea_spread = eq_b
            orden_top = "hembra_arriba"
        elif eq_b["col1"] > 100 and abs(eq_a["col1"]) <= 60:
            linea_total = eq_b
            linea_spread = eq_a
            orden_top = "favorito_arriba"
        else:
            errores.append(
                f"No se pudo distinguir Total vs Spread entre '{eq_a['nombre_raw']} ({eq_a['col1']})' "
                f"y '{eq_b['nombre_raw']} ({eq_b['col1']})'"
            )
            i += 1
            continue

        total_val = linea_total["col1"]
        spread_fav = linea_spread["col1"]
        spread_hembra = -spread_fav

        str_total = _formatear_numero_limpio(total_val)
        str_rl_fav = f"{spread_fav:+g}" if not float(spread_fav).is_integer() else f"{int(spread_fav):+d}"
        str_rl_hembra = f"{spread_hembra:+g}" if not float(spread_hembra).is_integer() else f"{int(spread_hembra):+d}"

        if spread_fav > 0:
            str_rl_fav, str_rl_hembra = str_rl_hembra, str_rl_fav

        datos_hembra = {
            "id": linea_total["id"],
            "nombre": linea_total["nombre_oficial"],
            "nombre_ocr": linea_total["nombre_raw"],
            "rol": "hembra",
            "ml": _formatear_cuota_ml(linea_total["col2"]),
            "rl_linea": str_rl_hembra,
            "rl_cuota": "-110",
            "total": str_total,
            "total_cuota": "-110"
        }

        datos_favorito = {
            "id": linea_spread["id"],
            "nombre": linea_spread["nombre_oficial"],
            "nombre_ocr": linea_spread["nombre_raw"],
            "rol": "favorito",
            "ml": _formatear_cuota_ml(linea_spread["col2"]),
            "rl_linea": str_rl_fav,
            "rl_cuota": "-110",
            "total": str_total,
            "total_cuota": "-110"
        }

        equipo1 = datos_hembra if orden_top == "hembra_arriba" else datos_favorito
        equipo2 = datos_favorito if orden_top == "hembra_arriba" else datos_hembra

        partidos.append({
            "total": str_total,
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
