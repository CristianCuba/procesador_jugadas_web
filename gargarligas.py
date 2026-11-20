import json
import requests

# Configuración de la API
API_KEY = "d9eb8586e665d04f6dd5338bedcad974"
URL = "https://v3.football.api-sports.io/leagues"

headers = {"x-apisports-key": API_KEY}


def filtrar_y_guardar_ligas():
  try:
    print("Obteniendo ligas desde la API...")
    response = requests.get(URL, headers=headers)

    if response.status_code == 200:
      data = response.json()
      leagues = data.get("response", [])

      ligas_filtradas = []

      # Palabras clave para excluir categorías no deseadas (en minúsculas)
      excluir_femenino = ["women", "femenina", "femenino", "wps"]
      excluir_u = [
          "u19",
          "u20",
          "u21",
          "u23",
          "sub-19",
          "sub-20",
          "sub-21",
          "sub-23",
      ]
      excluir_divisiones = [
          "3rd",
          "fourth",
          "3.",
          "4.",
          "division 3",
          "division 4",
          "tercera",
          "segunda b",
          "grupo b",
      ]

      for item in leagues:
        league_name = item["league"]["name"].lower()
        country = item["country"]["name"]
        league_id = item["league"]["id"]
        league_type = item["league"]["type"]

        # Verificar si cumple con alguna condición de exclusión
        es_femenino = any(p in league_name for p in excluir_femenino)
        es_u = any(p in league_name for p in excluir_u)
        es_baja_division = any(p in league_name for p in excluir_divisiones)

        # Si pertenece a alguna de estas categorías, la obviamos
        if es_femenino or es_u or es_baja_division:
          continue

        # Estructura limpia para guardar en el JSON
        ligas_filtradas.append({
            "id": league_id,
            "name": item["league"]["name"],
            "country": country,
            "type": league_type,
            "logo": item["league"]["logo"],
        })

      # Guardar el resultado en el archivo JSON del proyecto
      nombre_archivo = "ligas_futbol_api.json"
      with open(nombre_archivo, "w", encoding="utf-8") as f:
        json.dump(ligas_filtradas, f, ensure_ascii=False, indent=4)

      print(
          f"¡Éxito! Se filtraron y guardaron {len(ligas_filtradas)} ligas en"
          f" '{nombre_archivo}'."
      )

    else:
      print(f"Error en la petición: {response.status_code}")
      print(response.text)

  except Exception as e:
    print(f"Ocurrió un error inesperado: {e}")


if __name__ == "__main__":
  filtrar_y_guardar_ligas()