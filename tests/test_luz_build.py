"""Suite de pruebas automatizadas para LuzHoy (datos, build, SEO HTML y JS)."""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "datos"
APPLIANCES_FILE = DATA_DIR / "electrodomesticos.json"
STATIC_DIR = ROOT_DIR / "static"
DIST_DIR = ROOT_DIR / "dist"
BASE_URL = "https://luz.utilhoy.com.es"
SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

REQUIRED_APPLIANCE_TEXT_FIELDS = (
    "slug",
    "nombre",
    "titulo_seo",
    "meta_desc",
    "h1",
    "subtitulo",
    "consejo",
)

POSITIVE_NUMERIC_KEYS = {
    "watts",
    "watts_defecto",
    "horas_defecto",
    "potencia",
    "consumo",
    "kwh",
}


def _resolve_build_python() -> str:
    """Devuelve el intérprete actual si tiene Jinja2 o el .venv local si existe."""
    try:
        import jinja2  # noqa: F401

        return sys.executable
    except ImportError:
        for candidate in (
            ROOT_DIR / ".venv" / "Scripts" / "python.exe",
            ROOT_DIR / ".venv" / "bin" / "python",
        ):
            if candidate.exists():
                return str(candidate)
        return sys.executable


BUILD_PYTHON = _resolve_build_python()


