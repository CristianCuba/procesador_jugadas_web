import os
import json
import re
from datetime import datetime
from flask import Blueprint, request, jsonify

# 1. Definir el Blueprint
pikes_bp = Blueprint('pikes_bp', __name__)

# 2. Configurar la carpeta donde se guardará un JSON por cada foto
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CARPETA_PIKES = os.path.join(BASE_DIR, 'pikes_guardados')

# Aseguramos que la carpeta exista desde el inicio
os.makedirs(CARPETA_PIKES, exist_ok=True)


def limpiar_nombre_equipo(texto):
    """
    Limpia sufijos de ligas, mercados y espacios para facilitar la coincidencia.
    """
    if not texto:
        return ""
    texto = str(texto).upper().strip()
    sufijos = ["_RL", "_MLB", "_ML", "_ALTA", "_BAJA", "_OVER", "_UNDER", " RL", " MLB"]
    for sufijo in sufijos:
        texto = texto.replace(sufijo, "")
    return texto.strip()


def guardar_pikes_foto(nuevos_pikes):
    if not nuevos_pikes:
        return 0

    os.makedirs(CARPETA_PIKES, exist_ok=True)

    if isinstance(nuevos_pikes, dict):
        nuevos_pikes = [nuevos_pikes]

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    nombre_archivo = f"pikes_{timestamp}.json"
    ruta_archivo = os.path.join(CARPETA_PIKES, nombre_archivo)

    try:
        with open(ruta_archivo, 'w', encoding='utf-8') as f:
            json.dump({"pikes": nuevos_pikes}, f, ensure_ascii=False, indent=4)
        print(f"✅ Se guardó el lote en: {nombre_archivo}")
        return len(nuevos_pikes)
    except Exception as e:
        print(f"❌ Error al guardar {nombre_archivo}: {e}")
        return 0


def cargar_todos_los_pikes():
    """
    LEE TODOS LOS JSON DENTRO DE /pikes_guardados/ Y LOS UNIFICA EN MEMORIA.
    """
    mapa_id = {}
    mapa_nombre = {}

    if not os.path.exists(CARPETA_PIKES):
        return mapa_id, mapa_nombre

    archivos = [f for f in os.listdir(CARPETA_PIKES) if f.endswith('.json')]

    for archivo in archivos:
        ruta_completa = os.path.join(CARPETA_PIKES, archivo)
        try:
            with open(ruta_completa, 'r', encoding='utf-8') as f:
                datos = json.load(f)
                lista_pikes = datos.get("pikes", [])

                for item in lista_pikes:
                    id_p = str(item.get("id", "")).strip()
                    nombre_p = str(item.get("nombre", "") or item.get("equipo", "")).upper().strip()

                    datos_equipo = {
                        "pike1": str(item.get("pike1", "")).strip(), # Cuota ML
                        "pike2": str(item.get("pike2", "")).strip(), # Cuota RL
                        "pike3": str(item.get("pike3", "")).strip()  # Hándicap RL / Línea A/B
                    }

                    if id_p:
                        mapa_id[id_p] = datos_equipo
                    if nombre_p:
                        mapa_nombre[nombre_p] = datos_equipo
        except Exception as e:
            print(f"⚠️ Error leyendo {archivo}: {e}")

    return mapa_id, mapa_nombre


# ==========================================
# 1. ENDPOINT PARA GUARDAR DESDE CÁMARA / GEMINI
# ==========================================
@pikes_bp.route('/guardar_pikes', methods=['POST'])
def guardar_pikes():
    try:
        data = request.json or {}
        pikes = data.get('pikes', []) or data.get('filas', [])

        if not pikes:
            return jsonify({"success": False, "mensaje": "No se recibieron pikes."}), 400

        guardados = guardar_pikes_foto(pikes)

        return jsonify({
            "success": True,
            "mensaje": f"Se guardó el lote con {guardados} pikes correctamente."
        })
    except Exception as e:
        return jsonify({"success": False, "mensaje": f"Error guardando pikes: {str(e)}"}), 500


# ==========================================
# 2. ENDPOINT PARA PIKES MONEYLINE (ML)
# ==========================================
@pikes_bp.route('/procesar_pikes_ml', methods=['POST'])
def procesar_pikes_ml():
    try:
        data = request.json or {}
        filas = data.get('filas', [])

        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        mapa_id, mapa_nombre = cargar_todos_los_pikes()

        coincidencias_aplicadas = 0

        for fila in filas:
            jugada_raw = str(fila.get("jugada", "")).upper().strip()
            jugada_limpia = limpiar_nombre_equipo(jugada_raw)
            id_equipo = str(fila.get("id", "")).strip()

            datos_eq = None

            if id_equipo in mapa_id:
                datos_eq = mapa_id[id_equipo]
            else:
                for nombre_eq, info in mapa_nombre.items():
                    nombre_limpio = limpiar_nombre_equipo(nombre_eq)
                    if nombre_limpio and (nombre_limpio in jugada_limpia or jugada_limpia in nombre_limpio):
                        datos_eq = info
                        break

            if datos_eq and datos_eq.get("pike1"):
                fila["pike1"] = datos_eq["pike1"]
                coincidencias_aplicadas += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias_aplicadas} pikes ML.",
            "filas": filas
        })

    except Exception as e:
        return jsonify({"success": False, "mensaje": f"Error interno: {str(e)}"}), 500


