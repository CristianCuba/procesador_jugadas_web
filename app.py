import os
import json
import re
import base64
import requests
import urllib.parse
from datetime import datetime, date, timedelta
import unicodedata
import traceback
from flask import Flask, render_template, request, jsonify, send_from_directory
import pandas as pd
import numpy as np
from thefuzz import process, fuzz

# --- IMPORTACIÓN DE MÓDULOS Y BLUEPRINTS ---
from diccionario_ocr import (
    cargar_diccionario, 
    agregar_regla, 
    eliminar_regla, 
    aplicar_correcciones_diccionario
)
from ocr_nba_module import ocr_nba_bp
from ocr_module import ocr_bp
from pikes_processor import pikes_bp
from ocr_futbol_module import ocr_futbol_bp
from ocr_lidom_module import ocr_lidom_bp



# ==============================================================================
# 1. INICIALIZACIÓN DE LA APLICACIÓN Y CONFIGURACIÓN
# ==============================================================================

app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = 'uploads'
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# Registrar todos los Blueprints en la app creada
app.register_blueprint(pikes_bp)
app.register_blueprint(ocr_bp)
app.register_blueprint(ocr_futbol_bp)
app.register_blueprint(ocr_nba_bp)
app.register_blueprint(ocr_lidom_bp)

JSON_MLB_PATH = 'equipos_mlb_oficiales.json'
JSON_LIDOM_PATH = 'equipos_lidom_oficiales.json'
JSON_FUTBOL_PATH = 'equipos_futbol_oficiales.json'
JSON_NBA_PATH = 'equipos_nba_oficiales.json'
JSON_UFC_PATH = 'peleadores_ufc_oficiales.json'
JSON_PIKES_PATH = 'pikeshoy.json'


