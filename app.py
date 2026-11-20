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


JSON_MLB_PATH = 'equipos_mlb_oficiales.json'
JSON_FUTBOL_PATH = 'equipos_futbol_oficiales.json'
JSON_NBA_PATH = 'equipos_nba_oficiales.json'
JSON_UFC_PATH = 'peleadores_ufc_oficiales.json'
JSON_PIKES_PATH = 'pikeshoy.json'


def cargar_json_seguro(path):
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except Exception:
            pass
    return []


def cargar_equipos_mlb():
    return cargar_json_seguro(JSON_MLB_PATH)


def cargar_equipos_futbol():
    return cargar_json_seguro(JSON_FUTBOL_PATH)


def cargar_equipos_nba():
    return cargar_json_seguro(JSON_NBA_PATH)


def cargar_peleadores_ufc():
    return cargar_json_seguro(JSON_UFC_PATH)


# Preparación global del índice de búsqueda para thefuzz
alias_to_oficial = {}
candidatos_busqueda = []

ESTADO_DEPORTES_PATH = 'estado_deportes.json'

DEPORTES_ACTIVOS_DEFAULT = {
    "mlb": False,    # Apagado por defecto mientras no haya temporada de MLB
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
                    for k in ("mlb", "nba", "futbol"):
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

    estado_deportes_actual = cargar_estado_deportes()
    todas_entidades = []

    if estado_deportes_actual.get("mlb", False):
        todas_entidades.extend(cargar_equipos_mlb())
    if estado_deportes_actual.get("nba", True):
        todas_entidades.extend(cargar_equipos_nba())
    if estado_deportes_actual.get("futbol", True):
        todas_entidades.extend(cargar_equipos_futbol())

    alias_to_oficial.clear()
    candidatos_tmp = set()

    for item in todas_entidades:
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
                alias_to_oficial[alias_clean] = nombre_oficial
                candidatos_tmp.add(alias_clean)

    candidatos_busqueda = list(candidatos_tmp)

inicializar_indice_normalizador()

SUFIJOS_MERCADO = ["ALTA", "BAJA", "RL", "MLB", "NBA", "PARLEY", "DIRECTA", "ML", "PAREJO"]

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


def normalizar_linea_apuesta(cadena_raw: str, umbral: int = 70, logs_list: list = None) -> str:
    """
    Normaliza el nombre del equipo usando un pipeline multi-capa:
    1. Filtro exacto / Mapa directo de alias (Alias -> Oficial)
    2. Limpieza de ruido, acentos y sufijos de mercado
    3. Fuzzy matching con thefuzz como fallback
    """
    def log(msg):
        if logs_list is not None:
            logs_list.append(msg)

    log(f"   🔍 Normalizando: '{cadena_raw}'")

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

    # --- PASO 3: Búsqueda Exacta Directa en Alias ---
    if nombre_limpio in alias_to_oficial:
        nombre_oficial = alias_to_oficial[nombre_limpio]
        resultado = f"{nombre_oficial}_{'_'.join(partes_sufijo)}" if partes_sufijo else nombre_oficial
        log(f"      └─ ✅ MATCH EXACTO: '{nombre_limpio}' ──> '{nombre_oficial}' | Final: '{resultado}'")
        return resultado

    # --- PASO 4: Fallback con TheFuzz (Fuzzy Matching) ---
    match, score = process.extractOne(
        nombre_limpio, 
        candidatos_busqueda, 
        scorer=fuzz.token_sort_ratio
    )

    if score >= umbral:
        nombre_oficial = alias_to_oficial[match]
        resultado = f"{nombre_oficial}_{'_'.join(partes_sufijo)}" if partes_sufijo else nombre_oficial
        log(f"      └─ 🎯 FUZZY MATCH ({score}%): Match '{match}' ──> Oficial '{nombre_oficial}' | Final: '{resultado}'")
        return resultado

    log(f"      └─ ⚠️ NO RECONOCIDO ({score}% < Umbral {umbral}%). Mejor intento: '{match}'")
    return cadena_raw


# ==============================================================================
# 3. FUNCIONES DE LÓGICA INTERNA (OCR, LIMPIEZA Y MANEJO DE DATOS)
# ==============================================================================
# Lista de palabras clave que representan separadores de deporte/categoría en el Excel
SEPARADORES_DEPORTE = [
    "FUTBOL", "FÚTBOL", "FC", "MLB", "PELOTA", "BEISBOL", "BÉISBOL", 
    "BASKETBALL", "BASKET", "NBA", "UFC", "BOXEO","Futboll"
]
def limpiar_jugadas(texto_crudo, logs_list: list = None):
    def log(msg):
        if logs_list is not None:
            logs_list.append(msg)

    if pd.isna(texto_crudo) or str(texto_crudo).strip() == '' or str(texto_crudo).strip().lower() == 'nan':
        return pd.Series([np.nan, np.nan, np.nan, np.nan, "Pendiente", False])

    texto = str(texto_crudo).strip()

    # --- OMITIR SEPARADORES DE DEPORTE/CATEGORÍA ---
    # Limpiamos emojis y caracteres especiales para evaluar solo el texto puro
    texto_solo_letras = re.sub(r'[^A-Za-zÁÉÍÓÚáéíóúÑñ]', '', texto).upper()
    
    if texto_solo_letras in SEPARADORES_DEPORTE:
        log(f"🏷️ SEPARADOR DE DEPORTE DETECTADO ('{texto}'): Se omite el procesamiento.")
        return pd.Series([np.nan, np.nan, np.nan, np.nan, "Ignorado", True])

    # 1. Detección de Encabezado (Nombre de Cliente/Jugador)
    match_header = re.search(r'\]\s*Deportes:\s*(.*)', texto, re.IGNORECASE)
    if match_header:
        nombre = match_header.group(1).strip().upper()
        nombre = re.sub(r'[^\w\s]', '', nombre).strip()
        log(f"👤 ENCABEZADO DETECTADO: Jugador '{nombre}'")
        return pd.Series([nombre, np.nan, np.nan, np.nan, "Pendiente", True])

    # 2. Reemplazo de palabras clave de montos
    texto_modificado = re.sub(r'(?i)(\d+)\s*mil\b', r'\g<1>000', texto)

    # 3. Detección de ALTA / BAJA
    tipo_ab = None
    match_ab = re.search(r'\b(ALTA|BAJA)\b', texto_modificado, re.IGNORECASE)
    if match_ab:
        tipo_ab = match_ab.group(1).upper()
        texto_modificado = re.sub(r'\b(ALTA|BAJA)\b', '', texto_modificado, flags=re.IGNORECASE)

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
    es_parley = re.search(r'\b(TRIPLE|TRIPLETE|SESTETA|TRIPLETA|QUINTETO|TRIPLETAS|TIPLETA|TRIPLETA|CUARTETA|CUARTETAS|QUINTETA|QUINTETAS|SEXTETA|SEXTETAS|QUINTA|\d+\s*CON)\b', jugada, re.IGNORECASE)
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

        if tipo_ab:
            jugada = f"{jugada}_{tipo_ab}" if jugada else tipo_ab

        # Normalización con Fuzzy Matching (thefuzz)
        jugada = normalizar_linea_apuesta(jugada, logs_list=logs_list)

    log(f"📊 RESULTADO FINAL -> Jugada: '{jugada}' | Monto: {monto} | Línea: {linea}")
    return pd.Series([jugada, monto, linea, np.nan, "Pendiente", False])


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

        if deporte not in ("mlb", "nba", "futbol"):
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

            for i, row in df.iterrows():
                # 1. Asignación garantizada de texto_raw al inicio del bucle
                texto_raw = str(row[primera_columna]).strip()

                # 2. Validación de celda vacía
                if not texto_raw or texto_raw.lower() == 'nan':
                    continue

                logs_fila = []
                
                # 3. Procesar jugada y extraer serie limpia
                serie_limpia = limpiar_jugadas(texto_raw, logs_list=logs_fila)

                jugada_limpia = serie_limpia[0]
                monto_extraido = serie_limpia[1] if pd.notna(serie_limpia[1]) else ''
                linea_extraida = serie_limpia[2] if pd.notna(serie_limpia[2]) else ''
                logro_extraido = serie_limpia[3] if pd.notna(serie_limpia[3]) else ''
                resultado_estado = serie_limpia[4] if pd.notna(serie_limpia[4]) else 'Pendiente'
                es_encabezado = serie_limpia[5]

                # 4. Descarte de separadores de deporte (Si es separador, no guarda en el reporte)
                if es_encabezado and pd.isna(jugada_limpia):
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

                # 7. Lógica de asignación a la tabla principal
                if es_encabezado:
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

    equipos_futbol = cargar_equipos_futbol()
    nombres_futbol = [eq.get('nombre_oficial') for eq in equipos_futbol if 'nombre_oficial' in eq]

    equipos_nba = cargar_equipos_nba()
    nombres_nba = [eq.get('nombre_oficial') for eq in equipos_nba if 'nombre_oficial' in eq]

    return render_template(
        'index.html',
        filas=jugadas,
        jugadas=jugadas,
        nombres_oficiales=nombres_oficiales,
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
    futbol_list = cargar_equipos_futbol()
    nba_list = cargar_equipos_nba()
    ufc_list = cargar_peleadores_ufc()
    
    conteos = {
        'mlb': len(mlb_list),
        'futbol': len(futbol_list),
        'nba': len(nba_list),
        'ufc': len(ufc_list)
    }
    
    if deporte_activo == 'futbol':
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

@app.route('/agregar_equivalencia', methods=['POST'])
def agregar_equivalencia():
    try:
        data = request.json or {}
        oficial = data.get('oficial', '').strip().upper()
        alias = data.get('alias', '').strip().upper()

        if not oficial or not alias:
            return jsonify({"success": False, "mensaje": "Faltan datos (equipo oficial o alias)."}), 400

        equipos = cargar_equipos_mlb()
        encontrado = False

        for equipo in equipos:
            if equipo.get('nombre_oficial', '').upper() == oficial:
                aliases = equipo.get('aliases', [])
                if alias not in [a.upper() for a in aliases]:
                    aliases.append(alias)
                    equipo['aliases'] = aliases
                    encontrado = True
                else:
                    return jsonify({"success": True, "mensaje": f"El alias '{alias}' ya existía para {oficial}."})
                break

        if encontrado:
            with open(JSON_MLB_PATH, 'w', encoding='utf-8') as f:
                json.dump(equipos, f, ensure_ascii=False, indent=4)
            
            inicializar_indice_normalizador()
            return jsonify({"success": True, "mensaje": f"Alias '{alias}' guardado exitosamente para {oficial}."})
        else:
            return jsonify({"success": False, "mensaje": f"No se encontró el equipo oficial '{oficial}'."}), 404

    except Exception as e:
        print(f"❌ Error en /agregar_equivalencia: {e}")
        return jsonify({"success": False, "mensaje": str(e)}), 500

@app.route('/agregar_equivalencia_futbol', methods=['POST'])
def agregar_equivalencia_futbol():
    try:
        data = request.json or {}
        oficial = data.get('oficial', '').strip().upper()
        alias = data.get('alias', '').strip().upper()

        if not oficial or not alias:
            return jsonify({"success": False, "mensaje": "Faltan datos (equipo oficial o alias)."}), 400

        equipos = cargar_equipos_futbol()
        encontrado = False

        for equipo in equipos:
            if equipo.get('nombre_oficial', '').upper() == oficial:
                aliases = equipo.get('aliases', [])
                if alias not in [a.upper() for a in aliases]:
                    aliases.append(alias)
                    equipo['aliases'] = aliases
                    encontrado = True
                else:
                    return jsonify({"success": True, "mensaje": f"El alias '{alias}' ya existía para {oficial}."})
                break

        if encontrado:
            with open(JSON_FUTBOL_PATH, 'w', encoding='utf-8') as f:
                json.dump(equipos, f, ensure_ascii=False, indent=4)
            
            inicializar_indice_normalizador()
            return jsonify({"success": True, "mensaje": f"Alias '{alias}' guardado para {oficial}."})
        else:
            return jsonify({"success": False, "mensaje": f"No se encontró el equipo oficial '{oficial}'."}), 404

    except Exception as e:
        print(f"❌ Error en /agregar_equivalencia_futbol: {e}")
        return jsonify({"success": False, "mensaje": str(e)}), 500

@app.route('/agregar_equivalencia_nba', methods=['POST'])
def agregar_equivalencia_nba():
    try:
        data = request.json or {}
        oficial = data.get('oficial', '').strip().upper()
        alias = data.get('alias', '').strip().upper()

        if not oficial or not alias:
            return jsonify({"success": False, "mensaje": "Faltan datos (equipo oficial o alias)."}), 400

        equipos = cargar_equipos_nba()
        encontrado = False

        for equipo in equipos:
            if equipo.get('nombre_oficial', '').upper() == oficial:
                aliases = equipo.get('aliases', [])
                if alias not in [a.upper() for a in aliases]:
                    aliases.append(alias)
                    equipo['aliases'] = aliases
                    encontrado = True
                else:
                    return jsonify({"success": True, "mensaje": f"El alias '{alias}' ya existía para {oficial}."})
                break

        if encontrado:
            with open(JSON_NBA_PATH, 'w', encoding='utf-8') as f:
                json.dump(equipos, f, ensure_ascii=False, indent=4)
            
            inicializar_indice_normalizador()
            return jsonify({"success": True, "mensaje": f"Alias '{alias}' guardado exitosamente para {oficial}."})
        else:
            return jsonify({"success": False, "mensaje": f"No se encontró el equipo oficial '{oficial}'."}), 404

    except Exception as e:
        print(f"❌ Error en /agregar_equivalencia_nba: {e}")
        return jsonify({"success": False, "mensaje": str(e)}), 500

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

# ==============================================================================
# BÚSQUEDA Y GUARDADO DE RESULTADOS MLB EN JSON
# ==============================================================================

RUTA_JSON_MARCADORES = 'marcadores_guardados.json'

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

            # Normalización segura
            try:
                away_team = normalizar_linea_apuesta(raw_away) if 'normalizar_linea_apuesta' in globals() else raw_away.upper()
                home_team = normalizar_linea_apuesta(raw_home) if 'normalizar_linea_apuesta' in globals() else raw_home.upper()
            except Exception:
                away_team = raw_away.upper()
                home_team = raw_home.upper()

            away_score = str(away.get("score", 0))
            home_score = str(home.get("score", 0))

            texto_juego = f"{away_team} {away_score} - {home_score} {home_team} ({status})"

            objeto_resultado = {
                "juego": texto_juego,
                "estado": status,
                "equipo1": away_team,
                "marcador_equipo1": away_score,
                "equipo2": home_team,
                "marcador_equipo2": home_score
            }

            dict_away = {"jugada": away_team, **objeto_resultado}
            dict_home = {"jugada": home_team, **objeto_resultado}

            marcadores[away_team] = dict_away
            marcadores[home_team] = dict_home

    except Exception as e:
        logs_audit.append(f"💥 Excepción al consultar MLB API: {str(e)}")

    return marcadores

import os
import json
import requests

BALLDONTLIE_API_KEY = os.environ.get("BALLDONTLIE_API_KEY", "ba916b68-7350-4df9-a6b6-08a0a35bfefc")
BALLDONTLIE_GAMES_URL = "https://api.balldontlie.io/v1/games"


def obtener_resultados_nba(fecha_str, logs_audit=None, usar_cache_si_existe=False):
    if logs_audit is None:
        logs_audit = []

    marcadores = {}
    base_dir = os.path.dirname(os.path.abspath(__file__))
    ruta_cache = os.path.join(base_dir, "cache_balldontlie_nba.json")

    try:
        if usar_cache_si_existe and os.path.exists(ruta_cache):
            logs_audit.append(f"🏀 Leyendo marcadores NBA desde caché: {os.path.basename(ruta_cache)}")
            with open(ruta_cache, "r", encoding="utf-8") as f:
                data = json.load(f)
        else:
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

            if response.status_code != 200:
                logs_audit.append(f"❌ Error API BallDontLie: Status {response.status_code} - {response.text[:200]}")
                return marcadores

            data = response.json()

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
                away_team = normalizar_linea_apuesta(raw_away) if "normalizar_linea_apuesta" in globals() else raw_away.upper()
                home_team = normalizar_linea_apuesta(raw_home) if "normalizar_linea_apuesta" in globals() else raw_home.upper()
            except Exception:
                away_team = raw_away.upper()
                home_team = raw_home.upper()

            away_score = str(0 if g.get("visitor_team_score") is None else g.get("visitor_team_score"))
            home_score = str(0 if g.get("home_team_score") is None else g.get("home_team_score"))

            texto_juego = f"{away_team} {away_score} - {home_score} {home_team} ({status})"

            objeto_resultado = {
                "juego": texto_juego,
                "estado": status,
                "equipo1": away_team,
                "marcador_equipo1": away_score,
                "equipo2": home_team,
                "marcador_equipo2": home_score,
            }

            marcadores[away_team] = {"jugada": away_team, **objeto_resultado}
            marcadores[home_team] = {"jugada": home_team, **objeto_resultado}

    except Exception as e:
        logs_audit.append(f"💥 Excepción al consultar BallDontLie NBA: {str(e)}")

    return marcadores

import requests
import json
import os
import re
from datetime import datetime, timedelta
from flask import jsonify, render_template, request

RUTA_REPORTE_MARCADORES = 'reporte_marcadores.json'

import requests
from bs4 import BeautifulSoup
import datetime

import datetime
import requests

import requests

@app.route('/guardar_marcadores_api', methods=['POST'])
def guardar_marcadores_api():
    logs_audit = []
    partidos_futbol_audit = []
    
    try:
        data = request.json or {}
        opcion_fecha = str(data.get('fecha_consulta', 'ayer')).strip().lower()

        if opcion_fecha == 'hoy':
            fecha_obj = datetime.datetime.now()
        elif opcion_fecha == 'antier':
            fecha_obj = datetime.datetime.now() - timedelta(days=2)
        else:
            fecha_obj = datetime.datetime.now() - timedelta(days=1)

        fecha_str = fecha_obj.strftime('%Y-%m-%d')
        logs_audit.append(f"📅 Consultando marcadores para la fecha: {fecha_str}")

        # 1. Cargar MLB
        marcadores_mlb = obtener_resultados_mlb(fecha_str, logs_audit)
        cant_mlb = len(marcadores_mlb)
        logs_audit.append(f"⚾ Equipos MLB cargados exitosamente: {cant_mlb}")

        # 2. Cargar Fútbol
        marcadores_futbol = obtener_resultados_futbol_api(fecha_str, logs_audit, partidos_futbol_audit)
        cant_futbol = len(marcadores_futbol) if isinstance(marcadores_futbol, dict) else 0
        logs_audit.append(f"⚽ Equipos Fútbol cargados exitosamente: {cant_futbol}")

        # 3. Cargar NBA
        marcadores_nba = obtener_resultados_nba(fecha_str, logs_audit)
        cant_nba = len(marcadores_nba) if isinstance(marcadores_nba, dict) else 0
        logs_audit.append(f"🏀 Equipos NBA cargados exitosamente: {cant_nba}")

        # 4. Fusionar diccionarios
        marcadores_totales = {}
        if isinstance(marcadores_mlb, dict):
            marcadores_totales.update(marcadores_mlb)
        if isinstance(marcadores_futbol, dict):
            marcadores_totales.update(marcadores_futbol)
        if isinstance(marcadores_nba, dict):
            marcadores_totales.update(marcadores_nba)

        # 5. Guardar archivo de marcadores
        ruta_absoluta = os.path.join(app.root_path, RUTA_JSON_MARCADORES)
        with open(ruta_absoluta, 'w', encoding='utf-8') as f:
            json.dump(marcadores_totales, f, ensure_ascii=False, indent=4)

        # 6. Guardar reporte de auditoría completo
        with open(os.path.join(app.root_path, RUTA_REPORTE_MARCADORES), 'w', encoding='utf-8') as f:
            json.dump({
                "fecha_consulta": fecha_str,
                "total_mlb": cant_mlb,
                "total_futbol": cant_futbol,
                "total_nba": cant_nba,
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
            "cant_nba": cant_nba
        })

    except Exception as e:
        error_detal = traceback.format_exc()
        logs_audit.append(f"💥 ERROR GENERAL EN GUARDAR MARCADORES:\n{error_detal}")
        return jsonify({"success": False, "mensaje": str(e), "trace": error_detal}), 500


def obtener_resultados_futbol_api(fecha_str, logs_audit=None, partidos_audit=None):
    if logs_audit is None: logs_audit = []
    if partidos_audit is None: partidos_audit = []

    marcadores = {}
    API_KEY = "d9eb8586e665d04f6dd5338bedcad974"
    url = "https://v3.football.api-sports.io/fixtures"
    
    headers = {"x-apisports-key": API_KEY}
    params = {"date": fecha_str}

    # 🛑 LISTA BLANCA DE LIGAS PRINCIPALES (Evita la basura de 1200 partidos)
    LIGAS_PERMITIDAS = {
        39,   # Premier League (Inglaterra)
        40,   # Championship / Segunda División (Inglaterra)
        45,   # FA Cup (Inglaterra)
        140,  # La Liga (España)
        141,  # Segunda División / LaLiga 2 (España)
        143,  # Copa del Rey (España)
        135,  # Serie A (Italia)
        78,   # Bundesliga (Alemania)
        61,   # Ligue 1 (Francia)
        2,    # UEFA Champions League
        3,    # UEFA Europa League
        262,  # Liga MX (México)
        128,  # Liga Profesional Argentina
        13,   # Copa Libertadores
        14,   # Copa Sudamericana
        71,   # Brasileirao (Brasil)
        253,  # MLS (Estados Unidos)
        94,  # Primera Liga (Portugal)
        204,  # Ssuper Liga (turkia)
        119,  # Ssuper Liga (demark)
        120,  # Primera Liga (Demark)
        1141,  # Brasileirao serie B (Brasil)
        46,  # EFL Trophy (ENGLAND)
        40,  # Championship (ENGLAND)
        45,  #FA Cup(ENGLAND)
        143,  #COPA DEL REY (ESPÑA)
        81,  #supercopa de alemania (germany)
        529,  #COPA  (germany)
        90,  #KNVB Beker  (netherland)
        203,  #super liga  (turkia)
        252,  #Division Profesional - Clausura  (paraguay)
        5,  # UEFA NATIONAL LEAGUE
        10,  # AMISTOSOS INTERNACIONALES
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

        for idx, item in enumerate(lista_partidos):
            try:
                fixture = item.get("fixture", {})
                status_short = fixture.get("status", {}).get("short", "")

                # Filtrar únicamente partidos finalizados
                if status_short not in ["FT", "AET", "PEN"]:
                    continue

                league = item.get("league", {})
                liga_id = league.get("id")

                # Filtrar estrictamente por las ligas permitidas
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
                home_team = func_normalizar(raw_home) if callable(func_normalizar) else raw_home.upper()
                away_team = func_normalizar(raw_away) if callable(func_normalizar) else raw_away.upper()

                texto_juego = f"{away_team} {away_score} - {home_score} {home_team} (Final)"

                objeto_resultado = {
                    "juego": texto_juego,
                    "estado": "Final",
                    "equipo1": away_team,
                    "marcador_equipo1": away_score,
                    "equipo2": home_team,
                    "marcador_equipo2": home_score
                }

                marcadores[away_team] = {"jugada": away_team, **objeto_resultado}
                marcadores[home_team] = {"jugada": home_team, **objeto_resultado}

                # ✅ AGREGAR AUDITORÍA PARA QUE APAREZCA EL DESGLOSE EN LA VISTA WEB
                partidos_audit.append({
                    "index": partidos_filtrados,
                    "fixture_id": fixture.get("id"),
                    "liga": liga_nombre,
                    "home": home_team,
                    "away": away_team,
                    "home_score": home_score,
                    "away_score": away_score,
                    "status_raw": status_short,
                    "estado_evaluado": "Final"
                })

            except Exception as inner_e:
                continue

        logs_audit.append(f"✅ Partidos filtrados de ligas principales procesados: {partidos_filtrados}")

    except Exception as e:
        logs_audit.append(f"💥 Excepción crítica en Fútbol API: {str(e)}")

    return marcadores

import os
import re
import json
from flask import request, jsonify

# Ajusta estos nombres de archivo según como guardes los JSON de cada deporte en app.root_path
RUTAS_JSON_DEPORTE = {
    "MLB": os.environ.get("RUTA_JSON_MLB", "resultados_mlb.json"),
    "NBA": os.environ.get("RUTA_JSON_NBA", "resultados_nba.json"),
    "FUTBOL": os.environ.get("RUTA_JSON_FUTBOL", "resultados_futbol.json"),
}


def evaluar_resultado_jugada(jugada_raw, linea_raw, datos_partido):
    # Acepta partidos finalizados de APIs/fuentes (MLB, Fútbol, NBA / BallDontLie)
    estados_finalizados = {"Final", "Completed", "Match Finished", "FT", "AOT"}
    estado_actual = str((datos_partido or {}).get("estado", "")).strip()

    if not datos_partido or estado_actual not in estados_finalizados:
        return "Pendiente"

    jugada_upper = str(jugada_raw).upper().strip()

    try:
        match_linea = re.search(r'([+-]?\d+(?:\.\d+)?)', str(linea_raw))
        val_linea = float(match_linea.group(1)) if match_linea else 0.0
    except (ValueError, TypeError):
        val_linea = 0.0

    try:
        eq1 = str(datos_partido.get("equipo1", "")).strip().upper()
        sc1 = float(datos_partido.get("marcador_equipo1", 0))

        eq2 = str(datos_partido.get("equipo2", "")).strip().upper()
        sc2 = float(datos_partido.get("marcador_equipo2", 0))
    except (ValueError, TypeError):
        return "-"

    total_puntos = sc1 + sc2

    # Altas / Over
    if re.search(r'(^|[\s_])(ALTA|OVER|A)([\s_]|$)', jugada_upper) or any(
        kw in jugada_upper for kw in ["ALTA", "OVER", "_A"]
    ):
        if total_puntos > val_linea:
            return "G"
        elif total_puntos < val_linea:
            return "P"
        else:
            return "T"

    # Bajas / Under
    if re.search(r'(^|[\s_])(BAJA|UNDER|B)([\s_]|$)', jugada_upper) or any(
        kw in jugada_upper for kw in ["BAJA", "UNDER", "_B"]
    ):
        if total_puntos < val_linea:
            return "G"
        elif total_puntos > val_linea:
            return "P"
        else:
            return "T"

    # ML o Spread: por defecto asume equipo2 (home) salvo que coincida equipo1 (away)
    puntos_mi_equipo, puntos_rival = sc2, sc1
    palabras_jugada = [p for p in re.split(r'[\s_]+', jugada_upper) if len(p) > 2]

    if eq1 and any(p in eq1 for p in palabras_jugada):
        puntos_mi_equipo, puntos_rival = sc1, sc2
    elif eq2 and any(p in eq2 for p in palabras_jugada):
        puntos_mi_equipo, puntos_rival = sc2, sc1

    marcador_ajustado = puntos_mi_equipo + val_linea

    if marcador_ajustado > puntos_rival:
        return "G"
    elif marcador_ajustado < puntos_rival:
        return "P"
    else:
        return "T"


def _buscar_datos_partido(equipo_limpio, mapa_resultados):
    if not equipo_limpio or not mapa_resultados:
        return None

    if equipo_limpio in mapa_resultados:
        return mapa_resultados[equipo_limpio]

    # Coincidencia exacta por subcadena ignorando espacios dobles
    eq_norm = re.sub(r'\s+', ' ', equipo_limpio).strip()
    for eq_key, datos in mapa_resultados.items():
        key_norm = re.sub(r'\s+', ' ', str(eq_key)).strip().upper()
        if key_norm and (key_norm == eq_norm or (len(key_norm) >= 4 and key_norm in eq_norm) or (len(eq_norm) >= 4 and eq_norm in key_norm)):
            return datos

    # Respaldo opcional con thefuzz si está disponible en el proyecto
    try:
        from thefuzz import fuzz
        mejor_score = 0
        mejor_datos = None
        for eq_key, datos in mapa_resultados.items():
            key_norm = re.sub(r'\s+', ' ', str(eq_key)).strip().upper()
            score = fuzz.token_set_ratio(eq_norm, key_norm)
            if score > mejor_score:
                mejor_score = score
                mejor_datos = datos
        if mejor_score >= 85:
            return mejor_datos
    except Exception:
        pass

    return None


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

            # Soporte para estructura cruda de BallDontLie {"data": [...]} si se lee su caché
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
                        eq1 = normalizar_linea_apuesta(visitor) if "normalizar_linea_apuesta" in globals() else visitor.strip().upper()
                        eq2 = normalizar_linea_apuesta(home) if "normalizar_linea_apuesta" in globals() else home.strip().upper()
                    except Exception:
                        eq1 = visitor.strip().upper()
                        eq2 = home.strip().upper()

                    sc1 = str(0 if g.get("visitor_team_score") is None else g.get("visitor_team_score"))
                    sc2 = str(0 if g.get("home_team_score") is None else g.get("home_team_score"))
                    obj = {
                        "juego": f"{eq1} {sc1} - {sc2} {eq2} ({status})",
                        "estado": status,
                        "equipo1": eq1,
                        "marcador_equipo1": sc1,
                        "equipo2": eq2,
                        "marcador_equipo2": sc2,
                    }
                    mapa_combinado.setdefault(eq1, {"jugada": eq1, **obj})
                    mapa_combinado.setdefault(eq2, {"jugada": eq2, **obj})
                archivos_cargados += 1
            else:
                # marcadores_guardados.json: si se lee primero, tiene prioridad sobre respaldos
                for k, v in contenido.items():
                    if isinstance(v, dict):
                        clave = str(k).strip().upper()
                        if clave not in mapa_combinado:
                            mapa_combinado[clave] = v
                archivos_cargados += 1

        if archivos_cargados == 0 or not mapa_combinado:
            return jsonify({
                "success": False,
                "mensaje": "No se encontró 'marcadores_guardados.json'. Primero presiona 'Consultar API'."
            }), 400

        etiquetas_ignorar = {"", "PARLEY", "MLB", "NBA", "FUTBOL", "FÚTBOL", "BÉISBOL", "BEISBOL"}

        for fila in filas:
            if not isinstance(fila, dict) or fila.get('es_encabezado'):
                continue

            jugada_raw = str(fila.get('jugada', '')).strip().upper()
            linea_raw = str(fila.get('linea', '0.0')).strip()

            if jugada_raw in etiquetas_ignorar:
                fila['resultado'] = "-"
                continue

            equipo_limpio = re.sub(
                r'(_|\s+)(MLB|NBA|FUTBOL|FÚTBOL|BÉISBOL|ALTA|BAJA|OVER|UNDER|ML|RL|SPREAD|A|B)$',
                '',
                jugada_raw,
                flags=re.IGNORECASE
            ).strip()

            datos_partido = _buscar_datos_partido(equipo_limpio, mapa_combinado)

            if datos_partido:
                fila['resultado'] = evaluar_resultado_jugada(jugada_raw, linea_raw, datos_partido)
            else:
                fila['resultado'] = "Sin juego"

        return jsonify({"success": True, "filas": filas})

    except Exception as e:
        print(f"❌ Error al evaluar resultados: {e}")
        return jsonify({"success": False, "mensaje": str(e)}), 500

CARPETA_FUTBOL = 'pikes_futbol'

@app.route('/obtener_pikes_futbol', methods=['GET'])
def obtener_pikes_futbol():
    try:
        todos_los_pikes = []

        if not os.path.exists(CARPETA_FUTBOL):
            return jsonify({"success": True, "pikes": []})

        for archivo in os.listdir(CARPETA_FUTBOL):
            if archivo.endswith('.json'):
                ruta_completa = os.path.join(CARPETA_FUTBOL, archivo)
                try:
                    with open(ruta_completa, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                        
                        if isinstance(data, list):
                            todos_los_pikes.extend(data)
                        elif isinstance(data, dict):
                            pikes = data.get('pikes') or data.get('jugadas') or []
                            todos_los_pikes.extend(pikes)
                except Exception as e:
                    print(f"Error leyendo archivo de fútbol {archivo}: {e}")

        return jsonify({"success": True, "pikes": todos_los_pikes})

    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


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