# ==========================================
# 3. ENDPOINT PARA PIKES RUNLINE (RL)
# ==========================================
@pikes_bp.route('/procesar_pikes_rl', methods=['POST'])
def procesar_pikes_rl():
    try:
        data = request.json or {}
        filas = data.get('filas', [])

        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        mapa_id, mapa_nombre = cargar_todos_los_pikes()

        coincidencias_aplicadas = 0

        for fila in filas:
            jugada_raw = str(fila.get("jugada", "")).upper().strip()
            jugada_limpia = limpiar_nombre_equipo(jugada_raw)
            id_equipo = str(fila.get("id", "")).strip()
            linea_actual = str(fila.get("linea_actual", "")).upper().strip()

            if "ML" in linea_actual:
                continue

            datos_eq = None

            if id_equipo in mapa_id:
                datos_eq = mapa_id[id_equipo]
            else:
                for nombre_eq, info in mapa_nombre.items():
                    nombre_limpio = limpiar_nombre_equipo(nombre_eq)
                    if nombre_limpio and (nombre_limpio in jugada_limpia or jugada_limpia in nombre_limpio):
                        datos_eq = info
                        break

            if datos_eq:
                raw_pike3 = datos_eq.get("pike3", "").strip()
                cuota_rl = datos_eq.get("pike2", "").strip()

                if raw_pike3.startswith("-") or raw_pike3.startswith("+"):
                    linea_final = raw_pike3
                else:
                    linea_final = "+1.5"

                fila["linea_rl"] = linea_final
                fila["cuota_rl"] = cuota_rl
                coincidencias_aplicadas += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias_aplicadas} pikes RL.",
            "filas": filas
        })

    except Exception as e:
        return jsonify({"success": False, "mensaje": f"Error interno: {str(e)}"}), 500



# ==========================================
# 4. ENDPOINT PARA ALTAS Y BAJAS (OVER / UNDER)
# ==========================================
@pikes_bp.route('/procesar_pikes_altas_bajas', methods=['POST'])
def procesar_pikes_altas_bajas():
    try:
        data = request.json or {}
        filas = data.get('filas', [])

        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        mapa_id, mapa_nombre = cargar_todos_los_pikes()

        # Buscar el archivo marcadores_guardados.json tanto en BASE_DIR como en su carpeta padre
        ruta_1 = os.path.join(BASE_DIR, 'marcadores_guardados.json')
        ruta_2 = os.path.join(os.path.dirname(BASE_DIR), 'marcadores_guardados.json')
        ruta_json_marcadores = ruta_1 if os.path.exists(ruta_1) else ruta_2

        resultados_mlb = {}
        if os.path.exists(ruta_json_marcadores):
            try:
                with open(ruta_json_marcadores, 'r', encoding='utf-8') as f:
                    resultados_mlb = json.load(f)
                print(f"✅ Marcadores cargados correctamente ({len(resultados_mlb)} equipos encontrados).")
            except Exception as e:
                print(f"⚠️ Error cargando marcadores_guardados.json: {e}")
        else:
            print(f"❌ ERROR: No se encontró 'marcadores_guardados.json' en '{ruta_1}' ni en '{ruta_2}'")

        coincidencias = 0

        # Normalización estricta
        def normalizar_nombre(texto):
            if not texto:
                return ""
            texto = str(texto).upper().strip()
            texto = texto.replace("_", " ")
            basura = ["MLB", "ALTA", "BAJA", "OVER", "UNDER", "RL", "ML", "FUTBOL", "BEISBOL"]
            palabras = texto.split()
            palabras_limpias = [p for p in palabras if p not in basura]
            return " ".join(palabras_limpias).strip()

        # Helper para obtener pikes
        def obtener_datos_pikes(id_eq, nombre_eq):
            if id_eq and id_eq in mapa_id:
                return mapa_id[id_eq]
            
            nombre_norm = normalizar_nombre(nombre_eq)
            if not nombre_norm:
                return None

            for k_nombre, info in mapa_nombre.items():
                k_norm = normalizar_nombre(k_nombre)
                if k_norm and (k_norm in nombre_norm or nombre_norm in k_norm):
                    return info
            return None

        for fila in filas:
            jugada_raw = str(fila.get("jugada", "")).upper().strip()

            # Normalizar la jugada
            equipo_puro = normalizar_nombre(jugada_raw)
            id_equipo = str(fila.get("id", "")).strip()

            print(f"\n[INICIO] Jugada raw: '{jugada_raw}' -> Equipo normalizado: '{equipo_puro}'")

            # Buscar si el propio equipo tiene el pike3
            datos_eq = obtener_datos_pikes(id_equipo, equipo_puro)
            raw_pike3 = datos_eq.get("pike3", "").strip() if datos_eq else ""

            linea_encontrada = None

            # CASO A: El equipo tiene la línea directa (ej: "8.5")
            if raw_pike3 and not raw_pike3.startswith("-") and not raw_pike3.startswith("+"):
                linea_encontrada = raw_pike3
                print(f" 🟢 Encontrado pike3 directo: '{linea_encontrada}'")

            # CASO B: No la tiene -> Buscar al rival en marcadores_guardados.json
            else:
                print(f" 🟡 El equipo no tiene pike3 directo (Valor: '{raw_pike3}'). Buscando rival en marcadores_guardados.json...")
                datos_partido = None
                
                # Búsqueda por coincidencia de nombre normalizado
                for eq_key, info_partido in resultados_mlb.items():
                    eq_key_norm = normalizar_nombre(eq_key)
                    if eq_key_norm and (eq_key_norm == equipo_puro or eq_key_norm in equipo_puro or equipo_puro in eq_key_norm):
                        datos_partido = info_partido
                        break

                if datos_partido:
                    eq1 = datos_partido.get("equipo1", "").strip()
                    eq2 = datos_partido.get("equipo2", "").strip()

                    eq1_norm = normalizar_nombre(eq1)
                    
                    if eq1_norm and (eq1_norm in equipo_puro or equipo_puro in eq1_norm):
                        nombre_rival = eq2
                    else:
                        nombre_rival = eq1

                    print(f" ✅ Partido hallado en JSON. Rival identificado: '{nombre_rival}'")

                    # Buscamos el pike3 del rival
                    datos_rival = obtener_datos_pikes(None, nombre_rival)

                    if datos_rival:
                        pike3_rival = datos_rival.get("pike3", "").strip()
                        print(f" 🔍 Pike3 del rival '{nombre_rival}': '{pike3_rival}'")
                        if pike3_rival and not pike3_rival.startswith("-") and not pike3_rival.startswith("+"):
                            linea_encontrada = pike3_rival
                            print(f" 🟢 Línea asignada desde el rival: '{linea_encontrada}'")
                        else:
                            print(f" ❌ El rival '{nombre_rival}' tampoco tiene una línea válida de Altas/Bajas.")
                    else:
                        print(f" ❌ No se encontraron pikes guardados para el rival '{nombre_rival}'.")
                else:
                    print(f" ❌ NO se encontró el partido de '{equipo_puro}' en marcadores_guardados.json.")

            # Asignar a la fila
            if linea_encontrada:
                fila["linea_ab"] = linea_encontrada
                fila["cuota_ab"] = "-120"
                coincidencias += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias} pikes de Altas/Bajas.",
            "filas": filas
        })

    except Exception as e:
        print(f"💥 Error en procesar_pikes_altas_bajas: {str(e)}")
        return jsonify({"success": False, "mensaje": f"Error interno: {str(e)}"}), 500


