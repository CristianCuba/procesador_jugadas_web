import os
import json
import urllib.request
import urllib.parse
from datetime import datetime, timedelta

API_KEY = os.environ.get("BALLDONTLIE_API_KEY", "ba916b68-7350-4df9-a6b6-08a0a35bfefc")
URL_BASE = "https://api.balldontlie.io/v1/games"
RUTA_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache_balldontlie_nba.json")

# Consulta ayer por defecto (partidos ya finalizados)
FECHA_CONSULTA = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

# Pon True SOLO cuando quieras hacer una petición real a la API
FORZAR_PETICION_API = True


def obtener_juegos_balldontlie(fecha_str, forzar_api=False):
    if not forzar_api and os.path.exists(RUTA_CACHE):
        print(f"📂 Leyendo caché local desde '{RUTA_CACHE}' (0 peticiones gastadas)...")
        with open(RUTA_CACHE, "r", encoding="utf-8") as f:
            return json.load(f)

    if not API_KEY or API_KEY == "TU_API_KEY_AQUI":
        raise ValueError("Pon tu API key de BallDontLie en API_KEY antes de ejecutar.")

    params = urllib.parse.urlencode({
        "dates[]": fecha_str,
        "per_page": 100
    })
    url = f"{URL_BASE}?{params}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": API_KEY,
            "Accept": "application/json"
        }
    )

    print(f"🌐 Consultando BallDontLie para fecha={fecha_str}...")
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    with open(RUTA_CACHE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    print(f"💾 Respuesta guardada en '{RUTA_CACHE}'.")
    return data


def resumir_juegos(data):
    juegos = data.get("data", [])
    print(f"🏀 Total de juegos devueltos: {len(juegos)}\n")

    for g in juegos:
        status = g.get("status", "?")
        visitor = (g.get("visitor_team") or {}).get("full_name") or (g.get("visitor_team") or {}).get("name", "?")
        home = (g.get("home_team") or {}).get("full_name") or (g.get("home_team") or {}).get("name", "?")
        pts_visitor = g.get("visitor_team_score")
        pts_home = g.get("home_team_score")

        print(f"- [{status}] {visitor} ({pts_visitor}) @ {home} ({pts_home})")


if __name__ == "__main__":
    payload = obtener_juegos_balldontlie(FECHA_CONSULTA, forzar_api=FORZAR_PETICION_API)
    resumir_juegos(payload)