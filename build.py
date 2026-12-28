import json
import shutil
import urllib.request
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from jinja2 import Environment, FileSystemLoader

BASE_URL = "https://luz.utilhoy.com.es"
TZ_MADRID = ZoneInfo("Europe/Madrid")

ROOT_DIR = Path(__file__).parent
DATA_DIR = ROOT_DIR / "datos"
APPLIANCES_FILE = DATA_DIR / "electrodomesticos.json"
TEMPLATES_DIR = ROOT_DIR / "plantillas"
STATIC_DIR = ROOT_DIR / "static"
DIST_DIR = ROOT_DIR / "dist"


def fetch_pvpc_ree(target_date: date) -> list[dict] | None:
    """Consulta la API pública de Red Eléctrica (PVPC 2.0TD) y devuelve 24 horas en €/kWh."""
    fecha_str = target_date.isoformat()
    url = (
        "https://apidatos.ree.es/es/datos/mercados/precios-mercados-tiempo-real"
        f"?start_date={fecha_str}T00:00&end_date={fecha_str}T23:59&time_trunc=hour"
    )
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (compatible; PortalLuzBot/1.0; +https://luz.luiscalzadilla.com)",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        print(f"[AVISO] No se pudo consultar la API de REE para {fecha_str}: {exc}")
        return None

    pvpc_values = None
    for item in payload.get("included", []):
        title = str(item.get("attributes", {}).get("title", "")).upper()
        if str(item.get("id")) == "1001" or "PVPC" in title:
            pvpc_values = item.get("attributes", {}).get("values", [])
            break

    if not pvpc_values:
        print(f"[AVISO] Respuesta de REE sin serie PVPC para {fecha_str}")
        return None

    horas = []
    for entry in pvpc_values:
        dt = datetime.fromisoformat(entry["datetime"])
        precio_kwh = round(float(entry["value"]) / 1000.0, 4)
        horas.append({
            "hora": dt.hour,
            "tramo": f"{dt.hour:02d}:00 - {(dt.hour + 1) % 24:02d}:00",
            "etiqueta": f"{dt.hour:02d}h",
            "precio": precio_kwh,
        })

    horas.sort(key=lambda x: x["hora"])
    return horas if len(horas) >= 23 else None


def fallback_pvpc() -> list[dict]:
    """Curva PVPC orientativa de respaldo solo si REE no responde en el primer build."""
    precios = [
        0.108, 0.101, 0.096, 0.092, 0.091, 0.095,
        0.112, 0.138, 0.162, 0.145, 0.121, 0.104,
        0.094, 0.088, 0.085, 0.089, 0.098, 0.125,
        0.168, 0.195, 0.214, 0.189, 0.149, 0.122,
    ]
    return [
        {
            "hora": h,
            "tramo": f"{h:02d}:00 - {(h + 1) % 24:02d}:00",
            "etiqueta": f"{h:02d}h",
            "precio": p,
        }
        for h, p in enumerate(precios)
    ]


def enrich_pvpc(horas: list[dict], target_date: date, es_oficial: bool) -> dict:
    """Calcula estadísticas, porcentajes de altura de barra y semáforo por terciles."""
    precios_ordenados = sorted(h["precio"] for h in horas)
    n = len(precios_ordenados)
    umbral_bajo = precios_ordenados[n // 3 - 1]
    umbral_alto = precios_ordenados[(2 * n) // 3 - 1]

    min_item = min(horas, key=lambda x: x["precio"])
    max_item = max(horas, key=lambda x: x["precio"])
    media = round(sum(h["precio"] for h in horas) / n, 4)
    max_precio = max(max_item["precio"], 0.0001)

    for h in horas:
        if h["precio"] <= umbral_bajo:
            h["nivel"] = "barata"
            h["nivel_texto"] = "Barata"
        elif h["precio"] <= umbral_alto:
            h["nivel"] = "media"
            h["nivel_texto"] = "Media"
        else:
            h["nivel"] = "cara"
            h["nivel_texto"] = "Cara"
        h["pct"] = max(14, round((h["precio"] / max_precio) * 100))

    meses_es = [
        "", "enero", "febrero", "marzo", "abril", "mayo", "junio",
        "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
    ]
    fecha_bonita = f"{target_date.day} de {meses_es[target_date.month]} de {target_date.year}"

    return {
        "fecha_iso": target_date.isoformat(),
        "fecha_bonita": fecha_bonita,
        "actualizado": datetime.now(TZ_MADRID).strftime("%d/%m/%Y %H:%M"),
        "es_oficial": es_oficial,
        "media": media,
        "min": min_item,
        "max": max_item,
        "horas": horas,
    }


def build() -> None:
    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    DIST_DIR.mkdir(parents=True)
    shutil.copytree(STATIC_DIR, DIST_DIR / "static")

    hoy_madrid = datetime.now(TZ_MADRID).date()
    horas_ree = fetch_pvpc_ree(hoy_madrid)
    if horas_ree:
        pvpc = enrich_pvpc(horas_ree, hoy_madrid, es_oficial=True)
    else:
        pvpc = enrich_pvpc(fallback_pvpc(), hoy_madrid, es_oficial=False)

    # Guardar JSON ligero para que app.js detecte la hora actual en el navegador
    (DIST_DIR / "static" / "pvpc.json").write_text(
        json.dumps(pvpc, ensure_ascii=False), encoding="utf-8"
    )

    electrodomesticos = json.loads(APPLIANCES_FILE.read_text(encoding="utf-8"))

    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=True,
    )

    # 1. Portada principal (/index.html)
    html_index = env.get_template("index.html").render(
        base_url=BASE_URL,
        pvpc=pvpc,
        electrodomesticos=electrodomesticos,
        anio=hoy_madrid.year,
    )
    (DIST_DIR / "index.html").write_text(html_index, encoding="utf-8")

    # 2. Páginas de calculadoras de consumo (/slug/index.html)
    tpl_elec = env.get_template("electrodomestico.html")
    urls_sitemap = [f"{BASE_URL}/"]

    for idx, item in enumerate(electrodomesticos):
        out_dir = DIST_DIR / item["slug"]
        out_dir.mkdir(parents=True, exist_ok=True)
        otros = electrodomesticos[idx + 1:] + electrodomesticos[:idx]
        relacionados = otros[:4]
        html_page = tpl_elec.render(
            base_url=BASE_URL,
            item=item,
            pvpc=pvpc,
            electrodomesticos=electrodomesticos,
            relacionados=relacionados,
            anio=hoy_madrid.year,
        )
        (out_dir / "index.html").write_text(html_page, encoding="utf-8")
        urls_sitemap.append(f"{BASE_URL}/{item['slug']}/")


    # 3. robots.txt
    robots = f"User-agent: *\nAllow: /\n\nSitemap: {BASE_URL}/sitemap.xml\n"
    (DIST_DIR / "robots.txt").write_text(robots, encoding="utf-8")

    # 4. sitemap.xml
    hoy_iso = hoy_madrid.isoformat()
    url_blocks = "\n".join(
        f"  <url>\n"
        f"    <loc>{u}</loc>\n"
        f"    <lastmod>{hoy_iso}</lastmod>\n"
        f"    <changefreq>{'daily' if u == f'{BASE_URL}/' else 'weekly'}</changefreq>\n"
        f"    <priority>{'1.0' if u == f'{BASE_URL}/' else '0.85'}</priority>\n"
        f"  </url>"
        for u in urls_sitemap
    )
    sitemap = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{url_blocks}\n"
        "</urlset>\n"
    )
    (DIST_DIR / "sitemap.xml").write_text(sitemap, encoding="utf-8")

    fuente = "REE oficial" if pvpc["es_oficial"] else "Respaldo orientativo"
    print(f"Build completado ({fuente}): portada + {len(electrodomesticos)} calculadoras en {DIST_DIR}")


if __name__ == "__main__":
    build()