#PROCESA LOS PIKES DE FUTBOL RL 

import os
import json
import traceback
from flask import Blueprint, request, jsonify

# pikes_bp = Blueprint('pikes_bp', __name__)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

import traceback

RUTA_REPORTE_PIKES = 'reporte_pikes_futbol.json'

@pikes_bp.route('/procesar_pikes_rl_futbol', methods=['POST'])
def procesar_pikes_rl_futbol():
    try:
        data = request.json or {}
        filas = data.get('filas', [])
        reporte_pikes = []

        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        # 1. CARGAR EL ARCHIVO DE PARTIDOS DE FÚTBOL MÁS RECIENTE
        carp_pikes_futbol = os.path.join(BASE_DIR, 'pikes_futbol')
        partidos_cargados = []
        archivo_cargado_nombre = "Ninguno"

        if os.path.exists(carp_pikes_futbol):
            archivos_json = [
                os.path.join(carp_pikes_futbol, f) 
                for f in os.listdir(carp_pikes_futbol) if f.endswith('.json')
            ]
            if archivos_json:
                archivo_mas_reciente = max(archivos_json, key=os.path.getmtime)
                archivo_cargado_nombre = os.path.basename(archivo_mas_reciente)

                with open(archivo_mas_reciente, 'r', encoding='utf-8') as f:
                    datos_pikes = json.load(f)
                    if "partidos" in datos_pikes:
                        partidos_cargados = datos_pikes.get("partidos", [])
                    elif "pikes" in datos_pikes:
                        # Compatibilidad por si hay archivos planos viejos
                        lista_plana = datos_pikes.get("pikes", [])
                        for i in range(0, len(lista_plana)-1, 2):
                            partidos_cargados.append({"local": lista_plana[i], "visitante": lista_plana[i+1]})

        coincidencias = 0

        def normalizar_nombre(texto):
            if not texto: return ""
            texto = str(texto).upper().strip().replace("_", " ")
            basura = ["MLB", "ALTA", "BAJA", "OVER", "UNDER", "RL", "ML", "FUTBOL", "BEISBOL", "FK", "FC", "CF", "CD"]
            palabras = texto.split()
            palabras_limpias = [p for p in palabras if p not in basura]
            return " ".join(palabras_limpias).strip()

        def invertir_signo(linea):
            linea = str(linea).strip()
            if linea.startswith("-"): return "+" + linea[1:]
            elif linea.startswith("+"): return "-" + linea[1:]
            return None

        # 2. PROCESAMIENTO DE LAS FILAS DE LA TABLA
        for idx, fila in enumerate(filas):
            logs_fila = []
            jugada_raw = str(fila.get("jugada", "")).upper().strip()
            id_equipo = str(fila.get("id", "")).strip()
            equipo_puro = normalizar_nombre(jugada_raw)

            logs_fila.append(f"🔍 Raw: '{jugada_raw}' | Normalizado: '{equipo_puro}' | ID: {id_equipo or 'Sin ID'}")

            # Filtrar si es jugada de Alta/Baja
            if any(palabra in jugada_raw for palabra in ["ALTA", "BAJA", "OVER", "UNDER"]):
                logs_fila.append("⏭️ OMITIDA: Es una jugada de Alta/Baja.")
                reporte_pikes.append({
                    "index": fila.get("index", idx + 1),
                    "jugada": jugada_raw,
                    "estado": "OMITIDO",
                    "linea_asignada": None,
                    "logs": logs_fila
                })
                continue

            linea_encontrada = None
            logro_encontrado = None

            # Buscar dentro de los partidos estructurados (Local vs Visitante)
            for partido in partidos_cargados:
                local = partido.get("local", {})
                visitante = partido.get("visitante", {})

                match_local = (id_equipo and id_equipo == str(local.get("id", ""))) or \
                              (equipo_puro and normalizar_nombre(local.get("equipo", "")) in equipo_puro)
                
                match_visitante = (id_equipo and id_equipo == str(visitante.get("id", ""))) or \
                                  (equipo_puro and normalizar_nombre(visitante.get("equipo", "")) in equipo_puro)

                if match_local:
                    propio_pike1 = local.get("pike1", "").strip()
                    rival_pike1 = visitante.get("pike1", "").strip()
                    logro_encontrado = local.get("pike2", "").strip()

                    if propio_pike1.upper() == "V2": propio_pike1 = "-0.5"

                    # REGLA: Si el equipo tiene hándicap directo con signo, úsalo. Si no, invierte el del rival.
                    if propio_pike1.startswith("-") or propio_pike1.startswith("+"):
                        linea_encontrada = propio_pike1
                        logs_fila.append(f"🟢 Hándicap directo local encontrado: '{linea_encontrada}'")
                    elif rival_pike1.startswith("-") or rival_pike1.startswith("+"):
                        linea_encontrada = invertir_signo(rival_pike1)
                        logs_fila.append(f"🟢 Hándicap deducido del rival ({rival_pike1}) invertido: '{linea_encontrada}'")
                    break

                elif match_visitante:
                    propio_pike1 = visitante.get("pike1", "").strip()
                    rival_pike1 = local.get("pike1", "").strip()
                    logro_encontrado = visitante.get("pike2", "").strip()

                    if propio_pike1.upper() == "V2": propio_pike1 = "-0.5"

                    if propio_pike1.startswith("-") or propio_pike1.startswith("+"):
                        linea_encontrada = propio_pike1
                        logs_fila.append(f"🟢 Hándicap directo visitante encontrado: '{linea_encontrada}'")
                    elif rival_pike1.startswith("-") or rival_pike1.startswith("+"):
                        linea_encontrada = invertir_signo(rival_pike1)
                        logs_fila.append(f"🟢 Hándicap deducido del rival ({rival_pike1}) invertido: '{linea_encontrada}'")
                    break

            estado_final = "ASIGNADO" if (linea_encontrada or logro_encontrado) else "FALLIDO"

            if linea_encontrada or logro_encontrado:
                fila["linea_rl"] = linea_encontrada
                fila["cuota_rl"] = logro_encontrado
                coincidencias += 1
                logs_fila.append(f"✅ Asignado con éxito -> Línea: {linea_encontrada} | Cuota: {logro_encontrado}")
            else:
                logs_fila.append("❌ No se encontró coincidencia ni hándicap válido en el partido.")

            reporte_pikes.append({
                "index": fila.get("index", idx + 1),
                "jugada": jugada_raw,
                "estado": estado_final,
                "linea_asignada": linea_encontrada,
                "cuota_asignada": logro_encontrado,
                "logs": logs_fila
            })

        # Guardar reporte de auditoría
        with open(os.path.join(BASE_DIR, RUTA_REPORTE_PIKES), 'w', encoding='utf-8') as f:
            json.dump({
                "archivo_pikes_usado": archivo_cargado_nombre,
                "total_partidos_cargados": len(partidos_cargados),
                "coincidencias": coincidencias,
                "reporte": reporte_pikes
            }, f, ensure_ascii=False, indent=2)

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias} pikes de fútbol correctamente.",
            "filas": filas
        })

    except Exception as e:
        error_detallado = traceback.format_exc()
        return jsonify({"success": False, "mensaje": f"Error: {str(e)}", "trace": error_detallado}), 500