def cargar_json_seguro(path):
    ruta = path if os.path.isabs(path) else os.path.join(app.root_path, path)
    if os.path.exists(ruta):
        try:
            with open(ruta, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception as e:
            print(f"❌ Error leyendo JSON '{ruta}': {e}")
    else:
        print(f"⚠️ No existe el archivo JSON: '{ruta}'")
    return []


def cargar_equipos_mlb():
    return cargar_json_seguro(JSON_MLB_PATH)


def cargar_equipos_lidom():
    return cargar_json_seguro(JSON_LIDOM_PATH)


def cargar_equipos_futbol():
    return cargar_json_seguro(JSON_FUTBOL_PATH)


def cargar_equipos_nba():
    return cargar_json_seguro(JSON_NBA_PATH)


def cargar_peleadores_ufc():
    return cargar_json_seguro(JSON_UFC_PATH)


CONFIG_DEPORTES = {
    "mlb": {
        "json_path": JSON_MLB_PATH,
        "ruta_equivalencia": "/agregar_equivalencia",
        "estado_key": "mlb",
    },
    "lidom": {
        "json_path": JSON_LIDOM_PATH,
        "ruta_equivalencia": "/agregar_equivalencia_lidom",
        "estado_key": "lidom",
    },
    "nba": {
        "json_path": JSON_NBA_PATH,
        "ruta_equivalencia": "/agregar_equivalencia_nba",
        "estado_key": "nba",
    },
    "futbol": {
        "json_path": JSON_FUTBOL_PATH,
        "ruta_equivalencia": "/agregar_equivalencia_futbol",
        "estado_key": "futbol",
    },
}

# Preparación global del índice de búsqueda para thefuzz (por deporte y combinado)
alias_to_oficial = {}
candidatos_busqueda = []
alias_por_deporte = {"MLB": {}, "LIDOM": {}, "NBA": {}, "FUTBOL": {}}
candidatos_por_deporte = {"MLB": [], "LIDOM": [], "NBA": [], "FUTBOL": []}

ESTADO_DEPORTES_PATH = 'estado_deportes.json'

DEPORTES_ACTIVOS_DEFAULT = {
    "mlb": False,    # Apagado por defecto mientras no haya temporada de MLB
    "lidom": True,   # Encendido para la temporada invernal LIDOM
    "nba": True,     # Encendido para la temporada NBA
    "futbol": True   # Encendido para fútbol
}


def cargar_estado_deportes():
    estado = DEPORTES_ACTIVOS_DEFAULT.copy()
    if os.path.exists(ESTADO_DEPORTES_PATH):
        try:
            with open(ESTADO_DEPORTES_PATH, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, dict):
                    for k in ("mlb", "lidom", "nba", "futbol"):
                        if k in data:
                            estado[k] = bool(data[k])
        except Exception:
            pass
    return estado


def guardar_estado_deportes(estado):
    with open(ESTADO_DEPORTES_PATH, 'w', encoding='utf-8') as f:
        json.dump(estado, f, ensure_ascii=False, indent=4)


estado_deportes_actual = cargar_estado_deportes()


def inicializar_indice_normalizador():
    global alias_to_oficial, candidatos_busqueda, estado_deportes_actual
    global alias_por_deporte, candidatos_por_deporte

    estado_deportes_actual = cargar_estado_deportes()
    alias_to_oficial.clear()
    candidatos_tmp = set()

    for dep_key, cfg in CONFIG_DEPORTES.items():
        dep_upper = dep_key.upper()
        mapa_dep = {}
        set_dep = set()

        if estado_deportes_actual.get(cfg["estado_key"], False):
            entidades = cargar_json_seguro(cfg["json_path"])
            for item in entidades:
                if not isinstance(item, dict):
                    continue

                nombre_oficial = str(item.get("nombre_oficial") or "").strip().upper()
                if not nombre_oficial:
                    continue

                aliases = item.get("aliases") or []
                nombres_asociados = {nombre_oficial}
                if isinstance(aliases, list):
                    for a in aliases:
                        if a:
                            nombres_asociados.add(str(a).strip().upper())

                for alias_clean in nombres_asociados:
                    if alias_clean:
                        mapa_dep[alias_clean] = nombre_oficial
                        set_dep.add(alias_clean)
                        alias_to_oficial[alias_clean] = nombre_oficial
                        candidatos_tmp.add(alias_clean)

        alias_por_deporte[dep_upper] = mapa_dep
        candidatos_por_deporte[dep_upper] = list(set_dep)

    candidatos_busqueda = list(candidatos_tmp)


inicializar_indice_normalizador()

SUFIJOS_MERCADO = [
    "ALTA", "BAJA", "RL", "MLB", "LIDOM", "NBA",
    "PARLEY", "DIRECTA", "ML", "PAREJO",
    "Q1", "H1", "SOLO"
]


def sanitizar_texto_equipo(texto: str) -> str:
    """
    Elimina acentos, puntos, caracteres especiales, y estandariza espacios.
    Ejemplo: "Atlético-Madrid." -> "ATLETICO MADRID"
    """
    if not texto:
        return ""
    
    # 1. Quitar acentos/tilde
    texto_nfkd = unicodedata.normalize('NFD', texto)
    texto_sin_acentos = "".join([c for c in texto_nfkd if unicodedata.category(c) != 'Mn'])
    
    # 2. Mayúsculas
    texto_upper = texto_sin_acentos.upper()
    
    # 3. Reemplazar guiones, puntos y caracteres especiales por espacios
    texto_limpio = re.sub(r'[^A-Z0-9\s_]', ' ', texto_upper)
    
    # 4. Remover palabras/términos de apuesta comunes que puedan entorpecer
    palabras_basura = [
        r'\bVS\b', r'\bGANA\b', r'\bGANADOR\b', r'\bEMPATE\b', 
        r'\bOVER\b', r'\bUNDER\b', r'\bDIRECTA\b', r'\bPARLEY\b'
    ]
    for pb in palabras_basura:
        texto_limpio = re.sub(pb, '', texto_limpio)
        
    # 5. Normalizar espacios múltiples
    return re.sub(r'\s+', ' ', texto_limpio).strip()


def detectar_deporte_linea(texto: str, linea_val=None, deporte_bloque: str = None):
    """
    Detecta el deporte de la jugada:
    1. Si la propia línea indica LIDOM, MLB, NBA (o Q1/1er cuarto) o FUTBOL/FC, manda la línea.
    2. Si no trae etiqueta explícita, respeta deporte_bloque si es válido.
    3. Si la línea es numérica con |linea| >= 150, infiere NBA.
    4. Por defecto devuelve FUTBOL (comportamiento actual de la casa).
    """
    t = (texto or "").upper()
    if re.search(r'\b(LIDOM|INVERNAL|DOMINICANA)\b', t):
        return "LIDOM"
    if re.search(r'\b(MLB|PELOTA|BEISBOL|BÉISBOL|RL)\b', t):
        return "MLB"
    if re.search(r'\b(NBA|BASKET|BASKETBALL|Q1|1Q|1C|1ER\s*CUARTO|PRIMER\s*CUARTO)\b', t):
        return "NBA"
    if re.search(r'\b(FUTBOL|FÚTBOL|FC)\b', t):
        return "FUTBOL"

    if deporte_bloque and str(deporte_bloque).upper() in {"LIDOM", "MLB", "NBA", "FUTBOL"}:
        return str(deporte_bloque).upper()

    try:
        if linea_val is not None and str(linea_val).replace('.', '', 1).lstrip('+-').isdigit():
            if abs(float(linea_val)) >= 150:
                return "NBA"
    except Exception:
        pass

    return "FUTBOL"


def _buscar_en_pool(nombre_limpio: str, mapa_alias: dict, pool_candidatos: list, umbral: int):
    """
    Busca primero coincidencia exacta y luego fuzzy dentro de un pool de deporte.
    Aplica un umbral más exigente en nombres cortos para evitar cruces erróneos.
    """
    if not nombre_limpio or not pool_candidatos:
        return None, 0, None

    if nombre_limpio in mapa_alias:
        return mapa_alias[nombre_limpio], 100, nombre_limpio

    umbral_efectivo = max(umbral, 88) if len(nombre_limpio) <= 6 else umbral

    match, score = process.extractOne(
        nombre_limpio,
        pool_candidatos,
        scorer=fuzz.token_sort_ratio
    )
    if match and score >= umbral_efectivo:
        return mapa_alias[match], score, match

    return None, score, match


def normalizar_linea_apuesta(
    cadena_raw: str,
    umbral: int = 75,
    logs_list: list = None,
    deporte_pista: str = None,
    forzar_deporte: bool = False
) -> str:
    """
    Normaliza el nombre del equipo usando un pipeline multi-capa filtrado por deporte:
1. Filtro exacto / Mapa directo de alias (Alias -> Oficial)
2. Limpieza de ruido, acentos y sufijos de mercado
3. Fuzzy matching con thefuzz priorizando el deporte detectado
    """
    def log(msg):
        if logs_list is not None:
            logs_list.append(msg)

    log(f"   🔍 Normalizando: '{cadena_raw}' (pista={deporte_pista or 'auto'}, forzar={forzar_deporte})")

    if not cadena_raw or cadena_raw.upper() == "PARLEY" or not candidatos_busqueda:
        log("      └─ ⏭️ Se omite normalización (Vacío, PARLEY o sin candidatos).")
        return cadena_raw

    # --- PASO 1: Extraer Sufijos (Monto, Mercado, Pikes) ---
    partes = cadena_raw.split("_")
    partes_equipo = []
    partes_sufijo = []

    for p in partes:
        if any(char.isdigit() for char in p) or p.upper() in SUFIJOS_MERCADO or p.startswith(('+', '-')):
            partes_sufijo.append(p)
        else:
            partes_equipo.append(p)

    nombre_bruto = " ".join(partes_equipo).strip()

    # --- PASO 2: Sanitización de Texto ---
    nombre_limpio = sanitizar_texto_equipo(nombre_bruto)
    log(f"      ├─ Nombre extraído: '{nombre_bruto}' | Sanitizado: '{nombre_limpio}'")

    if not nombre_limpio:
        log("      └─ ⚠️ Nombre limpio vacío, se conserva original.")
        return cadena_raw

    deporte_detectado = (deporte_pista or detectar_deporte_linea(cadena_raw) or "").upper()
    sufijo_str = f"_{'_'.join(partes_sufijo)}" if partes_sufijo else ""

    # --- PASO 3: Buscar primero en el deporte detectado si existe ---
    if deporte_detectado in alias_por_deporte:
        oficial, score, match = _buscar_en_pool(
            nombre_limpio,
            alias_por_deporte[deporte_detectado],
            candidatos_por_deporte[deporte_detectado],
            umbral
        )
        if oficial:
            resultado = f"{oficial}{sufijo_str}"
            log(f"      └─ ✅ MATCH [{deporte_detectado}] ({score}%): '{match}' ──> '{oficial}' | Final: '{resultado}'")
            return resultado

    # --- PASO 4: Buscar en los demás deportes activos (solo si no se forzó deporte explícito) ---
    if not forzar_deporte:
        mejor_match = (None, 0, None, None)
        for dep in ("MLB", "LIDOM", "NBA", "FUTBOL"):
            if dep == deporte_detectado:
                continue
            oficial, score, match = _buscar_en_pool(
                nombre_limpio,
                alias_por_deporte[dep],
                candidatos_por_deporte[dep],
                umbral
            )
            if oficial and score > mejor_match[1]:
                mejor_match = (oficial, score, match, dep)

        if mejor_match[0]:
            oficial, score, match, dep = mejor_match
            resultado = f"{oficial}{sufijo_str}"
            log(f"      └─ 🎯 MATCH [{dep}] ({score}%): '{match}' ──> '{oficial}' | Final: '{resultado}'")
            return resultado
    else:
        log(f"      ├─ 🔒 Deporte '{deporte_detectado}' forzado por etiqueta explícita: no se busca en otros deportes.")

    log(f"      └─ ⚠️ NO RECONOCIDO (Umbral {umbral}%).")
    return cadena_raw


# ==============================================================================
# 3. FUNCIONES DE LÓGICA INTERNA (OCR, LIMPIEZA Y MANEJO DE DATOS)
# ==============================================================================
MAPA_SEPARADORES_DEPORTE = {
    "FUTBOL": "FUTBOL",
    "FÚTBOL": "FUTBOL",
    "FUTBOLL": "FUTBOL",
    "FC": "FUTBOL",
    "MLB": "MLB",
    "PELOTA": "MLB",
    "BEISBOL": "MLB",
    "BÉISBOL": "MLB",
    "LIDOM": "LIDOM",
    "INVERNAL": "LIDOM",
    "BASKETBALL": "NBA",
    "BASKET": "NBA",
    "NBA": "NBA",
}
SEPARADORES_DEPORTE = list(MAPA_SEPARADORES_DEPORTE.keys()) + ["UFC", "BOXEO"]


def _detectar_separador_deporte(texto: str):
    """Si el texto es un separador de deporte/categoría, devuelve el deporte ('NBA', 'MLB', 'FUTBOL') o 'IGNORAR'."""
    if not texto:
        return None
    texto_limpio = re.sub(r'[^A-Za-zÁÉÍÓÚáéíóúÑñ]', '', str(texto)).upper()
    if texto_limpio in MAPA_SEPARADORES_DEPORTE:
        return MAPA_SEPARADORES_DEPORTE[texto_limpio]
    if texto_limpio in SEPARADORES_DEPORTE:
        return "IGNORAR"
    return None


def extraer_modificadores_mercado(texto: str):
    """
    Separa etiquetas pegadas (ej. Q1baja, H1solo, H1baja, H1solobaja),
    une tokens separados por espacio (ej. Q 1 -> Q1, H 1 -> H1) y extrae:
    - texto_sin_mods: texto limpio de periodo/solo/alta-baja
    - periodo: 'Q1', 'H1' o None
    - es_solo: True/False
    - tipo_ab: 'ALTA', 'BAJA' o None
    """
    t = str(texto or "")

    # 1. Unir periodo cuando viene separado por espacio/guion (ej. "Q 1" -> "Q1", "1 Q" -> "1Q", "H 1" -> "H1", "1 H" -> "1H")
    t = re.sub(r'(?i)\b(Q|H)\s*[-_]?\s*1\b', r'\g<1>1', t)
    t = re.sub(r'(?i)\b1\s*[-_]?\s*(Q|H)\b', r'1\g<1>', t)

    # 2. Separar tokens pegados comunes (ej: Q1baja -> Q1 baja, H1solo -> H1 solo, H1solobaja -> H1 solo baja)
    t = re.sub(
        r'(?i)\b(Q1|1Q|1C|H1|1H|MT)(?=(SOLO|TT|ALTA|BAJA|OVER|UNDER|ML|RL))',
        r'\1 ',
        t
    )
    t = re.sub(
        r'(?i)\b(SOLO|TT)(?=(ALTA|BAJA|OVER|UNDER))',
        r'\1 ',
        t
    )

    # 3. Detectar periodo (Q1 o H1)
    periodo = None
    patron_q1 = r'(?i)\b(Q1|1Q|1C|1ER\s*CUARTO|1\s*CUARTO|PRIMER\s*CUARTO)\b'
    patron_h1 = r'(?i)\b(H1|1H|MT|MEDIO\s*TIEMPO|1RA\s*MITAD|PRIMERA\s*MITAD)\b'

    if re.search(patron_q1, t):
        periodo = "Q1"
        t = re.sub(patron_q1, ' ', t)
    elif re.search(patron_h1, t):
        periodo = "H1"
        t = re.sub(patron_h1, ' ', t)

    # 4. Detectar total individual de equipo (SOLO / TEAM TOTAL / TT)
    es_solo = False
    patron_solo = r'(?i)\b(SOLO|TEAM\s*TOTAL|TT)\b'
    if re.search(patron_solo, t):
        es_solo = True
        t = re.sub(patron_solo, ' ', t)

    # 5. Detectar ALTA / BAJA / OVER / UNDER
    tipo_ab = None
    patron_ab = r'(?i)\b(ALTA|BAJA|OVER|UNDER)\b'
    match_ab = re.search(patron_ab, t)
    if match_ab:
        val_ab = match_ab.group(1).upper()
        tipo_ab = "ALTA" if val_ab in ("ALTA", "OVER") else "BAJA"
        t = re.sub(patron_ab, ' ', t)

    t = re.sub(r'\s+', ' ', t).strip()
    return t, periodo, es_solo, tipo_ab


def limpiar_jugadas(texto_crudo, logs_list: list = None, deporte_bloque: str = None):
    def log(msg):
        if logs_list is not None:
            logs_list.append(msg)

    if pd.isna(texto_crudo) or str(texto_crudo).strip() == '' or str(texto_crudo).strip().lower() == 'nan':
        return pd.Series([np.nan, np.nan, np.nan, np.nan, "Pendiente", False, None])

    texto = str(texto_crudo).strip()

    # --- SEPARADORES DE DEPORTE/CATEGORÍA ---
    sep_deporte = _detectar_separador_deporte(texto)
    if sep_deporte:
        log(f"🏷️ SEPARADOR DE DEPORTE DETECTADO ('{texto}' -> {sep_deporte}).")
        return pd.Series([np.nan, np.nan, np.nan, np.nan, "Ignorado", True, sep_deporte])

    # 1. Detección de Encabezado (Nombre de Cliente/Jugador)
    match_header = re.search(r'\]\s*Deportes:\s*(.*)', texto, re.IGNORECASE)
    if match_header:
        nombre = match_header.group(1).strip().upper()
        nombre = re.sub(r'[^\w\s]', '', nombre).strip()
        log(f"👤 ENCABEZADO DETECTADO: Jugador '{nombre}'")
        return pd.Series([nombre, np.nan, np.nan, np.nan, "Pendiente", True, "RESET_BLOQUE"])

    # 2. Reemplazo de palabras clave de montos
    texto_modificado = re.sub(r'(?i)(\d+)\s*mil\b', r'\g<1>000', texto)

    # 3. Extracción temprana de Periodo (Q1/H1), SOLO y ALTA/BAJA
    # (Se hace antes de buscar líneas numéricas para que el '1' de Q1/H1 no se confunda con un hándicap)
    texto_modificado, periodo, es_solo, tipo_ab = extraer_modificadores_mercado(texto_modificado)

    # 4. Extracción de Monto
    numeros_aislados = re.findall(r'\b\d+\b', texto_modificado)
    monto = np.nan
    jugada = texto_modificado.upper()

    if numeros_aislados:
        for num_str in reversed(numeros_aislados):
            if int(num_str) >= 10:
                monto = float(num_str)
                jugada = re.sub(rf'\b{num_str}\b', '', jugada, count=1).strip()
                break

    # 5. Identificación de Parley / Jugadas Múltiples y Extracción de Pikes (Línea)
    es_parley = re.search(
        r'\b(PARLEY|TRIPLE|TRIPLETE|SESTETA|TRIPLETA|QUINTETO|TRIPLETAS|TIPLETA|CUARTETA|CUARTETAS|QUINTETA|QUINTETAS|SEXTETA|SEXTETAS|QUINTA|\d+\s*CON)\b',
        jugada,
        re.IGNORECASE
    )
    if es_parley:
        jugada = "PARLEY"
        linea = np.nan
    else:
        match_linea = re.search(r'([+-]?\d+(?:\.\d+)?)', jugada)
        if match_linea:
            linea = match_linea.group(1)
            jugada = re.sub(r'[+-]?\d+(?:\.\d+)?', '', jugada).strip()
        else:
            tiene_ml_o_parejo = bool(re.search(r'\b(ML|PAREJO)\b', jugada, re.IGNORECASE))
            linea = 'ML' if tiene_ml_o_parejo else '0.0'

        jugada = re.sub(r'\bF[ÚU]TBOL\b', 'FC', jugada, flags=re.IGNORECASE).strip()
        jugada = re.sub(r'\b(ML|RL|PAREJO)\b', '', jugada, flags=re.IGNORECASE).strip()

        tiene_mlb = bool(re.search(r'\bMLB\b', jugada, re.IGNORECASE))
        jugada = re.sub(r'\bMLB\b', '', jugada, flags=re.IGNORECASE).strip()
        jugada = re.sub(r'\b(NBA|BASKET|BASKETBALL)\b', '', jugada, flags=re.IGNORECASE).strip()

        # Aplicar reglas del diccionario OCR
        jugada = aplicar_correcciones_diccionario(jugada)

        if tiene_mlb and "MLB" not in jugada:
            jugada = (jugada + " MLB").strip() if jugada else "MLB"

        jugada = re.sub(r'\s+', '_', jugada).strip('_')

        # Reconstruir sufijos estandarizados: [PERIODO]_[SOLO]_[ALTA/BAJA]
        sufijos_extra = []
        if periodo:
            sufijos_extra.append(periodo)
        if es_solo:
            sufijos_extra.append("SOLO")
        if tipo_ab:
            sufijos_extra.append(tipo_ab)

        if sufijos_extra:
            sufijo_unido = "_".join(sufijos_extra)
            jugada = f"{jugada}_{sufijo_unido}" if jugada else sufijo_unido

        deporte_pista = detectar_deporte_linea(texto, linea, deporte_bloque=deporte_bloque)
        jugada_normalizada = normalizar_linea_apuesta(jugada, logs_list=logs_list, deporte_pista=deporte_pista)

        # Si venía con un deporte_bloque (ej. NBA) pero no hizo match ahí (ej. equipo de fútbol),
        # reintenta sin forzar el bloque
        if (
            jugada_normalizada == jugada
            and deporte_bloque
            and not re.search(r'\b(MLB|NBA|BASKET|BASKETBALL)\b', jugada, re.IGNORECASE)
        ):
            pista_sin_bloque = detectar_deporte_linea(texto, linea, deporte_bloque=None)
            jugada_normalizada = normalizar_linea_apuesta(jugada, logs_list=logs_list, deporte_pista=pista_sin_bloque)

        jugada = jugada_normalizada

    log(f"📊 RESULTADO FINAL -> Jugada: '{jugada}' | Monto: {monto} | Línea: {linea}")
    return pd.Series([jugada, monto, linea, np.nan, "Pendiente", False, None])

# ==============================================================================
# 4. RUTAS Y ENDPOINTS DE LA APLICACIÓN
# ==============================================================================

# Definir la ruta del archivo donde guardaremos el último reporte de logs
RUTA_REPORTE_JSON = 'ultimo_reporte.json'

RUTA_REPORTE_JSON = 'ultimo_reporte.json'

@app.route('/toggle_deporte_normalizador', methods=['POST'])
def toggle_deporte_normalizador():
    try:
        data = request.json or {}
        deporte = str(data.get('deporte', '')).strip().lower()
        activo = bool(data.get('activo', False))

        if deporte not in ("mlb", "lidom", "nba", "futbol"):
            return jsonify({"success": False, "mensaje": "Deporte no válido."}), 400

        estado = cargar_estado_deportes()
        estado[deporte] = activo
        guardar_estado_deportes(estado)
        inicializar_indice_normalizador()

        return jsonify({
            "success": True,
            "estado": estado,
            "total_candidatos": len(candidatos_busqueda),
            "mensaje": f"{deporte.upper()} {'ACTIVADO' if activo else 'DESACTIVADO'} en el limpiador."
        })
    except Exception as e:
        return jsonify({"success": False, "mensaje": str(e)}), 500

@app.route('/', methods=['GET', 'POST'])
def index():
    jugadas = []
    reporte_detallado = []

    if request.method == 'POST':
        file = next(iter(request.files.values()), None) if request.files else None

        if file and file.filename != '':
            df = pd.read_excel(file)
            primera_columna = df.columns[0]
            jugador_actual = ""
            deporte_bloque_actual = None

            for i, row in df.iterrows():
                # 1. Asignación garantizada de texto_raw al inicio del bucle
                texto_raw = str(row[primera_columna]).strip()

                # 2. Validación de celda vacía
                if not texto_raw or texto_raw.lower() == 'nan':
                    continue

                logs_fila = []

                # 3. Procesar jugada y extraer serie limpia considerando el bloque activo
                serie_limpia = limpiar_jugadas(
                    texto_raw,
                    logs_list=logs_fila,
                    deporte_bloque=deporte_bloque_actual
                )

                jugada_limpia = serie_limpia[0]
                monto_extraido = serie_limpia[1] if pd.notna(serie_limpia[1]) else ''
                linea_extraida = serie_limpia[2] if pd.notna(serie_limpia[2]) else ''
                logro_extraido = serie_limpia[3] if pd.notna(serie_limpia[3]) else ''
                resultado_estado = serie_limpia[4] if pd.notna(serie_limpia[4]) else 'Pendiente'
                es_encabezado = serie_limpia[5]
                marca_bloque = serie_limpia[6] if len(serie_limpia) > 6 else None

                # 4. Separadores de deporte: actualizan el bloque y no se agregan como jugada
                if es_encabezado and pd.isna(jugada_limpia):
                    if marca_bloque in {"LIDOM", "NBA", "MLB", "FUTBOL"}:
                        deporte_bloque_actual = marca_bloque
                    elif marca_bloque == "IGNORAR":
                        deporte_bloque_actual = None
                    continue

                # 5. Categorización del evento para la vista de reportes
                logs_unidos = "".join(logs_fila)
                if es_encabezado:
                    tipo_evento = "CLIENTE"
                elif "NO RECONOCIDO" in logs_unidos:
                    tipo_evento = "ADVERTENCIA"
                else:
                    tipo_evento = "NORMALIZADO"

                # 6. Guardar en el reporte estructurado
                reporte_detallado.append({
                    "fila": i + 1,
                    "raw": texto_raw,
                    "tipo": tipo_evento,
                    "detalles": logs_fila,
                    "resultado": {
                        "jugada": jugada_limpia,
                        "monto": monto_extraido,
                        "linea": linea_extraida
                    }
                })

                # 7. Lógica de asignación a la tabla principal y reinicio de bloque al cambiar cliente
                if es_encabezado:
                    if marca_bloque == "RESET_BLOQUE":
                        deporte_bloque_actual = None
                    jugador_actual = jugada_limpia
                    jugadas.append({
                        'jugador': jugador_actual,
                        'jugada': jugada_limpia,
                        'monto': '',
                        'linea': '',
                        'logro': '',
                        'resultado': '',
                        'es_encabezado': True
                    })
                else:
                    jugadas.append({
                        'jugador': jugador_actual,
                        'jugada': jugada_limpia,
                        'monto': monto_extraido,
                        'linea': linea_extraida,
                        'logro': logro_extraido,
                        'resultado': resultado_estado,
                        'es_encabezado': False
                    })

            # Guardar el JSON del último reporte
            ruta_absoluta = os.path.join(app.root_path, RUTA_REPORTE_JSON)
            with open(ruta_absoluta, 'w', encoding='utf-8') as f:
                json.dump(reporte_detallado, f, ensure_ascii=False, indent=2)

    equipos_mlb = cargar_equipos_mlb()
    nombres_oficiales = [eq.get('nombre_oficial') for eq in equipos_mlb if 'nombre_oficial' in eq]

    equipos_lidom = cargar_equipos_lidom()
    nombres_lidom = [eq.get('nombre_oficial') for eq in equipos_lidom if 'nombre_oficial' in eq]

    equipos_futbol = cargar_equipos_futbol()
    nombres_futbol = [eq.get('nombre_oficial') for eq in equipos_futbol if 'nombre_oficial' in eq]

    equipos_nba = cargar_equipos_nba()
    nombres_nba = [eq.get('nombre_oficial') for eq in equipos_nba if 'nombre_oficial' in eq]



    print("DEBUG LIDOM -> cargados:", len(equipos_lidom), "| nombres:", nombres_lidom)
    return render_template(
        'index.html',
        filas=jugadas,
        jugadas=jugadas,
        nombres_oficiales=nombres_oficiales,
        nombres_lidom=nombres_lidom,
        nombres_futbol=nombres_futbol,
        nombres_nba=nombres_nba,
        estado_deportes=cargar_estado_deportes()
    )

@app.route('/favicon.ico')
def favicon():
    return send_from_directory(os.path.join(app.root_path, 'static'),
                               'favicon.ico', mimetype='image/vnd.microsoft.icon')

# Mapas y configuraciones auxiliares
MAPA_CIUDADES_MLB = {
    "COLORADO": "ROCKIES",
    "YANKEES": "NEW YORK YANKEES",
    "YANKY": "NEW YORK YANKEES",
    "BOSTON": "RED SOX",
    "DODGERS": "LOS ANGELES DODGERS",
    "CUBS": "CHICAGO CUBS",
    "METS": "NEW YORK METS",
    "ASTROS": "HOUSTON ASTROS"
}

@app.route('/diccionario/agregar', methods=['POST'])
def ruta_agregar_regla():
    data = request.json or request.form
    patron = data.get('patron', '').strip()
    reemplazo = data.get('reemplazo', '').strip()

    if not patron:
        return jsonify({"success": False, "mensaje": "El patrón no puede estar vacío."})

    agregar_regla(patron, reemplazo)
    return jsonify({"success": True, "mensaje": "Regla agregada."})

@app.route('/diccionario/eliminar', methods=['POST'])
def ruta_eliminar_regla():
    data = request.json or request.form
    patron = data.get('patron', '').strip()

    if eliminar_regla(patron):
        return jsonify({"success": True, "mensaje": "Regla eliminada."})
    return jsonify({"success": False, "mensaje": "Regla no encontrada."})


@app.route('/deportes')
def listas_guardadas():
    deporte_activo = request.args.get('deporte', 'mlb').lower()
    
    mlb_list = cargar_equipos_mlb()
    lidom_list = cargar_equipos_lidom()
    futbol_list = cargar_equipos_futbol()
    nba_list = cargar_equipos_nba()
    ufc_list = cargar_peleadores_ufc()
    
    conteos = {
        'mlb': len(mlb_list),
        'lidom': len(lidom_list),
        'futbol': len(futbol_list),
        'nba': len(nba_list),
        'ufc': len(ufc_list)
    }
    
    if deporte_activo == 'lidom':
        lista_mostrar = lidom_list
    elif deporte_activo == 'futbol':
        lista_mostrar = futbol_list
    elif deporte_activo == 'nba':
        lista_mostrar = nba_list
    elif deporte_activo == 'ufc':
        lista_mostrar = ufc_list
    else:
        lista_mostrar = mlb_list
    
    equipos = []
    for idx, item in enumerate(lista_mostrar, start=1000):
        equipos.append({
            'id': item.get('id', idx),
            'nombre_oficial': item.get('nombre_oficial', 'DESCONOCIDO'),
            'aliases': item.get('aliases', [])
        })
    
    return render_template('deportes.html', 
                           equipos=equipos, 
                           deporte_activo=deporte_activo, 
                           conteos=conteos)
def _guardar_equivalencia_deporte(deporte_key: str):
    cfg = CONFIG_DEPORTES.get(deporte_key)
    if not cfg:
        return jsonify({"success": False, "mensaje": "Deporte no configurado."}), 400

    try:
        data = request.json or {}
        oficial = str(data.get('oficial', '')).strip().upper()
        alias = str(data.get('alias', '')).strip().upper()

        if not oficial or not alias:
            return jsonify({"success": False, "mensaje": "Faltan datos (equipo oficial o alias)."}), 400

        ruta_json = cfg["json_path"]
        equipos = cargar_json_seguro(ruta_json)

        for equipo in equipos:
            if str(equipo.get('nombre_oficial', '')).strip().upper() == oficial:
                aliases = equipo.get('aliases') or []
                aliases_upper = {str(a).strip().upper() for a in aliases if a}

                if alias in aliases_upper:
                    return jsonify({
                        "success": True,
                        "mensaje": f"El alias '{alias}' ya existía para {oficial}."
                    })

                aliases.append(alias)
                equipo['aliases'] = aliases

                with open(ruta_json, 'w', encoding='utf-8') as f:
                    json.dump(equipos, f, ensure_ascii=False, indent=4)

                inicializar_indice_normalizador()
                return jsonify({
                    "success": True,
                    "mensaje": f"Alias '{alias}' guardado exitosamente para {oficial}."
                })

        return jsonify({
            "success": False,
            "mensaje": f"No se encontró el equipo oficial '{oficial}'."
        }), 404

    except Exception as e:
        print(f"❌ Error en equivalencia ({deporte_key}): {e}")
        return jsonify({"success": False, "mensaje": str(e)}), 500


@app.route('/agregar_equivalencia', methods=['POST'])
def agregar_equivalencia():
    return _guardar_equivalencia_deporte("mlb")


@app.route('/agregar_equivalencia_futbol', methods=['POST'])
def agregar_equivalencia_futbol():
    return _guardar_equivalencia_deporte("futbol")


@app.route('/agregar_equivalencia_nba', methods=['POST'])
def agregar_equivalencia_nba():
    return _guardar_equivalencia_deporte("nba")

@app.route('/agregar_equivalencia_lidom', methods=['POST'])
def agregar_equivalencia_lidom():
    return _guardar_equivalencia_deporte("lidom")

@app.route('/importar_raw_futbol', methods=['POST'])
def importar_raw_futbol():
    try:
        data = request.json or {}
        raw_text = data.get('raw_text', '').strip()

        if not raw_text:
            return jsonify({"success": False, "mensaje": "El texto está vacío."}), 400

        equipos_futbol = cargar_equipos_futbol()
        nombres_existentes = {eq.get('nombre_oficial', '').upper() for eq in equipos_futbol}

        lineas = raw_text.splitlines()
        nuevos_agregados = 0
        omitidos = 0
        siguiente_id = 2000 + len(equipos_futbol)

        for linea in lineas:
            linea_limpia = linea.strip().upper()
            if not linea_limpia or len(linea_limpia) < 2:
                continue

            nombre_limpio = re.sub(r'^\d+\s*', '', linea_limpia).strip()

            if not nombre_limpio:
                continue

            nombre_limpio = re.sub(r'\bF[ÚU]TBOL\b', 'FC', nombre_limpio, flags=re.IGNORECASE).strip()

            if nombre_limpio not in nombres_existentes:
                siguiente_id += 1
                nuevo_equipo = {
                    "id": str(siguiente_id),
                    "nombre_oficial": nombre_limpio,
                    "apodo": nombre_limpio,
                    "aliases": [
                        nombre_limpio
                    ]
                }
                equipos_futbol.append(nuevo_equipo)
                nombres_existentes.add(nombre_limpio)
                nuevos_agregados += 1
            else:
                omitidos += 1

        if nuevos_agregados > 0:
            with open(JSON_FUTBOL_PATH, 'w', encoding='utf-8') as f:
                json.dump(equipos_futbol, f, ensure_ascii=False, indent=4)

            inicializar_indice_normalizador()

        return jsonify({
            "success": True, 
            "nuevos": nuevos_agregados, 
            "omitidos": omitidos,
            "mensaje": f"Se agregaron {nuevos_agregados} equipos nuevos bien estructurados."
        })

    except Exception as e:
        print(f"❌ Error en /importar_raw_futbol: {e}")
        return jsonify({"success": False, "mensaje": str(e)}), 500

import os
import re
import json
import unicodedata
import traceback
import datetime as dt
from datetime import timedelta
import requests
from flask import request, jsonify

# ==============================================================================
# CONSTANTES Y RUTAS DE RESULTADOS
# ==============================================================================
RUTA_JSON_MARCADORES = 'marcadores_guardados.json'
RUTA_REPORTE_MARCADORES = 'reporte_marcadores.json'

BALLDONTLIE_API_KEY = os.environ.get("BALLDONTLIE_API_KEY", "ba916b68-7350-4df9-a6b6-08a0a35bfefc")
BALLDONTLIE_GAMES_URL = "https://api.balldontlie.io/v1/games"

RUTAS_JSON_DEPORTE = {
    "MLB": os.environ.get("RUTA_JSON_MLB", "resultados_mlb.json"),
    "NBA": os.environ.get("RUTA_JSON_NBA", "resultados_nba.json"),
    "FUTBOL": os.environ.get("RUTA_JSON_FUTBOL", "resultados_futbol.json"),
}


# ==============================================================================
# BÚSQUEDA Y GUARDADO DE RESULTADOS MLB EN JSON
# ==============================================================================
def obtener_resultados_mlb(fecha_str, logs_audit=None):
    if logs_audit is None:
        logs_audit = []

    url = f"https://statsapi.mlb.com/api/v1/schedule?sportId=1&date={fecha_str}"
    marcadores = {}

    try:
        response = requests.get(url, timeout=10)
        logs_audit.append(f"⚾ API MLB Status Code: {response.status_code}")

        if response.status_code != 200:
            logs_audit.append(f"❌ Error API MLB: Status {response.status_code}")
            return marcadores

        data = response.json()
        dates = data.get("dates", [])

        if not dates:
            logs_audit.append(f"⚠️ MLB API responded OK pero no hay juegos en la fecha {fecha_str}.")
            return marcadores

        games = dates[0].get("games", [])
        logs_audit.append(f"⚾ Juegos MLB encontrados: {len(games)}")

        for game in games:
            status = game.get("status", {}).get("detailedState", "Final")
            teams = game.get("teams", {})

            away = teams.get("away", {})
            home = teams.get("home", {})

            raw_away = away.get("team", {}).get("name", "").strip()
            raw_home = home.get("team", {}).get("name", "").strip()

            if not raw_away or not raw_home:
                continue

            try:
                away_team = (
                    normalizar_linea_apuesta(raw_away, deporte_pista="MLB")
                    if "normalizar_linea_apuesta" in globals()
                    else raw_away.upper()
                )
                home_team = (
                    normalizar_linea_apuesta(raw_home, deporte_pista="MLB")
                    if "normalizar_linea_apuesta" in globals()
                    else raw_home.upper()
                )
            except Exception:
                away_team = raw_away.upper()
                home_team = raw_home.upper()

            away_score = str(away.get("score", 0))
            home_score = str(home.get("score", 0))

            texto_juego = f"{away_team} {away_score} - {home_score} {home_team} ({status})"

            objeto_resultado = {
                "deporte": "MLB",
                "juego": texto_juego,
                "estado": status,
                "equipo1": away_team,
                "marcador_equipo1": away_score,
                "equipo2": home_team,
                "marcador_equipo2": home_score
            }

            marcadores[away_team] = {"jugada": away_team, **objeto_resultado}
            marcadores[home_team] = {"jugada": home_team, **objeto_resultado}

    except Exception as e:
        logs_audit.append(f"💥 Excepción al consultar MLB API: {str(e)}")

    return marcadores


# ==============================================================================
# BÚSQUEDA Y GUARDADO DE RESULTADOS NBA (BALLDONTLIE) CON Q1 Y H1
# ==============================================================================
def _extraer_parciales_balldontlie(g: dict):
    """
    Extrae Q1 y H1 (Q1 + Q2) desde los campos de cuartos de BallDontLie.
    Devuelve tuplas (away_str, home_str) o None si faltan datos.
    """
    v_q1 = g.get("visitor_q1")
    h_q1 = g.get("home_q1")
    v_q2 = g.get("visitor_q2")
    h_q2 = g.get("home_q2")

    q1_parcial = None
    if v_q1 is not None and h_q1 is not None:
        q1_parcial = [str(int(v_q1)), str(int(h_q1))]

    h1_parcial = None
    if v_q1 is not None and h_q1 is not None and v_q2 is not None and h_q2 is not None:
        h1_parcial = [str(int(v_q1) + int(v_q2)), str(int(h_q1) + int(h_q2))]

    return {
        "q1": q1_parcial,
        "h1": h1_parcial,
    }


def obtener_resultados_nba(fecha_str, logs_audit=None, usar_cache_si_existe=False):
    if logs_audit is None:
        logs_audit = []

    marcadores = {}
    base_dir = os.path.dirname(os.path.abspath(__file__))
    ruta_cache = os.path.join(base_dir, "cache_balldontlie_nba.json")
    ruta_debug = os.path.join(base_dir, "debug_balldontlie_nba.json")

    try:
        data = None

        if usar_cache_si_existe and os.path.exists(ruta_cache):
            with open(ruta_cache, "r", encoding="utf-8") as f:
                cache_data = json.load(f)
            juegos_cache = [
                g for g in (cache_data.get("data") or [])
                if str(g.get("date") or "").strip() == str(fecha_str).strip()
            ]
            if juegos_cache:
                logs_audit.append(f"🏀 Leyendo {len(juegos_cache)} juegos NBA desde caché para {fecha_str}")
                data = {"data": juegos_cache}

        if data is None:
            headers = {
                "Authorization": BALLDONTLIE_API_KEY,
                "Accept": "application/json",
            }
            params = {
                "dates[]": fecha_str,
                "per_page": 100,
            }
            response = requests.get(BALLDONTLIE_GAMES_URL, headers=headers, params=params, timeout=15)
            logs_audit.append(f"🏀 API BallDontLie Status Code: {response.status_code}")

            try:
                debug_payload = {
                    "fecha_consultada": fecha_str,
                    "url": response.url,
                    "status_code": response.status_code,
                    "body_text": response.text[:2000],
                }
                with open(ruta_debug, "w", encoding="utf-8") as f_dbg:
                    json.dump(debug_payload, f_dbg, ensure_ascii=False, indent=2)
            except Exception as e_dbg:
                logs_audit.append(f"⚠️ No se pudo escribir debug_balldontlie_nba.json: {e_dbg}")

            if response.status_code != 200:
                logs_audit.append(f"❌ Error API BallDontLie: Status {response.status_code} - {response.text[:300]}")
                return marcadores

            data = response.json()
            if data.get("data"):
                with open(ruta_cache, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)

        games = data.get("data", [])
        if not games:
            logs_audit.append(f"⚠️ BallDontLie respondió OK pero no hay juegos NBA en la fecha {fecha_str}.")
            return marcadores

        logs_audit.append(f"🏀 Juegos NBA encontrados: {len(games)}")

        for g in games:
            status = str(g.get("status") or "Final").strip()
            visitor = g.get("visitor_team") or {}
            home = g.get("home_team") or {}

            raw_away = str(visitor.get("full_name") or visitor.get("name") or "").strip()
            raw_home = str(home.get("full_name") or home.get("name") or "").strip()

            if not raw_away or not raw_home:
                continue

            try:
                away_team = (
                    normalizar_linea_apuesta(raw_away, deporte_pista="NBA")
                    if "normalizar_linea_apuesta" in globals()
                    else raw_away.upper()
                )
                home_team = (
                    normalizar_linea_apuesta(raw_home, deporte_pista="NBA")
                    if "normalizar_linea_apuesta" in globals()
                    else raw_home.upper()
                )
            except Exception:
                away_team = raw_away.upper()
                home_team = raw_home.upper()

            away_score = str(0 if g.get("visitor_team_score") is None else g.get("visitor_team_score"))
            home_score = str(0 if g.get("home_team_score") is None else g.get("home_team_score"))
            parciales = _extraer_parciales_balldontlie(g)

            texto_juego = f"{away_team} {away_score} - {home_score} {home_team} ({status})"

            objeto_resultado = {
                "deporte": "NBA",
                "juego": texto_juego,
                "estado": status,
                "equipo1": away_team,
                "marcador_equipo1": away_score,
                "equipo2": home_team,
                "marcador_equipo2": home_score,
                "parcial_q1": parciales["q1"],
                "parcial_h1": parciales["h1"],
            }

            marcadores[away_team] = {"jugada": away_team, **objeto_resultado}
            marcadores[home_team] = {"jugada": home_team, **objeto_resultado}

    except Exception as e:
        logs_audit.append(f"💥 Excepción al consultar BallDontLie NBA: {str(e)}")

    return marcadores


# ==============================================================================
# BÚSQUEDA Y GUARDADO DE RESULTADOS LIDOM
# ==============================================================================
def obtener_resultados_lidom(fecha_str, logs_audit=None):
    if logs_audit is None:
        logs_audit = []

    url = f"https://statsapi.mlb.com/api/v1/schedule?sportId=17&leagueId=131&date={fecha_str}"
    marcadores = {}
    equipos_lidom_validos = set(alias_por_deporte.get("LIDOM", {}).values()) if "alias_por_deporte" in globals() else set()

    try:
        response = requests.get(url, timeout=10)
        logs_audit.append(f"🇩🇴 API LIDOM Status Code: {response.status_code}")

        if response.status_code != 200:
            logs_audit.append(f"❌ Error API LIDOM: Status {response.status_code}")
            return marcadores

        data = response.json()
        dates = data.get("dates", [])
        if not dates:
            logs_audit.append(f"⚠️ No hay juegos de LIDOM en la fecha {fecha_str}.")
            return marcadores

        games = dates[0].get("games", [])
        juegos_lidom = 0

        for game in games:
            status = game.get("status", {}).get("detailedState", "Final")
            teams = game.get("teams", {})

            away = teams.get("away", {})
            home = teams.get("home", {})

            raw_away = away.get("team", {}).get("name", "").strip()
            raw_home = home.get("team", {}).get("name", "").strip()
            if not raw_away or not raw_home:
                continue

            away_team = normalizar_linea_apuesta(raw_away, deporte_pista="LIDOM", forzar_deporte=True)
            home_team = normalizar_linea_apuesta(raw_home, deporte_pista="LIDOM", forzar_deporte=True)

            if equipos_lidom_validos and (
                away_team not in equipos_lidom_validos or home_team not in equipos_lidom_validos
            ):
                continue

            juegos_lidom += 1
            away_score = str(away.get("score", 0))
            home_score = str(home.get("score", 0))

            texto_juego = f"{away_team} {away_score} - {home_score} {home_team} ({status})"

            objeto_resultado = {
                "deporte": "LIDOM",
                "juego": texto_juego,
                "estado": status,
                "equipo1": away_team,
                "marcador_equipo1": away_score,
                "equipo2": home_team,
                "marcador_equipo2": home_score
            }

            marcadores[away_team] = {"jugada": away_team, **objeto_resultado}
            marcadores[home_team] = {"jugada": home_team, **objeto_resultado}

        logs_audit.append(f"🇩🇴 Juegos LIDOM cargados: {juegos_lidom}")

    except Exception as e:
        logs_audit.append(f"💥 Excepción al consultar LIDOM API: {str(e)}")

    return marcadores


# ==============================================================================
# BÚSQUEDA Y GUARDADO DE RESULTADOS FÚTBOL
# ==============================================================================
def obtener_resultados_futbol_api(fecha_str, logs_audit=None, partidos_audit=None):
    if logs_audit is None:
        logs_audit = []
    if partidos_audit is None:
        partidos_audit = []

    marcadores = {}
    API_KEY = os.environ.get("FOOTBALL_APISPORTS_KEY", "d9eb8586e665d04f6dd5338bedcad974")
    url = "https://v3.football.api-sports.io/fixtures"

    headers = {"x-apisports-key": API_KEY}
    params = {"date": fecha_str}

    LIGAS_PERMITIDAS = {
        2, 3, 5, 10, 11, 13, 14, 17, 39, 40, 41, 42, 43, 45, 46, 61, 62,
        71, 72, 78, 81, 88, 90, 94, 106, 110, 119, 120, 128, 129, 135, 136,
        137, 140, 141, 143, 203, 204, 210, 235, 239, 252, 253, 262, 263,
        273, 283, 332, 333, 383, 408, 529, 848, 1078
    }

    try:
        response = requests.get(url, headers=headers, params=params, timeout=12)
        logs_audit.append(f"⚽ API Fútbol Status Code: {response.status_code}")

        if response.status_code != 200:
            logs_audit.append(f"❌ Error HTTP API Fútbol: Status {response.status_code}")
            return marcadores

        data = response.json()
        lista_partidos = data.get("response", [])
        logs_audit.append(f"⚽ Eventos totales recibidos en la fecha: {len(lista_partidos)}")

        partidos_filtrados = 0

        for item in lista_partidos:
            try:
                fixture = item.get("fixture", {})
                status_short = fixture.get("status", {}).get("short", "")

                if status_short not in ["FT", "AET", "PEN"]:
                    continue

                league = item.get("league", {})
                liga_id = league.get("id")

                if liga_id not in LIGAS_PERMITIDAS:
                    continue

                partidos_filtrados += 1
                teams = item.get("teams", {})
                goals = item.get("goals", {})

                raw_home = teams.get("home", {}).get("name", "")
                raw_away = teams.get("away", {}).get("name", "")

                if not raw_home or not raw_away:
                    continue

                home_score = str(goals.get("home") if goals.get("home") is not None else 0)
                away_score = str(goals.get("away") if goals.get("away") is not None else 0)
                liga_nombre = league.get("name", "Fútbol General")

                func_normalizar = globals().get('normalizar_linea_apuesta')
                home_team = (
                    func_normalizar(raw_home, deporte_pista="FUTBOL")
                    if callable(func_normalizar)
                    else raw_home.upper()
                )
                away_team = (
                    func_normalizar(raw_away, deporte_pista="FUTBOL")
                    if callable(func_normalizar)
                    else raw_away.upper()
                )

                es_extratiempo = status_short in ["AET", "PEN"]
                etiqueta_estado = f"Final ({status_short})" if es_extratiempo else "Final"
                texto_juego = f"{away_team} {away_score} - {home_score} {home_team} ({etiqueta_estado})"

                objeto_resultado = {
                    "deporte": "FUTBOL",
                    "juego": texto_juego,
                    "estado": "Final",
                    "estado_raw": status_short,
                    "extratiempo": es_extratiempo,
                    "equipo1": away_team,
                    "marcador_equipo1": away_score,
                    "equipo2": home_team,
                    "marcador_equipo2": home_score
                }

                marcadores[away_team] = {"jugada": away_team, **objeto_resultado}
                marcadores[home_team] = {"jugada": home_team, **objeto_resultado}

                partidos_audit.append({
                    "index": partidos_filtrados,
                    "fixture_id": fixture.get("id"),
                    "liga": liga_nombre,
                    "home": home_team,
                    "away": away_team,
                    "home_score": home_score,
                    "away_score": away_score,
                    "status_raw": status_short,
                    "extratiempo": es_extratiempo,
                    "estado_evaluado": "Final"
                })

            except Exception:
                continue

        logs_audit.append(f"✅ Partidos filtrados de ligas principales procesados: {partidos_filtrados}")

    except Exception as e:
        logs_audit.append(f"💥 Excepción crítica en Fútbol API: {str(e)}")

    return marcadores


# ==============================================================================
# ENDPOINT PARA GUARDAR MARCADORES COMBINADOS Y REPORTE
# ==============================================================================
@app.route('/guardar_marcadores_api', methods=['POST'])
def guardar_marcadores_api():
    logs_audit = []
    partidos_futbol_audit = []

    try:
        data = request.json or {}
        opcion_fecha = str(data.get('fecha_consulta', 'ayer')).strip().lower()

        if opcion_fecha == 'hoy':
            fecha_obj = dt.datetime.now()
        elif opcion_fecha == 'antier':
            fecha_obj = dt.datetime.now() - timedelta(days=2)
        else:
            fecha_obj = dt.datetime.now() - timedelta(days=1)

        fecha_str = fecha_obj.strftime('%Y-%m-%d')
        logs_audit.append(f"📅 Consultando marcadores para la fecha: {fecha_str}")

        marcadores_mlb = obtener_resultados_mlb(fecha_str, logs_audit)
        cant_mlb = len(marcadores_mlb)
        logs_audit.append(f"⚾ Equipos MLB cargados exitosamente: {cant_mlb}")

        marcadores_futbol = obtener_resultados_futbol_api(fecha_str, logs_audit, partidos_futbol_audit)
        cant_futbol = len(marcadores_futbol) if isinstance(marcadores_futbol, dict) else 0
        logs_audit.append(f"⚽ Equipos Fútbol cargados exitosamente: {cant_futbol}")

        marcadores_nba = obtener_resultados_nba(fecha_str, logs_audit, usar_cache_si_existe=False)
        cant_nba = len(marcadores_nba) if isinstance(marcadores_nba, dict) else 0
        logs_audit.append(f"🏀 Equipos NBA cargados exitosamente: {cant_nba}")

        marcadores_lidom = obtener_resultados_lidom(fecha_str, logs_audit)
        cant_lidom = len(marcadores_lidom) if isinstance(marcadores_lidom, dict) else 0
        logs_audit.append(f"🇩🇴 Equipos LIDOM cargados exitosamente: {cant_lidom}")

        marcadores_totales = {}
        for bloque in (marcadores_mlb, marcadores_futbol, marcadores_nba, marcadores_lidom):
            if isinstance(bloque, dict):
                marcadores_totales.update(bloque)

        ruta_absoluta = os.path.join(app.root_path, RUTA_JSON_MARCADORES)
        with open(ruta_absoluta, 'w', encoding='utf-8') as f:
            json.dump(marcadores_totales, f, ensure_ascii=False, indent=4)

        with open(os.path.join(app.root_path, RUTA_REPORTE_MARCADORES), 'w', encoding='utf-8') as f:
            json.dump({
                "fecha_consulta": fecha_str,
                "total_mlb": cant_mlb,
                "total_futbol": cant_futbol,
                "total_nba": cant_nba,
                "total_lidom": cant_lidom,
                "total_guardado": len(marcadores_totales),
                "logs": logs_audit,
                "partidos_futbol_desglose": partidos_futbol_audit,
                "muestra_partidos": list(marcadores_totales.values())[:15]
            }, f, ensure_ascii=False, indent=2)

        return jsonify({
            "success": True,
            "mensaje": f"Marcadores guardados correctamente para el {fecha_str}.",
            "total_equipos": len(marcadores_totales),
            "cant_mlb": cant_mlb,
            "cant_futbol": cant_futbol,
            "cant_nba": cant_nba,
            "cant_lidom": cant_lidom,
            "logs": logs_audit
        })

    except Exception as e:
        error_detal = traceback.format_exc()
        logs_audit.append(f"💥 ERROR GENERAL EN GUARDAR MARCADORES:\n{error_detal}")
        return jsonify({"success": False, "mensaje": str(e), "trace": error_detal, "logs": logs_audit}), 500


# ==============================================================================
# EVALUACIÓN DE JUGADAS (INCLUYENDO Q1, H1 Y SOLO)
# ==============================================================================
def _obtener_marcadores_para_periodo(datos_partido: dict, tokens_jugada: set):
    """
    Devuelve (sc1_float, sc2_float, listo_bool) según si la jugada es Q1, H1 o juego completo.
    """
    estado_actual = str((datos_partido or {}).get("estado", "")).strip().lower()
    es_q1 = "Q1" in tokens_jugada or "1Q" in tokens_jugada
    es_h1 = "H1" in tokens_jugada or "MT" in tokens_jugada

    if es_q1:
        parcial = (datos_partido or {}).get("parcial_q1")
        if isinstance(parcial, (list, tuple)) and len(parcial) >= 2 and parcial[0] is not None and parcial[1] is not None:
            return float(parcial[0]), float(parcial[1]), True
        # Si ya pasó de Q1 y no vino parcial_q1, sigue faltando el dato
        return 0.0, 0.0, False

    if es_h1:
        parcial = (datos_partido or {}).get("parcial_h1")
        if isinstance(parcial, (list, tuple)) and len(parcial) >= 2 and parcial[0] is not None and parcial[1] is not None:
            return float(parcial[0]), float(parcial[1]), True
        return 0.0, 0.0, False

    estados_finalizados = {"final", "completed", "match finished", "ft", "aot", "aet", "pen"}
    if estado_actual not in estados_finalizados:
        return 0.0, 0.0, False

    try:
        sc1 = float((datos_partido or {}).get("marcador_equipo1", 0))
        sc2 = float((datos_partido or {}).get("marcador_equipo2", 0))
        return sc1, sc2, True
    except (ValueError, TypeError):
        return 0.0, 0.0, False


def evaluar_resultado_jugada(jugada_raw, linea_raw, datos_partido):
    if not datos_partido:
        return "Pendiente"

    jugada_upper = str(jugada_raw or "").upper().strip()
    tokens = {tok for tok in re.split(r'[\s_]+', jugada_upper) if tok}

    sc1, sc2, listo = _obtener_marcadores_para_periodo(datos_partido, tokens)
    if not listo:
        return "Pendiente"

    match_linea = re.search(r'([+-]?\d+(?:\.\d+)?)', str(linea_raw or ""))
    tiene_linea_valida = match_linea is not None
    try:
        val_linea = float(match_linea.group(1)) if match_linea else 0.0
    except (ValueError, TypeError):
        val_linea = 0.0
        tiene_linea_valida = False

    eq1 = str(datos_partido.get("equipo1", "")).strip().upper()
    eq2 = str(datos_partido.get("equipo2", "")).strip().upper()

    # Determinar equipo de la jugada si aplica
    es_eq1 = bool(eq1 and any(len(p) > 2 and p in eq1 for p in tokens))
    es_eq2 = bool(eq2 and any(len(p) > 2 and p in eq2 for p in tokens))

    es_solo = "SOLO" in tokens

    # Total individual de equipo (SOLO)
    if es_solo:
        if not tiene_linea_valida or val_linea <= 0:
            return "Revisar"
        puntos_equipo = sc1 if es_eq1 else sc2
        if re.search(r'(^|[\s_])(ALTA|OVER|A)([\s_]|$)', jugada_upper) or "ALTA" in tokens or "OVER" in tokens:
            return "G" if puntos_equipo > val_linea else ("P" if puntos_equipo < val_linea else "T")
        if re.search(r'(^|[\s_])(BAJA|UNDER|B)([\s_]|$)', jugada_upper) or "BAJA" in tokens or "UNDER" in tokens:
            return "G" if puntos_equipo < val_linea else ("P" if puntos_equipo > val_linea else "T")
        return "Revisar"

    total_puntos = sc1 + sc2

    # Altas / Over de partido o periodo
    if re.search(r'(^|[\s_])(ALTA|OVER|A)([\s_]|$)', jugada_upper) or any(
        kw in jugada_upper for kw in ["ALTA", "OVER", "_A"]
    ):
        if not tiene_linea_valida or val_linea <= 0:
            return "Revisar"
        if total_puntos > val_linea:
            return "G"
        elif total_puntos < val_linea:
            return "P"
        else:
            return "T"

    # Bajas / Under de partido o periodo
    if re.search(r'(^|[\s_])(BAJA|UNDER|B)([\s_]|$)', jugada_upper) or any(
        kw in jugada_upper for kw in ["BAJA", "UNDER", "_B"]
    ):
        if not tiene_linea_valida or val_linea <= 0:
            return "Revisar"
        if total_puntos < val_linea:
            return "G"
        elif total_puntos > val_linea:
            return "P"
        else:
            return "T"

    # ML o Spread / RL
    if es_eq1 and not es_eq2:
        puntos_mi_equipo, puntos_rival = sc1, sc2
    elif es_eq2 and not es_eq1:
        puntos_mi_equipo, puntos_rival = sc2, sc1
    else:
        puntos_mi_equipo, puntos_rival = sc2, sc1

    marcador_ajustado = puntos_mi_equipo + val_linea

    if marcador_ajustado > puntos_rival:
        return "G"
    elif marcador_ajustado < puntos_rival:
        return "P"
    else:
        return "T"


def _buscar_datos_partido(equipo_limpio, mapa_resultados, deporte_pista=None):
    if not equipo_limpio or not mapa_resultados:
        return None

    eq_norm = re.sub(r'\s+', ' ', str(equipo_limpio)).strip().upper()
    if not eq_norm:
        return None

    pista = (deporte_pista or "").strip().upper() or None
    es_corto = len(eq_norm) <= 6

    prioritarios = []
    otros = []

    for eq_key, datos in mapa_resultados.items():
        if not isinstance(datos, dict):
            continue
        key_norm = re.sub(r'\s+', ' ', str(eq_key)).strip().upper()
        if not key_norm:
            continue

        dep_partido = str(datos.get("deporte") or "").strip().upper()
        if not dep_partido and "detectar_deporte_linea" in globals():
            dep_partido = (detectar_deporte_linea(f"{key_norm} {datos.get('juego', '')}") or "").upper()

        if pista and dep_partido == pista:
            prioritarios.append((key_norm, datos))
        else:
            otros.append((key_norm, datos))

    grupos = [prioritarios, otros] if pista else [prioritarios + otros]

    for grupo in grupos:
        if not grupo:
            continue

        for key_norm, datos in grupo:
            if key_norm == eq_norm:
                return datos

        for key_norm, datos in grupo:
            if es_corto:
                if re.search(rf'\b{re.escape(eq_norm)}\b', key_norm):
                    return datos
            elif len(key_norm) >= 4 and (key_norm in eq_norm or eq_norm in key_norm):
                return datos

        if "fuzz" in globals():
            umbral_busqueda = 90 if es_corto else 85
            mejor_score = 0
            mejor_datos = None

            for key_norm, datos in grupo:
                score = fuzz.token_set_ratio(eq_norm, key_norm)
                if score > mejor_score:
                    mejor_score = score
                    mejor_datos = datos

            if mejor_datos and mejor_score >= umbral_busqueda:
                return mejor_datos

    return None


def limpiar_nombre_equipo_evaluacion(jugada_texto: str) -> str:
    if not jugada_texto:
        return ""

    texto = str(jugada_texto).upper().replace("_", " ")
    texto_nfkd = unicodedata.normalize("NFD", texto)
    texto = "".join(c for c in texto_nfkd if unicodedata.category(c) != "Mn")

    etiquetas_ruido = [
        r"\bFUTBOL\b", r"\bFUBOL\b", r"\bBEISBOL\b", r"\bFC\b",
        r"\bMLB\b", r"\bNBA\b", r"\bLIDOM\b",
        r"\bML\b", r"\bRL\b", r"\bSPREAD\b", r"\bPAREJO\b",
        r"\bQ1\b", r"\b1Q\b", r"\bH1\b", r"\bMT\b", r"\bSOLO\b",
        r"\bALTA\b", r"\bBAJA\b", r"\bOVER\b", r"\bUNDER\b"
    ]
    for patron in etiquetas_ruido:
        texto = re.sub(patron, " ", texto, flags=re.IGNORECASE)

    return re.sub(r"\s+", " ", texto).strip()


@app.route('/pintar_resultados_tabla', methods=['POST'])
def pintar_resultados_tabla():
    try:
        data = request.json or {}
        filas = data.get('filas', [])

        candidatos = [
            "marcadores_guardados.json",
            "resultados_nba.json",
            "cache_balldontlie_nba.json",
        ]

        mapa_combinado = {}
        archivos_cargados = 0

        for nombre_archivo in candidatos:
            ruta_json = (
                nombre_archivo
                if os.path.isabs(nombre_archivo)
                else os.path.join(app.root_path, nombre_archivo)
            )
            if not os.path.exists(ruta_json):
                continue

            with open(ruta_json, 'r', encoding='utf-8') as f:
                contenido = json.load(f)

            if not isinstance(contenido, dict):
                continue

            if "data" in contenido and isinstance(contenido["data"], list) and not any(
                isinstance(v, dict) and ("marcador_equipo1" in v or "estado" in v)
                for v in contenido.values()
            ):
                for g in contenido["data"]:
                    status = str(g.get("status") or "Final").strip()
                    visitor = (g.get("visitor_team") or {}).get("full_name") or (g.get("visitor_team") or {}).get("name") or ""
                    home = (g.get("home_team") or {}).get("full_name") or (g.get("home_team") or {}).get("name") or ""
                    if not visitor or not home:
                        continue

                    try:
                        eq1 = normalizar_linea_apuesta(visitor, deporte_pista="NBA") if "normalizar_linea_apuesta" in globals() else visitor.strip().upper()
                        eq2 = normalizar_linea_apuesta(home, deporte_pista="NBA") if "normalizar_linea_apuesta" in globals() else home.strip().upper()
                    except Exception:
                        eq1 = visitor.strip().upper()
                        eq2 = home.strip().upper()

                    sc1 = str(0 if g.get("visitor_team_score") is None else g.get("visitor_team_score"))
                    sc2 = str(0 if g.get("home_team_score") is None else g.get("home_team_score"))
                    parciales = _extraer_parciales_balldontlie(g)

                    obj = {
                        "deporte": "NBA",
                        "juego": f"{eq1} {sc1} - {sc2} {eq2} ({status})",
                        "estado": status,
                        "extratiempo": False,
                        "estado_raw": status,
                        "equipo1": eq1,
                        "marcador_equipo1": sc1,
                        "equipo2": eq2,
                        "marcador_equipo2": sc2,
                        "parcial_q1": parciales["q1"],
                        "parcial_h1": parciales["h1"],
                    }
                    mapa_combinado.setdefault(eq1, {"jugada": eq1, **obj})
                    mapa_combinado.setdefault(eq2, {"jugada": eq2, **obj})
                archivos_cargados += 1
            else:
                for k, v in contenido.items():
                    if isinstance(v, dict):
                        clave = str(k).strip().upper()
                        if clave not in mapa_combinado:
                            item = dict(v)
                            if not item.get("deporte"):
                                if "nba" in nombre_archivo.lower():
                                    item["deporte"] = "NBA"
                                elif "detectar_deporte_linea" in globals():
                                    dep_inferido = detectar_deporte_linea(f"{clave} {item.get('juego', '')}")
                                    if dep_inferido:
                                        item["deporte"] = dep_inferido
                            mapa_combinado[clave] = item
                archivos_cargados += 1

        if archivos_cargados == 0 or not mapa_combinado:
            return jsonify({
                "success": False,
                "mensaje": "No se encontró 'marcadores_guardados.json'. Primero presiona 'Consultar API'."
            }), 400

        etiquetas_ignorar = {"", "PARLEY", "MLB", "LIDOM", "NBA", "FUTBOL", "FÚTBOL", "BÉISBOL", "BEISBOL"}

        for fila in filas:
            if not isinstance(fila, dict) or fila.get('es_encabezado'):
                continue

            jugada_raw = str(fila.get('jugada', '')).strip().upper()
            linea_raw = str(fila.get('linea', '0.0')).strip()

            if jugada_raw in etiquetas_ignorar or not re.search(r'[A-ZÁÉÍÓÚÑ]', jugada_raw):
                fila['resultado'] = "-"
                fila['extratiempo'] = False
                fila['estado_raw'] = ""
                continue

            deporte_pista = None
            if "detectar_deporte_linea" in globals():
                deporte_pista = detectar_deporte_linea(jugada_raw)

            nombre_limpio = limpiar_nombre_equipo_evaluacion(jugada_raw)
            datos_partido = _buscar_datos_partido(nombre_limpio or jugada_raw, mapa_combinado, deporte_pista=deporte_pista)

            fila['resultado'] = evaluar_resultado_jugada(jugada_raw, linea_raw, datos_partido)
            fila['extratiempo'] = bool((datos_partido or {}).get('extratiempo', False))
            fila['estado_raw'] = (datos_partido or {}).get('estado_raw', '')

        return jsonify({
            "success": True,
            "filas": filas
        })

    except Exception as e:
        return jsonify({
            "success": False,
            "mensaje": f"Error al pintar resultados: {str(e)}",
            "trace": traceback.format_exc()
        }), 500
#-------------REPORTES--------------------


@app.route('/reporte')
def ver_reporte():
    ruta_absoluta = os.path.join(app.root_path, RUTA_REPORTE_JSON)
    reporte_datos = []
    
    if os.path.exists(ruta_absoluta):
        with open(ruta_absoluta, 'r', encoding='utf-8') as f:
            try:
                reporte_datos = json.load(f)
            except Exception:
                reporte_datos = []

    return render_template('reporte.html', reporte=reporte_datos)
@app.route('/reporte_pikes_futbol')
def ver_reporte_pikes_futbol():
    ruta_absoluta = os.path.join(app.root_path, 'reporte_pikes_futbol.json')
    datos = {}
    if os.path.exists(ruta_absoluta):
        with open(ruta_absoluta, 'r', encoding='utf-8') as f:
            try: datos = json.load(f)
            except Exception: pass
    return render_template('reporte_pikes.html', datos=datos)


@app.route('/reporte_marcadores')
def ver_reporte_marcadores():
    ruta_absoluta = os.path.join(app.root_path, RUTA_REPORTE_MARCADORES)
    datos = {}
    if os.path.exists(ruta_absoluta):
        with open(ruta_absoluta, 'r', encoding='utf-8') as f:
            try: datos = json.load(f)
            except Exception: pass
    return render_template('reporte_marcadores.html', datos=datos)





    #-----------------gestor de equipos-------

    import urllib.parse

RUTA_LIGAS_FUTBOL = 'ligas_futbol_api.json'
RUTA_EQUIPOS_FUTBOL = 'equipos_futbol_api.json'

@app.route('/obtener_ligas_futbol', methods=['GET'])
def obtener_ligas_futbol():
    url = "https://www.thesportsdb.com/api/v1/json/3/all_leagues.php"
    ruta_absoluta = os.path.join(app.root_path, 'ligas_futbol_api.json')
    ligas_futbol = []

    try:
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            data = response.json()
            all_leagues = data.get("leagues", []) or []
            
            for league in all_leagues:
                if league.get("strSport") == "Soccer":
                    ligas_futbol.append({
                        "id_liga": league.get("idLeague"),
                        "nombre_liga": league.get("strLeague"),
                        "alternate": league.get("strLeagueAlternate")
                    })

            ligas_futbol.sort(key=lambda x: x["nombre_liga"])

            with open(ruta_absoluta, 'w', encoding='utf-8') as f:
                json.dump(ligas_futbol, f, ensure_ascii=False, indent=4)

            return jsonify({"success": True, "total": len(ligas_futbol), "ligas": ligas_futbol})
        else:
            return jsonify({"success": False, "mensaje": f"Error API externa: Status {response.status_code}"}), 400

    except Exception as e:
        print("Error en /obtener_ligas_futbol:", traceback.format_exc())
        return jsonify({"success": False, "mensaje": str(e)}), 500


@app.route('/importar_equipos_por_liga', methods=['POST'])
def importar_equipos_por_liga():
    try:
        data = request.json or {}
        nombre_liga = data.get("nombre_liga", "").strip()

        if not nombre_liga:
            return jsonify({"success": False, "mensaje": "Se requiere el nombre de la liga"}), 400

        liga_encoded = urllib.parse.quote(nombre_liga)
        url = f"https://www.thesportsdb.com/api/v1/json/3/search_all_teams.php?l={liga_encoded}"

        response = requests.get(url, timeout=12)
        if response.status_code != 200:
            return jsonify({"success": False, "mensaje": f"Error API externa: Status {response.status_code}"}), 400

        data_json = response.json()
        teams = data_json.get("teams") or []

        if not teams:
            return jsonify({"success": True, "mensaje": f"No se encontraron equipos para: {nombre_liga}", "nuevos_guardados": 0, "equipos_recibidos": 0, "total_equipos_db": 0})

        ruta_absoluta = os.path.join(app.root_path, 'equipos_futbol_api.json')
        equipos_db = {}
        if os.path.exists(ruta_absoluta):
            try:
                with open(ruta_absoluta, 'r', encoding='utf-8') as f:
                    equipos_db = json.load(f)
            except Exception:
                equipos_db = {}

        nuevos_agregados = 0
        for team in teams:
            id_team = team.get("idTeam")
            team_name = team.get("strTeam", "").strip()

            if id_team and id_team not in equipos_db:
                equipos_db[id_team] = {
                    "id_equipo": id_team,
                    "nombre_oficial": team_name,
                    "liga": nombre_liga,
                    "pais": team.get("strCountry", ""),
                    "insignia": team.get("strBadge", "")
                }
                nuevos_agregados += 1

        with open(ruta_absoluta, 'w', encoding='utf-8') as f:
            json.dump(equipos_db, f, ensure_ascii=False, indent=4)

        return jsonify({
            "success": True,
            "liga": nombre_liga,
            "equipos_recibidos": len(teams),
            "nuevos_guardados": nuevos_agregados,
            "total_equipos_db": len(equipos_db)
        })

    except Exception as e:
        print("Error en /importar_equipos_por_liga:", traceback.format_exc())
        return jsonify({"success": False, "mensaje": str(e)}), 500

@app.route('/gestor_equipos')
def gestor_equipos_view():
    return render_template('gestor_equipos.html')

import json
import os
import hashlib

def registrar_equipo_dinamico(nombre_oficial, liga="General", pais="Global", ruta_json="equipos_futbol_api.json"):
    """
    Guarda de forma acumulativa y sin duplicados el equipo consultado en el JSON oficial.
    Genera un ID único (hash de 8 caracteres) basado en el nombre.
    """
    if not nombre_oficial or nombre_oficial == "SIN NOMBRE":
        return None

    # Generar un ID único permanente simple basado en el nombre normalizado
    id_equipo = f"PROM_{hashlib.md5(nombre_oficial.upper().encode('utf-8')).hexdigest()[:8]}"

    # Cargar JSON existente
    equipos_db = {}
    if os.path.exists(ruta_json):
        try:
            with open(ruta_json, "r", encoding="utf-8") as f:
                equipos_db = json.load(f)
        except Exception:
            equipos_db = {}

    # Registrar o actualizar si no existe
    if id_equipo not in equipos_db:
        equipos_db[id_equipo] = {
            "id_equipo": id_equipo,
            "nombre_oficial": nombre_oficial,
            "liga": liga,
            "pais": pais,
            "insignia": ""
        }
        try:
            with open(ruta_json, "w", encoding="utf-8") as f:
                json.dump(equipos_db, f, ensure_ascii=False, indent=4)
        except Exception as e:
            print(f"Error guardando equipos: {e}")

    return id_equipo
# ==============================================================================
# 5. EJECUCIÓN
# ==============================================================================
if __name__ == '__main__':
    app.run(debug=True)