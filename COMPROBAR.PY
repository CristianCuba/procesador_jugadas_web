import requests

url = "https://v1.baseball.api-sports.io/leagues"
headers = {
    "x-apisports-key": "d9eb8586e665d04f6dd5338bedcad974"
}

resp = requests.get(url, headers=headers, timeout=15)
print("Status:", resp.status_code)
data = resp.json()
print("Errores:", data.get("errors"))

for item in data.get("response", []):
    liga = item.get("league", {})
    pais = item.get("country", {})
    if "dominican" in str(pais.get("name", "")).lower() or "lidom" in str(liga.get("name", "")).lower():
        print(liga.get("id"), "|", liga.get("name"), "|", pais.get("name"))