# ALTAS Y BAJAS FUTBOL

@pikes_bp.route('/procesar_pikes_ou_futbol', methods=['POST'])
def procesar_pikes_ou_futbol():
    try:
        data = request.json or {}
        filas = data.get('filas', [])

        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        # 1. Cargar el archivo de partidos estructurados más reciente
        carp_pikes_futbol = os.path.join(BASE_DIR, 'pikes_futbol')
        partidos_cargados = []

        if os.path.exists(carp_pikes_futbol):
            archivos_json = [
                os.path.join(carp_pikes_futbol, f) 
                for f in os.listdir(carp_pikes_futbol) if f.endswith('.json')
            ]
            if archivos_json:
                archivo_mas_reciente = max(archivos_json, key=os.path.getmtime)
                with open(archivo_mas_reciente, 'r', encoding='utf-8') as f:
                    datos_pikes = json.load(f)
                    if "partidos" in datos_pikes:
                        partidos_cargados = datos_pikes.get("partidos", [])
                    elif "pikes" in datos_pikes:
                        # Compatibilidad por si hay listas planas viejas
                        lista_plana = datos_pikes.get("pikes", [])
                        for i in range(0, len(lista_plana)-1, 2):
                            partidos_cargados.append({"local": lista_plana[i], "visitante": lista_plana[i+1]})

        coincidencias = 0

        def normalizar_nombre(texto):
            if not texto: return ""
            texto = str(texto).upper().strip().replace("_", " ")
            basura = ["MLB", "ALTA", "BAJA", "OVER", "UNDER", "RL", "ML", "FUTBOL", "BEISBOL", "FK", "FC", "CF", "CD"]
            palabras = texto.split()
            palabras_limpias = [p for p in palabras if p not in basura]
            return " ".join(palabras_limpias).strip()

        def extraer_info_jugada(texto):
            if not texto: return "", None
            texto_upper = str(texto).upper().strip()
            tipo = "ALTA" if any(w in texto_upper for w in ["ALTA", "OVER"]) else "BAJA" if any(w in texto_upper for w in ["BAJA", "UNDER"]) else None
            return normalizar_nombre(texto_upper), tipo

        # 2. Procesar filas de la tabla
        for fila in filas:
            jugada_raw = str(fila.get("jugada", "")).upper().strip()

            # Filtrar: únicamente jugadas de ALTA/BAJA
            if not any(palabra in jugada_raw for palabra in ["ALTA", "BAJA", "OVER", "UNDER"]):
                continue

            equipo_puro, tipo_jugada = extraer_info_jugada(jugada_raw)
            id_equipo = str(fila.get("id", "")).strip()

            linea_encontrada = None
            logro_encontrado = None

            # Buscar en los bloques de partidos estructurados
            for partido in partidos_cargados:
                local = partido.get("local", {})
                visitante = partido.get("visitante", {})

                match_local = (id_equipo and id_equipo == str(local.get("id", ""))) or \
                              (equipo_puro and normalizar_nombre(local.get("equipo", "")) in equipo_puro)
                
                match_visitante = (id_equipo and id_equipo == str(visitante.get("id", ""))) or \
                                  (equipo_puro and normalizar_nombre(visitante.get("equipo", "")) in equipo_puro)

                if match_local or match_visitante:
                    pike1_local = local.get("pike1", "").strip()
                    pike1_visitante = visitante.get("pike1", "").strip()

                    # La línea O/U es el valor numérico sin signos (+ o -)
                    if pike1_local and not (pike1_local.startswith("-") or pike1_local.startswith("+")):
                        linea_encontrada = pike1_local
                    elif pike1_visitante and not (pike1_visitante.startswith("-") or pike1_visitante.startswith("+")):
                        linea_encontrada = pike1_visitante

                    # Asignar cuota según sea ALTA (pike3 del local) o BAJA (pike3 del visitante)
                    if tipo_jugada == "ALTA":
                        logro_encontrado = local.get("pike3", "").strip()
                    elif tipo_jugada == "BAJA":
                        logro_encontrado = visitante.get("pike3", "").strip()
                    break

            if linea_encontrada or logro_encontrado:
                fila["linea_ou"] = linea_encontrada
                fila["cuota_ou"] = logro_encontrado
                coincidencias += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias} pikes de Altas/Bajas.",
            "filas": filas
        })

    except Exception as e:
        error_detallado = traceback.format_exc()
        return jsonify({"success": False, "mensaje": f"Error: {str(e)}", "trace": error_detallado}), 500
