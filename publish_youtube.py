"""Publica en YouTube (Pasta Clara) los Shorts de calendario.json.
Lo ejecuta GitHub Actions: en cada push que cambia calendario.json (rama pasta-clara-media)
y, como red de seguridad, con el cron de la rama main. Necesita YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN.

Regla (13-dic-2026): cada entrada se sube EN CUANTO aparece en el calendario.
- Si su fecha+hora aún no ha llegado: se sube privada y programada (publishAt) para esa hora exacta,
  así YouTube la publica puntual aunque GitHub retrase la Action.
- Si su hora ya pasó hace menos de 48 h: se publica ya.
- Más de 48 h tarde: no se publica, para no resucitar vídeos caducados.
Nunca repite un título que ya esté en el canal (publicado o programado)."""
import json, os, sys, datetime, zoneinfo
import requests

RAW = "https://raw.githubusercontent.com/Fernando-Fuentes-Jimenez/MetaMusic/pasta-clara-media/"
API = "https://www.googleapis.com/youtube/v3"
TARDE_MAX = datetime.timedelta(hours=48)
ADELANTO_MAX = datetime.timedelta(days=14)

def token():
    r = requests.post("https://oauth2.googleapis.com/token", data={
        "client_id": os.environ["YT_CLIENT_ID"], "client_secret": os.environ["YT_CLIENT_SECRET"],
        "refresh_token": os.environ["YT_REFRESH_TOKEN"], "grant_type": "refresh_token"}, timeout=30)
    r.raise_for_status()
    return r.json()["access_token"]

def ya_subidos(h):
    """Títulos de todo lo subido al canal, incluidos privados y programados."""
    ch = requests.get(f"{API}/channels", params={"part": "snippet,contentDetails", "mine": "true"}, headers=h, timeout=30)
    ch.raise_for_status()
    item = ch.json()["items"][0]
    print("Canal:", item["snippet"]["title"])
    up = item["contentDetails"]["relatedPlaylists"]["uploads"]
    titulos, page = set(), None
    for _ in range(6):  # hasta 300 vídeos
        params = {"part": "snippet", "playlistId": up, "maxResults": 50}
        if page:
            params["pageToken"] = page
        r = requests.get(f"{API}/playlistItems", params=params, headers=h, timeout=30)
        r.raise_for_status()
        j = r.json()
        titulos |= {i["snippet"]["title"] for i in j.get("items", [])}
        page = j.get("nextPageToken")
        if not page:
            break
    return titulos

def cuando(v, tz):
    """Momento de publicación de una entrada: fecha + hora (HH:MM, Madrid). Sin hora → 19:00."""
    h, m = (v.get("hora") or "19:00").split(":")
    return datetime.datetime.combine(datetime.date.fromisoformat(v["fecha"]), datetime.time(int(h), int(m)), tz)

def calendario():
    if os.path.exists("calendario.json"):  # checkout del commit que lanzó la Action (sin caché de raw)
        with open("calendario.json", encoding="utf-8") as f:
            return json.load(f)
    return requests.get(RAW + "calendario.json", timeout=30).json()

def subir(h, v, publish_at=None):
    mp4 = requests.get(v["url"], timeout=300); mp4.raise_for_status()
    status = {"selfDeclaredMadeForKids": False}
    if publish_at:
        status.update(privacyStatus="private",
                      publishAt=publish_at.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    else:
        status["privacyStatus"] = "public"
    meta = {"snippet": {"title": v["title"], "description": v["description"],
                        "tags": [t.strip() for t in v["tags"].split(",") if t.strip()],
                        "categoryId": v.get("categoryId", "27"), "defaultLanguage": "es", "defaultAudioLanguage": "es"},
            "status": status}
    init = requests.post("https://www.googleapis.com/upload/youtube/v3/videos",
                         params={"uploadType": "resumable", "part": "snippet,status"},
                         headers={**h, "Content-Type": "application/json; charset=UTF-8",
                                  "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(mp4.content))},
                         data=json.dumps(meta), timeout=60)
    init.raise_for_status()
    r = requests.put(init.headers["Location"], headers={"Content-Type": "video/mp4"}, data=mp4.content, timeout=600)
    r.raise_for_status()
    cuando_txt = f"programado para {publish_at:%d-%m %H:%M} Madrid" if publish_at else "publicado ya"
    print(f"Subido ({cuando_txt}):", v["title"], "→ https://youtu.be/" + r.json()["id"])

def main():
    tz = zoneinfo.ZoneInfo("Europe/Madrid")
    ahora = datetime.datetime.now(tz)
    fecha = os.environ.get("FECHA")
    vids = [v for v in calendario()["videos"] if v.get("n8n", True) is not False]
    tareas = []  # (entrada, publish_at o None = público ya)
    if fecha:  # lanzamiento manual: todo lo de esa fecha, ya
        tareas = [(v, None) for v in vids if v["fecha"] == fecha]
    else:
        for v in vids:
            t = cuando(v, tz)
            if ahora < t <= ahora + ADELANTO_MAX:
                # YouTube pide que publishAt esté en el futuro: si faltan menos de 20 min, se publica ya.
                tareas.append((v, t if t - ahora > datetime.timedelta(minutes=20) else None))
            elif ahora - TARDE_MAX <= t <= ahora:
                tareas.append((v, None))
    print("Hora Madrid:", ahora.strftime("%Y-%m-%d %H:%M"), "→ candidatos:", len(tareas))
    if not tareas:
        print("Nada que publicar"); return
    h = {"Authorization": f"Bearer {token()}"}
    subidos = ya_subidos(h)
    for v, publish_at in tareas:
        if v["title"] in subidos:
            print("Ya estaba en el canal:", v["title"]); continue
        subir(h, v, publish_at)
        subidos.add(v["title"])

if __name__ == "__main__":
    try:
        main()
    except requests.HTTPError as e:
        print("Error:", e.response.status_code, e.response.text[:800]); sys.exit(1)