def _is_positive_number(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _parse_es_eur(text: str) -> float:
    """Convierte un importe formateado en es-ES ('1.234,56 €/mes') a float."""
    cleaned = (
        text.replace("/mes", "")
        .replace("€", "")
        .replace("\u00a0", "")
        .replace("\u202f", "")
        .replace("\u2212", "-")
        .replace(" ", "")
        .replace(".", "")
        .replace(",", ".")
    )
    return float(cleaned)


class _PageSEOParser(HTMLParser):
    """Extrae elementos SEO clave y bloques JSON-LD de un documento HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.h1_texts: list[str] = []
        self.title_texts: list[str] = []
        self.meta_descriptions: list[str] = []
        self.canonicals: list[str] = []
        self.jsonld_blocks: list[str] = []

        self._h1_depth = 0
        self._h1_buf: list[str] = []
        self._in_title = False
        self._title_buf: list[str] = []
        self._in_jsonld = False
        self._jsonld_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag_l == "h1":
            self._h1_depth += 1
            if self._h1_depth == 1:
                self._h1_buf = []
        elif tag_l == "title":
            self._in_title = True
            self._title_buf = []
        elif tag_l == "meta":
            if attr_map.get("name", "").strip().lower() == "description":
                self.meta_descriptions.append(attr_map.get("content", "").strip())
        elif tag_l == "link":
            rel_tokens = attr_map.get("rel", "").lower().split()
            if "canonical" in rel_tokens:
                self.canonicals.append(attr_map.get("href", "").strip())
        elif tag_l == "script":
            if attr_map.get("type", "").strip().lower() == "application/ld+json":
                self._in_jsonld = True
                self._jsonld_buf = []

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "h1" and self._h1_depth > 0:
            self._h1_depth -= 1
            if self._h1_depth == 0:
                self.h1_texts.append("".join(self._h1_buf).strip())
        elif tag_l == "title" and self._in_title:
            self._in_title = False
            self.title_texts.append("".join(self._title_buf).strip())
        elif tag_l == "script" and self._in_jsonld:
            self._in_jsonld = False
            self.jsonld_blocks.append("".join(self._jsonld_buf).strip())

    def handle_data(self, data: str) -> None:
        if self._h1_depth > 0:
            self._h1_buf.append(data)
        if self._in_title:
            self._title_buf.append(data)
        if self._in_jsonld:
            self._jsonld_buf.append(data)


@pytest.fixture(scope="module")
def appliances() -> list[dict]:
    return json.loads(APPLIANCES_FILE.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def built_dist() -> Path:
    """Ejecuta python build.py una vez por sesión y devuelve la ruta a dist/."""
    result = subprocess.run(
        [BUILD_PYTHON, str(ROOT_DIR / "build.py")],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, (
        f"build.py falló con código {result.returncode}\n"
        f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert DIST_DIR.is_dir(), "build.py no creó el directorio dist/"
    return DIST_DIR


# ---------------------------------------------------------------------------
# 1. Validación de JSON en datos/
# ---------------------------------------------------------------------------


def _assert_positive_numeric_fields_recursive(obj: object, context: str) -> None:
    """Valida recursivamente que campos de potencia/consumo sean numéricos positivos."""
    if isinstance(obj, dict):
        for key, value in obj.items():
            path = f"{context}.{key}"
            if key in POSITIVE_NUMERIC_KEYS:
                assert _is_positive_number(value), (
                    f"{path} debe ser un número finito positivo, recibido: {value!r}"
                )
            else:
                _assert_positive_numeric_fields_recursive(value, path)
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _assert_positive_numeric_fields_recursive(item, f"{context}[{idx}]")


def test_all_datos_json_files_are_valid_and_without_duplicate_slugs() -> None:
    json_files = sorted(DATA_DIR.glob("*.json"))
    assert json_files, "No se encontraron archivos JSON en datos/"
    assert APPLIANCES_FILE in json_files, "Falta datos/electrodomesticos.json"

    for json_file in json_files:
        raw = json_file.read_text(encoding="utf-8")
        data = json.loads(raw)
        assert data, f"{json_file.name} está vacío"

        _assert_positive_numeric_fields_recursive(data, json_file.name)

        if isinstance(data, list) and data and all(isinstance(x, dict) for x in data):
            slugs = [item["slug"] for item in data if "slug" in item]
            if slugs:
                assert len(slugs) == len(set(slugs)), (
                    f"Slugs duplicados en {json_file.name}: {slugs}"
                )
                for slug in slugs:
                    assert isinstance(slug, str) and SLUG_RE.match(slug), (
                        f"Slug inválido en {json_file.name}: {slug!r}"
                    )


def test_electrodomesticos_structure_power_and_unique_slugs(
    appliances: list[dict],
) -> None:
    assert isinstance(appliances, list)
    assert len(appliances) >= 12, (
        f"Se esperaban al menos 12 electrodomésticos, hay {len(appliances)}"
    )

    seen_slugs: set[str] = set()
    for idx, item in enumerate(appliances):
        assert isinstance(item, dict), f"Elemento #{idx} no es un objeto JSON"

        for field in REQUIRED_APPLIANCE_TEXT_FIELDS:
            val = item.get(field)
            assert isinstance(val, str) and val.strip(), (
                f"Campo obligatorio '{field}' ausente o vacío en elemento #{idx}"
            )

        slug = item["slug"]
        assert SLUG_RE.match(slug), f"Slug con formato inválido: {slug!r}"
        assert slug.startswith("cuanto-gasta-"), (
            f"El slug {slug!r} debe conservar el prefijo 'cuanto-gasta-'"
        )
        assert slug not in seen_slugs, f"Slug duplicado: {slug!r}"
        seen_slugs.add(slug)

        watts_def = item.get("watts_defecto")
        horas_def = item.get("horas_defecto")
        assert _is_positive_number(watts_def) and watts_def <= 50000, (
            f"watts_defecto fuera de rango en {slug}: {watts_def!r}"
        )
        assert _is_positive_number(horas_def) and horas_def <= 24, (
            f"horas_defecto fuera de rango en {slug}: {horas_def!r}"
        )

        modos = item.get("modos")
        assert isinstance(modos, list) and len(modos) >= 1, (
            f"'{slug}' debe definir al menos un modo de consumo"
        )
        modo_watts: list[float] = []
        for m_idx, modo in enumerate(modos):
            assert isinstance(modo, dict), f"Modo #{m_idx} inválido en {slug}"
            assert isinstance(modo.get("label"), str) and modo["label"].strip(), (
                f"Etiqueta de modo vacía en {slug}[{m_idx}]"
            )
            w = modo.get("watts")
            assert _is_positive_number(w) and w <= 50000, (
                f"Potencia inválida en {slug}.modos[{m_idx}]: {w!r}"
            )
            modo_watts.append(w)

        assert watts_def in modo_watts, (
            f"watts_defecto ({watts_def}) en {slug} no coincide con ninguno de sus modos {modo_watts}"
        )

        faqs = item.get("faqs")
        assert isinstance(faqs, list) and len(faqs) >= 1, (
            f"'{slug}' debe incluir al menos una FAQ"
        )
        for f_idx, faq in enumerate(faqs):
            assert isinstance(faq, dict), f"FAQ #{f_idx} inválida en {slug}"
            assert isinstance(faq.get("pregunta"), str) and faq["pregunta"].strip(), (
                f"Pregunta FAQ vacía en {slug}[{f_idx}]"
            )
            assert isinstance(faq.get("respuesta"), str) and faq["respuesta"].strip(), (
                f"Respuesta FAQ vacía en {slug}[{f_idx}]"
            )


# ---------------------------------------------------------------------------
# 2. Ejecución de build.py y comprobación de dist/
# ---------------------------------------------------------------------------


def test_build_generates_homepage_all_appliances_and_assets(
    built_dist: Path, appliances: list[dict]
) -> None:
    index_file = built_dist / "index.html"
    assert index_file.is_file() and index_file.stat().st_size > 0

    for item in appliances:
        page_file = built_dist / item["slug"] / "index.html"
        assert page_file.is_file() and page_file.stat().st_size > 0, (
            f"Falta página compilada para {item['slug']}: {page_file}"
        )

    assert (built_dist / "static" / "app.js").is_file()
    assert (built_dist / "static" / "styles.css").is_file()

    pvpc_file = built_dist / "static" / "pvpc.json"
    assert pvpc_file.is_file(), "Falta dist/static/pvpc.json"
    pvpc = json.loads(pvpc_file.read_text(encoding="utf-8"))
    for key in ("fecha_iso", "fecha_bonita", "actualizado", "es_oficial", "media", "min", "max", "horas"):
        assert key in pvpc, f"Falta clave '{key}' en dist/static/pvpc.json"

    assert ISO_DATE_RE.match(pvpc["fecha_iso"])
    assert isinstance(pvpc["media"], (int, float)) and math.isfinite(pvpc["media"])
    assert 23 <= len(pvpc["horas"]) <= 25
    for h in pvpc["horas"]:
        assert 0 <= h["hora"] <= 23
        assert isinstance(h["precio"], (int, float)) and math.isfinite(h["precio"])
        assert h["nivel"] in {"barata", "media", "cara"}
        assert 14 <= h["pct"] <= 100


def test_robots_txt_is_generated_and_valid(built_dist: Path) -> None:
    robots_file = built_dist / "robots.txt"
    assert robots_file.is_file() and robots_file.stat().st_size > 0
    content = robots_file.read_text(encoding="utf-8")
    assert "User-agent: *" in content
    assert "Allow: /" in content
    assert f"Sitemap: {BASE_URL}/sitemap.xml" in content


def test_sitemap_xml_is_well_formed_and_complete(
    built_dist: Path, appliances: list[dict]
) -> None:
    sitemap_file = built_dist / "sitemap.xml"
    assert sitemap_file.is_file() and sitemap_file.stat().st_size > 0

    xml_text = sitemap_file.read_text(encoding="utf-8")
    root = ET.fromstring(xml_text)
    assert root.tag == "{http://www.sitemaps.org/schemas/sitemap/0.9}urlset"

    url_nodes = root.findall("sm:url", SITEMAP_NS)
    locs: list[str] = []
    for node in url_nodes:
        loc_el = node.find("sm:loc", SITEMAP_NS)
        lastmod_el = node.find("sm:lastmod", SITEMAP_NS)
        assert loc_el is not None and loc_el.text
        assert lastmod_el is not None and lastmod_el.text
        assert ISO_DATE_RE.match(lastmod_el.text.strip()), (
            f"lastmod inválido en sitemap.xml: {lastmod_el.text!r}"
        )
        locs.append(loc_el.text.strip())

    expected_locs = [f"{BASE_URL}/"] + [f"{BASE_URL}/{item['slug']}/" for item in appliances]
    assert len(locs) == len(set(locs)), "URLs duplicadas en sitemap.xml"
    assert set(locs) == set(expected_locs), (
        f"Diferencia en URLs del sitemap.\n"
        f"Faltan: {set(expected_locs) - set(locs)}\n"
        f"Sobran: {set(locs) - set(expected_locs)}"
    )


# ---------------------------------------------------------------------------
# 3. Verificación HTML SEO y JSON-LD en todas las páginas de dist/
# ---------------------------------------------------------------------------


def test_all_compiled_html_pages_have_valid_seo_and_jsonld(
    built_dist: Path, appliances: list[dict]
) -> None:
    html_files = sorted(built_dist.rglob("*.html"))
    expected_count = 1 + len(appliances)
    assert len(html_files) == expected_count, (
        f"Se esperaban {expected_count} páginas HTML en dist/, encontradas {len(html_files)}"
    )

    appliances_by_slug = {item["slug"]: item for item in appliances}

    for html_file in html_files:
        rel = html_file.relative_to(built_dist).as_posix()
        parser = _PageSEOParser()
        parser.feed(html_file.read_text(encoding="utf-8"))
        parser.close()

        # Exactamente un <h1> no vacío
        assert len(parser.h1_texts) == 1, (
            f"{rel} debe tener exactamente un <h1>, tiene {len(parser.h1_texts)}"
        )
        assert parser.h1_texts[0], f"{rel} tiene un <h1> vacío"

        # Exactamente un <title> no vacío
        assert len(parser.title_texts) == 1, (
            f"{rel} debe tener exactamente un <title>, tiene {len(parser.title_texts)}"
        )
        assert parser.title_texts[0], f"{rel} tiene un <title> vacío"

        # Exactamente un <meta name="description"> no vacío
        assert len(parser.meta_descriptions) == 1, (
            f"{rel} debe tener exactamente un meta description, tiene {len(parser.meta_descriptions)}"
        )
        assert parser.meta_descriptions[0], f"{rel} tiene meta description vacío"

        # Exactamente un <link rel="canonical"> coherente con la ruta
        assert len(parser.canonicals) == 1, (
            f"{rel} debe tener exactamente un canonical, tiene {len(parser.canonicals)}"
        )
        if rel == "index.html":
            expected_canonical = f"{BASE_URL}/"
        else:
            slug = html_file.parent.name
            expected_canonical = f"{BASE_URL}/{slug}/"
        assert parser.canonicals[0] == expected_canonical, (
            f"Canonical incorrecto en {rel}: {parser.canonicals[0]!r} != {expected_canonical!r}"
        )

        # Todos los bloques JSON-LD presentes deben ser JSON válido con @context y @type
        parsed_schemas: list[dict] = []
        for idx, raw_block in enumerate(parser.jsonld_blocks):
            data = json.loads(raw_block)
            entries = data if isinstance(data, list) else [data]
            for entry in entries:
                assert isinstance(entry, dict), (
                    f"Bloque JSON-LD #{idx} inválido en {rel}: se esperaba objeto JSON"
                )
                assert "@context" in entry and "@type" in entry, (
                    f"Bloque JSON-LD #{idx} en {rel} sin @context/@type"
                )
                parsed_schemas.append(entry)

        # Las páginas de electrodomésticos deben incluir schema FAQPage válido
        if rel != "index.html":
            slug = html_file.parent.name
            assert parsed_schemas, f"{rel} debe incluir al menos un bloque JSON-LD"
            faq_schemas = [s for s in parsed_schemas if s.get("@type") == "FAQPage"]
            assert faq_schemas, f"{rel} debe incluir JSON-LD de tipo FAQPage"
            main_entity = faq_schemas[0].get("mainEntity", [])
            assert len(main_entity) == len(appliances_by_slug[slug]["faqs"]), (
                f"Número de preguntas en FAQPage no coincide con datos en {rel}"
            )
            for q in main_entity:
                assert q.get("@type") == "Question"
                assert q.get("name")
                ans = q.get("acceptedAnswer", {})
                assert ans.get("@type") == "Answer" and ans.get("text")


# ---------------------------------------------------------------------------
# 4. Sintaxis JS con node --check y blindaje de cálculo eléctrico (valores límite)
# ---------------------------------------------------------------------------


def test_all_static_js_files_pass_node_check() -> None:
    js_files = sorted(STATIC_DIR.glob("*.js"))
    assert js_files, "No se encontraron archivos *.js en static/"
    assert STATIC_DIR / "app.js" in js_files, "Falta static/app.js"

    for js_file in js_files:
        result = subprocess.run(
            ["node", "--check", str(js_file)],
            cwd=ROOT_DIR,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        assert result.returncode == 0, (
            f"Error de sintaxis en {js_file.name}:\n{result.stderr}"
        )


def _run_app_js_scenarios(scenarios: list[dict]) -> list[dict]:
    """Ejecuta static/app.js en Node.js con un DOM mínimo y fetch simulado."""
    runner_js = r"""
const fs = require('fs');
const vm = require('vm');

const appCode = fs.readFileSync(process.argv[1], 'utf8');
const scenarios = JSON.parse(process.argv[2]);

function makeElement(id, value = '') {
  const listeners = {};
  return {
    id,
    value: String(value),
    textContent: '',
    innerHTML: '',
    className: '',
    classList: {
      classes: new Set(),
      add(c) { this.classes.add(c); },
    },
    addEventListener(type, fn) {
      listeners[type] = listeners[type] || [];
      listeners[type].push(fn);
    },
    dispatch(type) {
      for (const fn of (listeners[type] || [])) fn();
    },
  };
}

async function runScenario(sc) {
  const elements = {};
  if (sc.mode === 'calculator') {
    elements['appliance-calc'] = makeElement('appliance-calc');
    elements['preset-select'] = makeElement('preset-select', sc.preset ?? sc.watts);
    elements['watts-input'] = makeElement('watts-input', sc.watts);
    elements['hours-input'] = makeElement('hours-input', sc.hours);
    elements['days-input'] = makeElement('days-input', sc.days);
    elements['calc-now-hour'] = makeElement('calc-now-hour');
    elements['cost-now'] = makeElement('cost-now');
    elements['cost-min'] = makeElement('cost-min');
    elements['cost-max'] = makeElement('cost-max');
    elements['kwh-day'] = makeElement('kwh-day');
    elements['cost-month'] = makeElement('cost-month');
    elements['saving-month'] = makeElement('saving-month');
  } else {
    elements['now-tramo'] = makeElement('now-tramo');
    elements['now-price'] = makeElement('now-price');
    elements['now-badge'] = makeElement('now-badge');
  }

  const barEl = makeElement('bar');
  const rowEl = makeElement('row');

  const horas = Array.from({ length: 24 }, (_, h) => ({
    hora: h,
    tramo: `${String(h).padStart(2, '0')}:00 - ${String((h + 1) % 24).padStart(2, '0')}:00`,
    etiqueta: `${String(h).padStart(2, '0')}h`,
    precio: sc.prices.now,
    nivel: 'media',
    nivel_texto: 'Media',
    pct: 50,
  }));

  const pvpcPayload = {
    media: sc.prices.media,
    min: { hora: 3, etiqueta: '03h', tramo: '03:00 - 04:00', precio: sc.prices.min },
    max: { hora: 20, etiqueta: '20h', tramo: '20:00 - 21:00', precio: sc.prices.max },
    horas,
  };

  const sandbox = {
    Intl,
    Date,
    Math,
    Number,
    parseInt,
    parseFloat,
    fetch: async () => {
      if (sc.failFetch) throw new Error('Simulated network error');
      return { json: async () => pvpcPayload };
    },
    document: {
      getElementById: (id) => elements[id] || null,
      querySelector: (sel) => {
        if (sel.startsWith('.bar-col')) return barEl;
        if (sel.startsWith('tr[data-row-hour')) return rowEl;
        return null;
      },
    },
  };

  vm.runInNewContext(appCode, sandbox, { filename: 'static/app.js' });
  await new Promise((resolve) => setImmediate(resolve));

  if (sc.triggerPresetChange !== undefined) {
    elements['preset-select'].value = String(sc.triggerPresetChange);
    elements['preset-select'].dispatch('change');
  }

  if (sc.mode === 'calculator') {
    return {
      name: sc.name,
      wattsValue: elements['watts-input'].value,
      kwhDay: elements['kwh-day'].textContent,
      costNow: elements['cost-now'].textContent,
      costMin: elements['cost-min'].textContent,
      costMax: elements['cost-max'].textContent,
      costMonth: elements['cost-month'].textContent,
      savingMonth: elements['saving-month'].textContent,
    };
  }

  return {
    name: sc.name,
    nowTramo: elements['now-tramo'].textContent,
    nowPrice: elements['now-price'].innerHTML,
    nowBadge: elements['now-badge'].textContent,
    barHasIsNow: barEl.classList.classes.has('is-now'),
    rowHasRowNow: rowEl.classList.classes.has('row-now'),
  };
}

(async () => {
  const out = [];
  for (const sc of scenarios) {
    out.push(await runScenario(sc));
  }
  process.stdout.write(JSON.stringify(out));
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    result = subprocess.run(
        ["node", "-e", runner_js, str(STATIC_DIR / "app.js"), json.dumps(scenarios)],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, (
        f"Falló la ejecución de static/app.js en Node:\n{result.stderr}"
    )
    return json.loads(result.stdout)


def test_app_js_cost_calculator_reference_and_boundary_values() -> None:
    scenarios = [
        {
            "name": "referencia",
            "mode": "calculator",
            "watts": 1000,
            "hours": 2,
            "days": 30,
            "prices": {"now": 0.15, "min": 0.05, "max": 0.25, "media": 0.12},
        },
        {
            "name": "cero_watts",
            "mode": "calculator",
            "watts": 0,
            "hours": 4,
            "days": 30,
            "prices": {"now": 0.15, "min": 0.05, "max": 0.25, "media": 0.12},
        },
        {
            "name": "cero_horas",
            "mode": "calculator",
            "watts": 1500,
            "hours": 0,
            "days": 30,
            "prices": {"now": 0.15, "min": 0.05, "max": 0.25, "media": 0.12},
        },
        {
            "name": "cero_dias",
            "mode": "calculator",
            "watts": 1500,
            "hours": 2,
            "days": 0,
            "prices": {"now": 0.15, "min": 0.05, "max": 0.25, "media": 0.12},
        },
        {
            "name": "entradas_negativas",
            "mode": "calculator",
            "watts": -1200,
            "hours": -5,
            "days": -30,
            "prices": {"now": 0.15, "min": 0.05, "max": 0.25, "media": 0.12},
        },
        {
            "name": "entradas_no_numericas",
            "mode": "calculator",
            "watts": "",
            "hours": "abc",
            "days": "NaN",
            "prices": {"now": 0.15, "min": 0.05, "max": 0.25, "media": 0.12},
        },
        {
            "name": "precio_cero",
            "mode": "calculator",
            "watts": 2000,
            "hours": 3,
            "days": 30,
            "prices": {"now": 0.0, "min": 0.0, "max": 0.0, "media": 0.0},
        },
        {
            "name": "precio_pvpc_negativo",
            "mode": "calculator",
            "watts": 1000,
            "hours": 2,
            "days": 30,
            "prices": {"now": 0.05, "min": -0.02, "max": 0.20, "media": 0.08},
        },
        {
            "name": "precio_extremo_alto",
            "mode": "calculator",
            "watts": 15000,
            "hours": 24,
            "days": 31,
            "prices": {"now": 5.0, "min": 1.0, "max": 99.99, "media": 10.0},
        },
        {
            "name": "precio_plano",
            "mode": "calculator",
            "watts": 1200,
            "hours": 2,
            "days": 30,
            "prices": {"now": 0.15, "min": 0.15, "max": 0.15, "media": 0.15},
        },
        {
            "name": "cambio_preset",
            "mode": "calculator",
            "watts": 1000,
            "hours": 2,
            "days": 10,
            "triggerPresetChange": 2500,
            "prices": {"now": 0.20, "min": 0.10, "max": 0.30, "media": 0.20},
        },
        {
            "name": "portada_ticker",
            "mode": "home",
            "prices": {"now": 0.1234, "min": 0.08, "max": 0.22, "media": 0.14},
        },
        {
            "name": "portada_fallo_fetch",
            "mode": "home",
            "failFetch": True,
            "prices": {"now": 0.1234, "min": 0.08, "max": 0.22, "media": 0.14},
        },
    ]

    results = {r["name"]: r for r in _run_app_js_scenarios(scenarios)}

    # Comprobar ausencia global de NaN / Infinity en todos los escenarios de calculadora
    calc_names = [s["name"] for s in scenarios if s["mode"] == "calculator"]
    for name in calc_names:
        res = results[name]
        for field in ("kwhDay", "costNow", "costMin", "costMax", "costMonth", "savingMonth"):
            val = res[field]
            assert val, f"{name}.{field} está vacío"
            assert "NaN" not in val and "Infinity" not in val, (
                f"{name}.{field} produjo un valor inválido: {val!r}"
            )

    # Caso de referencia exacto
    ref = results["referencia"]
    assert ref["kwhDay"] == "2.00 kWh"
    assert _parse_es_eur(ref["costNow"]) == pytest.approx(0.30, abs=0.01)
    assert _parse_es_eur(ref["costMin"]) == pytest.approx(0.10, abs=0.01)
    assert _parse_es_eur(ref["costMax"]) == pytest.approx(0.50, abs=0.01)
    assert _parse_es_eur(ref["costMonth"]) == pytest.approx(7.20, abs=0.01)
    assert _parse_es_eur(ref["savingMonth"]) == pytest.approx(12.00, abs=0.01)

    # Casos de 0 kWh, negativos y entradas no numéricas
    for zero_case in ("cero_watts", "cero_horas", "entradas_negativas", "entradas_no_numericas"):
        r = results[zero_case]
        assert r["kwhDay"] == "0.00 kWh"
        assert _parse_es_eur(r["costNow"]) == pytest.approx(0.0, abs=0.001)
        assert _parse_es_eur(r["costMonth"]) == pytest.approx(0.0, abs=0.001)
        assert _parse_es_eur(r["savingMonth"]) == pytest.approx(0.0, abs=0.001)

    # 0 días al mes
    r_days = results["cero_dias"]
    assert r_days["kwhDay"] == "3.00 kWh"
    assert _parse_es_eur(r_days["costMonth"]) == pytest.approx(0.0, abs=0.001)
    assert _parse_es_eur(r_days["savingMonth"]) == pytest.approx(0.0, abs=0.001)

    # Precio 0 €/kWh
    r_zero_price = results["precio_cero"]
    assert r_zero_price["kwhDay"] == "6.00 kWh"
    assert _parse_es_eur(r_zero_price["costNow"]) == pytest.approx(0.0, abs=0.001)
    assert _parse_es_eur(r_zero_price["savingMonth"]) == pytest.approx(0.0, abs=0.001)

    # Precio PVPC negativo en hora valle
    r_neg = results["precio_pvpc_negativo"]
    assert _parse_es_eur(r_neg["costMin"]) == pytest.approx(-0.04, abs=0.01)
    assert _parse_es_eur(r_neg["savingMonth"]) == pytest.approx(13.20, abs=0.01)

    # Precios y potencias extremos
    r_ext = results["precio_extremo_alto"]
    assert r_ext["kwhDay"] == "360.00 kWh"
    assert math.isfinite(_parse_es_eur(r_ext["costMax"]))
    assert _parse_es_eur(r_ext["costNow"]) == pytest.approx(1800.0, abs=0.05)

    # Día con precio plano -> ahorro 0
    assert _parse_es_eur(results["precio_plano"]["savingMonth"]) == pytest.approx(0.0, abs=0.001)

    # Cambio de selector preset actualiza vatios y recalcula
    r_preset = results["cambio_preset"]
    assert r_preset["wattsValue"] == "2500"
    assert r_preset["kwhDay"] == "5.00 kWh"
    assert _parse_es_eur(r_preset["costNow"]) == pytest.approx(1.00, abs=0.01)
    assert _parse_es_eur(r_preset["costMonth"]) == pytest.approx(10.00, abs=0.01)

    # Portada en vivo y fallback silencioso ante fallo de fetch
    r_home = results["portada_ticker"]
    assert "0.1234" in r_home["nowPrice"]
    assert r_home["nowBadge"] == "Hora Media"
    assert r_home["barHasIsNow"] is True
    assert r_home["rowHasRowNow"] is True

    r_fail = results["portada_fallo_fetch"]
    assert r_fail["nowPrice"] == ""
    assert r_fail["barHasIsNow"] is False


def test_build_enrich_pvpc_handles_extreme_and_dst_inputs() -> None:
    """Comprueba que build.enrich_pvpc maneja precios 0, extremos y cambios de hora (23h/25h)."""
    check_script = """
import json, math
from datetime import date
import build

def make_hours(prices):
    return [
        {
            "hora": idx % 24,
            "tramo": f"{idx % 24:02d}:00 - {(idx + 1) % 24:02d}:00",
            "etiqueta": f"{idx % 24:02d}h",
            "precio": p,
        }
        for idx, p in enumerate(prices)
    ]

cases = {
    "all_zero": [0.0] * 24,
    "extreme_and_negative": [-0.05] * 8 + [0.5] * 8 + [10.0] * 8,
    "dst_23h": [0.10 + i * 0.005 for i in range(23)],
    "dst_25h": [0.08 + i * 0.004 for i in range(25)],
}

summary = {}
for name, prices in cases.items():
    res = build.enrich_pvpc(make_hours(prices), date(2026, 3, 29), es_oficial=True)
    assert math.isfinite(res["media"])
    assert len(res["horas"]) == len(prices)
    for h in res["horas"]:
        assert h["nivel"] in {"barata", "media", "cara"}
        assert isinstance(h["pct"], int) and 14 <= h["pct"] <= 100
    summary[name] = {
        "media": res["media"],
        "min": res["min"]["precio"],
        "max": res["max"]["precio"],
        "count": len(res["horas"]),
    }

print(json.dumps(summary))
"""
    result = subprocess.run(
        [BUILD_PYTHON, "-c", check_script],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, (
        f"Error probando build.enrich_pvpc:\n{result.stderr}"
    )
    summary = json.loads(result.stdout)
    assert summary["all_zero"]["media"] == 0.0
    assert summary["extreme_and_negative"]["min"] == -0.05
    assert summary["extreme_and_negative"]["max"] == 10.0
    assert summary["dst_23h"]["count"] == 23
    assert summary["dst_25h"]["count"] == 25