# ==========================================
# 5. ENDPOINT PARA REINICIAR DÍA
# ==========================================
CARPETA_PIKES_MLB = os.path.join(BASE_DIR, 'pikes_guardados')
CARPETA_PIKES_FUTBOL = os.path.join(BASE_DIR, 'pikes_futbol')
CARPETA_PIKES_NBA = os.path.join(BASE_DIR, 'pikes_nba')

os.makedirs(CARPETA_PIKES_MLB, exist_ok=True)
os.makedirs(CARPETA_PIKES_FUTBOL, exist_ok=True)
os.makedirs(CARPETA_PIKES_NBA, exist_ok=True)


@pikes_bp.route('/reiniciar_dia', methods=['POST'])
def reiniciar_dia():
    try:
        data = request.get_json(silent=True) or {}
        deporte = str(data.get('deporte', 'mlb')).lower()

        if deporte == 'futbol':
            carpeta_destino = CARPETA_PIKES_FUTBOL
            nombre_deporte = "Fútbol"
        elif deporte == 'nba':
            carpeta_destino = CARPETA_PIKES_NBA
            nombre_deporte = "Baloncesto (NBA)"
        else:
            carpeta_destino = CARPETA_PIKES_MLB
            nombre_deporte = "Béisbol (MLB)"

        archivos_borrados = 0
        if os.path.exists(carpeta_destino):
            for archivo in os.listdir(carpeta_destino):
                ruta_archivo = os.path.join(carpeta_destino, archivo)
                if os.path.isfile(ruta_archivo):
                    os.remove(ruta_archivo)
                    archivos_borrados += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se han borrado los pikes de {nombre_deporte} ({archivos_borrados} archivos eliminados)."
        })
    except Exception as e:
        return jsonify({"success": False, "mensaje": f"Error al reiniciar el día: {str(e)}"}), 500



# ==========================================
# 6. CARGA Y PROCESAMIENTO DE PIKES NBA
# ==========================================

def _normalizar_bloque_nba(eq: dict) -> dict:
    """
    Devuelve una estructura uniforme separando full_game, h1 y q1.
    Mantiene retrocompatibilidad si el JSON antiguo guardaba campos planos.
    """
    fg = eq.get("full_game") if isinstance(eq.get("full_game"), dict) else {}
    h1 = eq.get("h1") if isinstance(eq.get("h1"), dict) else {}
    q1 = eq.get("q1") if isinstance(eq.get("q1"), dict) else {}

    def _limpio(val, default=""):
        if val is None:
            return default
        s = str(val).strip()
        return "" if s.lower() == "none" else s

    return {
        "full_game": {
            "rl_linea": _limpio(fg.get("rl_linea") or fg.get("spread"), _limpio(eq.get("rl_linea"))),
            "rl_cuota": _limpio(fg.get("rl_cuota") or fg.get("spread_cuota"), _limpio(eq.get("rl_cuota"), "-110")),
            "ml": _limpio(fg.get("ml"), _limpio(eq.get("ml"))),
            "over_under": _limpio(fg.get("over_under") or fg.get("total"), _limpio(eq.get("total"))),
            "over_under_cuota": _limpio(fg.get("over_under_cuota") or fg.get("total_cuota"), _limpio(eq.get("total_cuota"), "-110")),
            "solo": _limpio(fg.get("solo") or fg.get("team_total")),
            "solo_cuota": _limpio(fg.get("solo_cuota") or fg.get("team_total_cuota"), "-110"),
        },
        "h1": {
            "spread": _limpio(h1.get("spread") or h1.get("rl_linea")),
            "spread_cuota": _limpio(h1.get("spread_cuota") or h1.get("rl_cuota"), "-110"),
            "over_under": _limpio(h1.get("over_under") or h1.get("total")),
            "over_under_cuota": _limpio(h1.get("over_under_cuota") or h1.get("total_cuota"), "-110"),
            "solo": _limpio(h1.get("solo") or h1.get("team_total")),
            "solo_cuota": _limpio(h1.get("solo_cuota") or h1.get("team_total_cuota"), "-110"),
        },
        "q1": {
            "spread": _limpio(q1.get("spread") or q1.get("rl_linea")),
            "spread_cuota": _limpio(q1.get("spread_cuota") or q1.get("rl_cuota"), "-110"),
            "over_under": _limpio(q1.get("over_under") or q1.get("total")),
            "over_under_cuota": _limpio(q1.get("over_under_cuota") or q1.get("total_cuota"), "-110"),
            "solo": _limpio(q1.get("solo") or q1.get("team_total")),
            "solo_cuota": _limpio(q1.get("solo_cuota") or q1.get("team_total_cuota"), "-110"),
        },
    }

