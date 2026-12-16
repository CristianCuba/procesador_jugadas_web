import os
import re
import json
import base64
import ssl
from datetime import datetime
from flask import Blueprint, render_template, request, jsonify

import easyocr
from diccionario_ocr import cargar_diccionario, aplicar_correcciones_diccionario

ocr_lidom_bp = Blueprint('ocr_lidom_bp', __name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CARPETA_LIDOM: str = os.path.join(BASE_DIR, 'pikes_lidom')
os.makedirs(CARPETA_LIDOM, exist_ok=True)
ssl._create_default_https_context = ssl._create_unverified_context

# Reutiliza el mismo reader configurado de forma local/CPU en el proyecto
reader_ocr_lidom = easyocr.Reader(['es', 'en'], gpu=False)


def procesar_y_alinear_ocr_lidom(image_bytes):
    resultados = reader_ocr_lidom.readtext(image_bytes, detail=1)
    if not resultados:
        return ""

    elementos = []
    for box, texto_raw, prob in resultados:
        txt = texto_raw.strip()
        if re.search(r'\d{1,2}[\.:]\d{2}\s*(AM|PM)?', txt, re.IGNORECASE):
            continue
        if txt:
            txt = re.sub(r'~', '-', txt)
            y_centro = (box[0][1] + box[2][1]) / 2.0
            x_centro = (box[0][0] + box[1][0]) / 2.0
            elementos.append({'texto': txt, 'x': x_centro, 'y': y_centro})

    equipos = [el for el in elementos if re.match(r'^\d{4,5}\b', el['texto'])]
    equipos.sort(key=lambda item: item['y'])

    if not equipos or len(equipos) % 2 != 0:
        return "\n".join([el['texto'] for el in elementos])

    cuotas_y_numeros = [el for el in elementos if not re.match(r'^\d{4,5}\b', el['texto'])]
    cuotas_y_numeros.sort(key=lambda item: item['x'])

    columnas = []
    UMBRAL_X = 40.0

    for num in cuotas_y_numeros:
        agrupado = False
        for col in columnas:
            x_promedio = sum(e['x'] for e in col) / len(col)
            if abs(num['x'] - x_promedio) <= UMBRAL_X:
                col.append(num)
                agrupado = True
                break
        if not agrupado:
            columnas.append([num])

    matriz_cuotas = {i: [] for i in range(len(equipos))}

    for col in columnas:
        col_ordenada_y = sorted(col, key=lambda item: item['y'])
        for idx, item in enumerate(col_ordenada_y):
            if idx < len(equipos):
                matriz_cuotas[idx].append(item)

    lineas_resultado = []
    for index, eq in enumerate(equipos):
        cuotas_eq = matriz_cuotas[index]
        cuotas_eq.sort(key=lambda item: item['x'])

        texto_cuotas = " ".join([c['texto'] for c in cuotas_eq])
        linea_final = f"{eq['texto']} {texto_cuotas}".strip()
        lineas_resultado.append(linea_final)

        if (index + 1) % 2 == 0 and (index + 1) < len(equipos):
            lineas_resultado.append("")

    return "\n".join(lineas_resultado)


@ocr_lidom_bp.route('/ocr_lidom', methods=['GET', 'POST'])
def vista_ocr_lidom():
    texto_resultado = ""
    imagen_base64 = ""

    if request.method == 'POST' and 'imagen' in request.files:
        file = request.files['imagen']
        if file and file.filename != '':
            image_bytes = file.read()
            texto_alineado = procesar_y_alinear_ocr_lidom(image_bytes)
            texto_resultado = aplicar_correcciones_diccionario(texto_alineado)
            imagen_base64 = base64.b64encode(image_bytes).decode('utf-8')

    reglas = cargar_diccionario()
    return render_template(
    'ocr_lidom.html',
    texto_resultado=texto_resultado,
    imagen_base64=imagen_base64,
    reglas=reglas,
    deporte_activo='lidom'
)


@ocr_lidom_bp.route('/guardar_pikes_lidom', methods=['POST'])
def guardar_pikes_lidom():
    try:
        data = request.json or {}
        pikes_recibidos = data.get('pikes', [])
        texto_editado = str(data.get('texto', '') or '').strip()
        pikes_estructurados = []

        if pikes_recibidos:
            for item in pikes_recibidos:
                pikes_estructurados.append({
                    "id": str(item.get('id', '')).strip(),
                    "nombre": str(item.get('equipo', '') or item.get('nombre', '')).strip(),
                    "pike1": str(item.get('pike1', '')).strip(),
                    "pike2": str(item.get('pike2', '')).strip(),
                    "pike3": str(item.get('pike3', '')).strip()
                })
        elif texto_editado:
            lineas = [linea.strip() for linea in texto_editado.splitlines() if linea.strip()]
            for linea in lineas:
                partes = linea.split()
                if len(partes) >= 2 and partes[0].isdigit():
                    id_equipo = partes[0]
                    idx_cuota = 1
                    for i in range(1, len(partes)):
                        if re.match(r'^[\+\-]?\d', partes[i]):
                            idx_cuota = i
                            break
                    pikes_estructurados.append({
                        "id": id_equipo,
                        "nombre": " ".join(partes[1:idx_cuota]),
                        "pike1": partes[idx_cuota] if len(partes) > idx_cuota else "",
                        "pike2": partes[idx_cuota + 1] if len(partes) > idx_cuota + 1 else "",
                        "pike3": partes[idx_cuota + 2] if len(partes) > idx_cuota + 2 else ""
                    })

        if not pikes_estructurados:
            return jsonify({"success": False, "mensaje": "No hay pikes válidos de LIDOM para guardar."}), 400

        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        nombre_archivo = f"pikes_lidom_{timestamp}.json"
        ruta_destino = os.path.join(CARPETA_LIDOM, nombre_archivo)

        datos_guardar = {
            "deporte": "LIDOM",
            "fecha_actualizacion": datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            "total_lineas": len(pikes_estructurados),
            "pikes": pikes_estructurados
        }

        with open(ruta_destino, 'w', encoding='utf-8') as f:
            json.dump(datos_guardar, f, ensure_ascii=False, indent=4)

        return jsonify({
            "success": True,
            "mensaje": f"¡Se guardaron {len(pikes_estructurados)} pikes en pikes_lidom/{nombre_archivo}!"
        })

    except Exception as e:
        return jsonify({"success": False, "mensaje": str(e)}), 500

@ocr_lidom_bp.route('/reiniciar_dia_lidom', methods=['POST'])
def reiniciar_dia_lidom():
    try:
        borrados = 0
        if os.path.exists(CARPETA_LIDOM):
            for nombre in os.listdir(CARPETA_LIDOM):
                ruta_item = os.path.join(CARPETA_LIDOM, nombre)
                if os.path.isfile(ruta_item):
                    os.remove(ruta_item)
                    borrados += 1

        return jsonify({
            "success": True,
            "mensaje": f"Día de LIDOM reiniciado. Se eliminaron {borrados} archivo(s) de pikes_lidom."
        })
    except Exception as e:
        return jsonify({"success": False, "mensaje": str(e)}), 500
    
@ocr_lidom_bp.route('/api/procesar-ocr-lidom', methods=['POST'])
def procesar_ocr_lidom_endpoint():
    file = request.files.get('file') or request.files.get('imagen')
    if not file:
        return jsonify({'success': False, 'mensaje': 'No se envió ninguna imagen.'}), 400

    reglas_json = request.form.get('reglas', '{}')
    try:
        reglas = json.loads(reglas_json)
    except Exception:
        reglas = {}

    image_bytes = file.read()
    texto_raw = procesar_y_alinear_ocr_lidom(image_bytes)

    texto_final = texto_raw
    for err, corr in reglas.items():
        if err:
            texto_final = re.sub(r'\b' + re.escape(err) + r'\b', corr, texto_final)

    return jsonify({
        'success': True,
        'texto': texto_final
    })