def cargar_pikes_nba():
    """
    Lee todos los JSON dentro de /pikes_nba/ y unifica cada equipo con su
    estructura separada por periodo: full_game, h1 y q1.
    """
    mapa_id = {}
    mapa_nombre = {}

    if not os.path.exists(CARPETA_PIKES_NBA):
        return mapa_id, mapa_nombre

    for archivo in sorted(os.listdir(CARPETA_PIKES_NBA)):
        if not archivo.endswith('.json'):
            continue
        ruta_completa = os.path.join(CARPETA_PIKES_NBA, archivo)
        try:
            with open(ruta_completa, 'r', encoding='utf-8') as f:
                datos = json.load(f)

            for partido in datos.get("partidos", []):
                for clave_eq in ("equipo1", "equipo2", "local", "visitante"):
                    eq = partido.get(clave_eq)
                    if not isinstance(eq, dict):
                        continue

                    id_p = str(eq.get("id", "")).strip()
                    nombre_of = str(eq.get("nombre", "") or eq.get("equipo", "")).upper().strip()
                    nombre_ocr = str(eq.get("nombre_ocr", "")).upper().strip()

                    info = _normalizar_bloque_nba(eq)

                    if id_p:
                        mapa_id[id_p] = info
                    if nombre_of:
                        mapa_nombre[nombre_of] = info
                    if nombre_ocr:
                        mapa_nombre[nombre_ocr] = info
        except Exception as e:
            print(f"⚠️ Error leyendo {archivo} en pikes_nba: {e}")

    return mapa_id, mapa_nombre


def _limpiar_nombre_nba(texto):
    if not texto:
        return ""
    texto = str(texto).upper().strip().replace("_", " ")
    basura = [
        "NBA", "BASKET", "BASKETBALL", "ALTA", "BAJA",
        "OVER", "UNDER", "SPREAD", "HANDICAP", "ML", "RL",
        "Q1", "H1", "SOLO"
    ]
    palabras = [p for p in texto.split() if p not in basura]
    return " ".join(palabras).strip()


def _extraer_contexto_jugada_nba(jugada_raw: str):
    """
    Interpreta una jugada NBA ya normalizada, por ejemplo:
    - 'SAN ANTONIO SPURS_Q1_BAJA' -> periodo='q1', es_solo=False, tipo_ab='BAJA'
    - 'CLEVELAND CAVALIERS_H1_SOLO_BAJA' -> periodo='h1', es_solo=True, tipo_ab='BAJA'
    - 'DENVER_SOLO_BAJA' -> periodo='full_game', es_solo=True, tipo_ab='BAJA'
    - 'SAN ANTONIO SPURS_H1' -> periodo='h1', es_solo=False, tipo_ab=None
    """
    t = str(jugada_raw or "").upper().strip()
    tokens = [tok for tok in re.split(r'[\s_]+', t) if tok]

    periodo = "full_game"
    if "Q1" in tokens:
        periodo = "q1"
    elif "H1" in tokens:
        periodo = "h1"

    es_solo = "SOLO" in tokens

    tipo_ab = None
    if "ALTA" in tokens or "OVER" in tokens:
        tipo_ab = "ALTA"
    elif "BAJA" in tokens or "UNDER" in tokens:
        tipo_ab = "BAJA"

    return periodo, es_solo, tipo_ab


def _buscar_datos_nba(id_eq, nombre_eq, mapa_id, mapa_nombre):
    if id_eq and id_eq in mapa_id:
        return mapa_id[id_eq]

    nombre_limpio = _limpiar_nombre_nba(nombre_eq)
    if not nombre_limpio:
        return None

    if nombre_limpio in mapa_nombre:
        return mapa_nombre[nombre_limpio]

    for nombre_k, info in mapa_nombre.items():
        k_limpio = _limpiar_nombre_nba(nombre_k)
        if k_limpio and (k_limpio == nombre_limpio or k_limpio in nombre_limpio or nombre_limpio in k_limpio):
            return info

    return None


@pikes_bp.route('/procesar_pikes_ml_nba', methods=['POST'])
def procesar_pikes_ml_nba():
    try:
        data = request.json or {}
        filas = data.get('filas', [])
        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        mapa_id, mapa_nombre = cargar_pikes_nba()
        coincidencias = 0

        for fila in filas:
            if not isinstance(fila, dict):
                continue
            jugada_raw = str(fila.get("jugada", "")).strip()
            id_equipo = str(fila.get("id", "")).strip()
            datos_eq = _buscar_datos_nba(id_equipo, jugada_raw, mapa_id, mapa_nombre)

            cuota_ml = (datos_eq.get("full_game") or {}).get("ml", "") if datos_eq else ""
            if cuota_ml:
                fila["pike1"] = cuota_ml
                coincidencias += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias} pikes ML de NBA.",
            "filas": filas
        })
    except Exception as e:
        return jsonify({"success": False, "mensaje": f"Error interno NBA ML: {str(e)}"}), 500


@pikes_bp.route('/procesar_pikes_spread_nba', methods=['POST'])
def procesar_pikes_spread_nba():
    try:
        data = request.json or {}
        filas = data.get('filas', [])
        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        mapa_id, mapa_nombre = cargar_pikes_nba()
        coincidencias = 0

        for fila in filas:
            if not isinstance(fila, dict):
                continue

            jugada_raw = str(fila.get("jugada", "")).upper().strip()
            if any(k in jugada_raw for k in ["ALTA", "BAJA", "OVER", "UNDER"]):
                continue

            linea_actual = str(fila.get("linea_actual", "")).upper().strip()
            if "ML" in linea_actual:
                continue

            periodo, _, _ = _extraer_contexto_jugada_nba(jugada_raw)
            id_equipo = str(fila.get("id", "")).strip()
            datos_eq = _buscar_datos_nba(id_equipo, jugada_raw, mapa_id, mapa_nombre)

            if not datos_eq:
                continue

            if periodo == "q1":
                bloque = datos_eq.get("q1") or {}
                linea_val = bloque.get("spread", "")
                cuota_val = bloque.get("spread_cuota", "-110")
            elif periodo == "h1":
                bloque = datos_eq.get("h1") or {}
                linea_val = bloque.get("spread", "")
                cuota_val = bloque.get("spread_cuota", "-110")
            else:
                bloque = datos_eq.get("full_game") or {}
                linea_val = bloque.get("rl_linea", "")
                cuota_val = bloque.get("rl_cuota", "-110")

            if linea_val:
                fila["linea_rl"] = linea_val
                fila["cuota_rl"] = cuota_val or "-110"
                coincidencias += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias} pikes de Spread NBA.",
            "filas": filas
        })
    except Exception as e:
        return jsonify({"success": False, "mensaje": f"Error interno NBA Spread: {str(e)}"}), 500


@pikes_bp.route('/procesar_pikes_altas_bajas_nba', methods=['POST'])
def procesar_pikes_altas_bajas_nba():
    try:
        data = request.json or {}
        filas = data.get('filas', [])
        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        mapa_id, mapa_nombre = cargar_pikes_nba()
        coincidencias = 0

        for fila in filas:
            if not isinstance(fila, dict):
                continue

            jugada_raw = str(fila.get("jugada", "")).upper().strip()
            if not any(k in jugada_raw for k in ["ALTA", "BAJA", "OVER", "UNDER"]):
                continue

            periodo, es_solo, _ = _extraer_contexto_jugada_nba(jugada_raw)
            id_equipo = str(fila.get("id", "")).strip()
            datos_eq = _buscar_datos_nba(id_equipo, jugada_raw, mapa_id, mapa_nombre)

            if not datos_eq:
                continue

            bloque = datos_eq.get(periodo) or {}
            if es_solo:
                linea_val = bloque.get("solo", "")
                cuota_val = bloque.get("solo_cuota", "-110")
            else:
                linea_val = bloque.get("over_under", "")
                cuota_val = bloque.get("over_under_cuota", "-110")

            if linea_val:
                fila["linea_ab"] = linea_val
                fila["cuota_ab"] = cuota_val or "-110"
                coincidencias += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias} pikes de Altas/Bajas NBA.",
            "filas": filas
        })
    except Exception as e:
        return jsonify({"success": False, "mensaje": f"Error interno NBA O/U: {str(e)}"}), 500
    # ==========================================
# CARGA Y PROCESAMIENTO DE PIKES LIDOM
# ==========================================
CARPETA_PIKES_LIDOM = os.path.join(BASE_DIR, 'pikes_lidom')
os.makedirs(CARPETA_PIKES_LIDOM, exist_ok=True)


def cargar_pikes_lidom():
    """
    Lee todos los JSON dentro de /pikes_lidom/ y los unifica en memoria.
    Soporta formatos con clave 'pikes' (lista de dicts), lista raíz o 'partidos'.
    """
    mapa_id = {}
    mapa_nombre = {}

    if not os.path.exists(CARPETA_PIKES_LIDOM):
        return mapa_id, mapa_nombre

    def _registrar_item(item):
        if not isinstance(item, dict):
            return
        id_p = str(item.get("id", "")).strip()
        nombre_p = str(
            item.get("nombre") or item.get("equipo") or item.get("nombre_ocr") or ""
        ).upper().strip()

        datos_equipo = {
            "pike1": str(item.get("pike1") or item.get("ml") or "").strip(),
            "pike2": str(item.get("pike2") or item.get("rl_cuota") or "").strip(),
            "pike3": str(item.get("pike3") or item.get("rl_linea") or item.get("total") or "").strip(),
        }

        if id_p:
            mapa_id[id_p] = datos_equipo
        if nombre_p:
            mapa_nombre[nombre_p] = datos_equipo

    for archivo in sorted(os.listdir(CARPETA_PIKES_LIDOM)):
        if not archivo.endswith('.json'):
            continue
        ruta_completa = os.path.join(CARPETA_PIKES_LIDOM, archivo)
        try:
            with open(ruta_completa, 'r', encoding='utf-8') as f:
                datos = json.load(f)

            if isinstance(datos, list):
                for item in datos:
                    _registrar_item(item)
            elif isinstance(datos, dict):
                for item in datos.get("pikes", []) or []:
                    _registrar_item(item)
                for partido in datos.get("partidos", []) or []:
                    if isinstance(partido, dict):
                        for clave in ("equipo1", "equipo2", "local", "visitante"):
                            _registrar_item(partido.get(clave))
        except Exception as e:
            print(f"⚠️ Error leyendo {archivo} en pikes_lidom: {e}")

    return mapa_id, mapa_nombre


def _limpiar_nombre_lidom(texto):
    if not texto:
        return ""
    texto = str(texto).upper().strip().replace("_", " ")
    basura = ["LIDOM", "INVERNAL", "MLB", "ALTA", "BAJA", "OVER", "UNDER", "RL", "ML", "BEISBOL", "BÉISBOL"]
    palabras = [p for p in texto.split() if p not in basura]
    return " ".join(palabras).strip()


def _buscar_datos_lidom(id_eq, nombre_eq, mapa_id, mapa_nombre):
    if id_eq and id_eq in mapa_id:
        return mapa_id[id_eq]

    nombre_limpio = _limpiar_nombre_lidom(nombre_eq)
    if not nombre_limpio:
        return None

    if nombre_limpio in mapa_nombre:
        return mapa_nombre[nombre_limpio]

    for nombre_k, info in mapa_nombre.items():
        k_limpio = _limpiar_nombre_lidom(nombre_k)
        if k_limpio and (k_limpio == nombre_limpio or k_limpio in nombre_limpio or nombre_limpio in k_limpio):
            return info

    return None


@pikes_bp.route('/procesar_pikes_ml_lidom', methods=['POST'])
def procesar_pikes_ml_lidom():
    try:
        data = request.json or {}
        filas = data.get('filas', [])
        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        mapa_id, mapa_nombre = cargar_pikes_lidom()
        coincidencias = 0

        for fila in filas:
            if not isinstance(fila, dict):
                continue
            jugada_raw = str(fila.get("jugada", "")).strip()
            id_equipo = str(fila.get("id", "")).strip()
            datos_eq = _buscar_datos_lidom(id_equipo, jugada_raw, mapa_id, mapa_nombre)

            if datos_eq and datos_eq.get("pike1"):
                fila["pike1"] = datos_eq["pike1"]
                coincidencias += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias} pikes ML de LIDOM.",
            "filas": filas
        })
    except Exception as e:
        return jsonify({"success": False, "mensaje": f"Error interno LIDOM ML: {str(e)}"}), 500


@pikes_bp.route('/procesar_pikes_rl_lidom', methods=['POST'])
def procesar_pikes_rl_lidom():
    try:
        data = request.json or {}
        filas = data.get('filas', [])
        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        mapa_id, mapa_nombre = cargar_pikes_lidom()
        coincidencias = 0

        for fila in filas:
            if not isinstance(fila, dict):
                continue
            jugada_raw = str(fila.get("jugada", "")).upper().strip()
            if any(k in jugada_raw for k in ["ALTA", "BAJA", "OVER", "UNDER"]):
                continue

            linea_actual = str(fila.get("linea_actual", "")).upper().strip()
            if "ML" in linea_actual:
                continue

            id_equipo = str(fila.get("id", "")).strip()
            datos_eq = _buscar_datos_lidom(id_equipo, jugada_raw, mapa_id, mapa_nombre)

            if datos_eq:
                raw_pike3 = datos_eq.get("pike3", "").strip()
                cuota_rl = datos_eq.get("pike2", "").strip()

                if raw_pike3.startswith("-") or raw_pike3.startswith("+"):
                    linea_final = raw_pike3
                else:
                    linea_final = "+1.5"

                if cuota_rl or linea_final:
                    fila["linea_rl"] = linea_final
                    fila["cuota_rl"] = cuota_rl
                    coincidencias += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias} pikes RL de LIDOM.",
            "filas": filas
        })
    except Exception as e:
        return jsonify({"success": False, "mensaje": f"Error interno LIDOM RL: {str(e)}"}), 500


@pikes_bp.route('/procesar_pikes_altas_bajas_lidom', methods=['POST'])
def procesar_pikes_altas_bajas_lidom():
    try:
        data = request.json or {}
        filas = data.get('filas', [])
        if not filas:
            return jsonify({"success": False, "mensaje": "No se recibieron filas."}), 400

        mapa_id, mapa_nombre = cargar_pikes_lidom()

        ruta_1 = os.path.join(BASE_DIR, 'marcadores_guardados.json')
        ruta_2 = os.path.join(os.path.dirname(BASE_DIR), 'marcadores_guardados.json')
        ruta_json_marcadores = ruta_1 if os.path.exists(ruta_1) else ruta_2

        marcadores_guardados = {}
        if os.path.exists(ruta_json_marcadores):
            try:
                with open(ruta_json_marcadores, 'r', encoding='utf-8') as f:
                    marcadores_guardados = json.load(f)
            except Exception as e:
                print(f"⚠️ Error cargando marcadores_guardados.json: {e}")

        coincidencias = 0

        for fila in filas:
            if not isinstance(fila, dict):
                continue
            jugada_raw = str(fila.get("jugada", "")).upper().strip()
            if not any(k in jugada_raw for k in ["ALTA", "BAJA", "OVER", "UNDER"]):
                continue

            equipo_puro = _limpiar_nombre_lidom(jugada_raw)
            id_equipo = str(fila.get("id", "")).strip()

            datos_eq = _buscar_datos_lidom(id_equipo, equipo_puro, mapa_id, mapa_nombre)
            raw_pike3 = datos_eq.get("pike3", "").strip() if datos_eq else ""

            linea_encontrada = None

            if raw_pike3 and not raw_pike3.startswith("-") and not raw_pike3.startswith("+"):
                linea_encontrada = raw_pike3
            else:
                datos_partido = None
                for eq_key, info_partido in marcadores_guardados.items():
                    if not isinstance(info_partido, dict):
                        continue
                    if str(info_partido.get("deporte", "")).upper() != "LIDOM":
                        continue
                    eq_key_norm = _limpiar_nombre_lidom(eq_key)
                    if eq_key_norm and (eq_key_norm == equipo_puro or eq_key_norm in equipo_puro or equipo_puro in eq_key_norm):
                        datos_partido = info_partido
                        break

                if datos_partido:
                    eq1 = str(datos_partido.get("equipo1", "")).strip()
                    eq2 = str(datos_partido.get("equipo2", "")).strip()
                    eq1_norm = _limpiar_nombre_lidom(eq1)

                    nombre_rival = eq2 if (eq1_norm and (eq1_norm in equipo_puro or equipo_puro in eq1_norm)) else eq1
                    datos_rival = _buscar_datos_lidom(None, nombre_rival, mapa_id, mapa_nombre)
                    if datos_rival:
                        pike3_rival = datos_rival.get("pike3", "").strip()
                        if pike3_rival and not pike3_rival.startswith("-") and not pike3_rival.startswith("+"):
                            linea_encontrada = pike3_rival

            if linea_encontrada:
                fila["linea_ab"] = linea_encontrada
                fila["cuota_ab"] = "-120"
                coincidencias += 1

        return jsonify({
            "success": True,
            "mensaje": f"Se asignaron {coincidencias} pikes de Altas/Bajas LIDOM.",
            "filas": filas
        })
    except Exception as e:
        return jsonify({"success": False, "mensaje": f"Error interno LIDOM O/U: {str(e)}"}), 500
    
    