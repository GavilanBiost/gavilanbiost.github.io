import html
import json
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime
from datetime import timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, quote_plus, urlparse

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

import home_data
import layout

ARCHIVE_FILE = "data/news_archive.json"
NEWS_PROVIDERS = [
    {
        "name": "Google News",
        "rss_template": "https://news.google.com/rss/search?q={query}&hl=es-419&gl=ES&ceid=ES:es-419",
        "supports_date_windows": True,
        # Google respeta la frase exacta y sus titulares casi nunca repiten el
        # nombre, asi que se confia en las consultas con nombre de pila.
        "trust_full_name_queries": True,
    },
    {
        "name": "Google News (EN)",
        "rss_template": "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en",
        "supports_date_windows": True,
        # Google respeta la frase exacta y sus titulares casi nunca repiten el
        # nombre, asi que se confia en las consultas con nombre de pila.
        "trust_full_name_queries": True,
    },
    {
        "name": "Bing News",
        "rss_template": "https://www.bing.com/news/search?q={query}&format=rss&setlang=es-es",
        "supports_date_windows": False,
    },
    {
        "name": "Bing News (EN)",
        "rss_template": "https://www.bing.com/news/search?q={query}&format=rss&setlang=en-us",
        "supports_date_windows": False,
    },
    {
        "name": "GDELT",
        "rss_template": "https://api.gdeltproject.org/api/v2/doc/doc?query={query}&mode=ArtList&format=rss&maxrecords=50",
        "supports_date_windows": False,
        # GDELT limita a ~1 peticion cada 5 s y devuelve 429 con muchas
        # consultas seguidas; una sola frase amplia basta porque
        # contains_name_variant descarta los homonimos.
        "query_terms": ['"Garcia Gavilan"'],
        "delay_seconds": 6,
    },
    # Buscadores internos de WordPress (?s=...&feed=rss2): notas de prensa
    # institucionales que casi nunca salen en los agregadores. El feed trae el
    # cuerpo completo en content:encoded, donde aparece el nombre.
    {
        "name": "Diari Digital URV",
        "rss_template": "https://diaridigital.urv.cat/?s={query}&feed=rss2&paged={page}",
        "query_terms": ["Garcia-Gavilan"],
        "max_pages": 5,
    },
    {
        "name": "IISPV",
        "rss_template": "https://www.iispv.cat/?s={query}&feed=rss2&paged={page}",
        "query_terms": ["Garcia-Gavilan"],
        "max_pages": 5,
        # iispv.cat no sirve el certificado intermedio (HARICA) y la
        # verificacion falla en Python; es un feed publico de solo lectura.
        "verify_tls": False,
    },
    {
        "name": "NewsTerceraEdad",
        "rss_template": "https://www.news3edad.com/?s={query}&feed=rss2&paged={page}",
        "query_terms": ["Garcia-Gavilan"],
        "max_pages": 5,
    },
    {
        "name": "Salud a Diario",
        "rss_template": "https://www.saludadiario.es/?s={query}&feed=rss2&paged={page}",
        "query_terms": ["Garcia-Gavilan"],
        "max_pages": 5,
    },
    {
        "name": "Geriatricarea",
        "rss_template": "https://www.geriatricarea.com/?s={query}&feed=rss2&paged={page}",
        "query_terms": ["Garcia-Gavilan"],
        "max_pages": 5,
    },
    {
        "name": "Nova Ciencia",
        "rss_template": "https://novaciencia.es/?s={query}&feed=rss2&paged={page}",
        "query_terms": ["Garcia-Gavilan"],
        "max_pages": 5,
    },
    # Feed de autor de SMC Espana: reacciones como experto. Todo el feed es
    # suyo, pero el nombre solo aparece en la ficha de la cita (que no es una
    # noticia), asi que se omite la validacion por nombre y se saltan esas
    # fichas ("Jesus Francisco Garcia - potitos").
    {
        "name": "SMC España",
        "rss_template": "https://sciencemediacentre.es/taxonomy/term/1426/feed",
        "query_terms": [""],
        "trusted_feed": True,
        "skip_title_pattern": r"^jesus francisco garcia\b",
    },
]

# Noticias que ningun feed encuentra (medios sin RSS de busqueda). Se
# comprobo a mano que cada una menciona el nombre; se mezclan con el resto.
MANUAL_NEWS_FILE = "data/news_manual.json"

# Titulares que los buscadores asocian al nombre pero no lo mencionan
# (p. ej. por un enlace lateral a otra noticia suya del mismo medio).
EXCLUDED_NEWS_FILE = "data/news_excluded.json"

CONTENT_ENCODED_TAG = "{http://purl.org/rss/1.0/modules/content/}encoded"

MIN_HISTORY_YEAR = 2010
NAME_QUERY_TERMS = [
    '"Jesus F Garcia Gavilan"',
    '"Jesus F Garcia-Gavilan"',
    '"Jesus Garcia Gavilan"',
    '"Jesus Garcia-Gavilan"',
    '"Jesus Francisco Garcia Gavilan"',
    '"Jesus Francisco Garcia-Gavilan"',
    '"J F Garcia Gavilan"',
    '"J. F. Garcia Gavilan"',
    '"J F Garcia-Gavilan"',
    '"J. F. Garcia-Gavilan"',
    # Frase corta: los medios a veces citan solo el apellido compuesto (sin
    # nombre de pila), p. ej. "el investigador Garcia-Gavilan". Es mas amplia,
    # asi que NO se trata como strict_query: sigue pasando por
    # contains_name_variant para descartar homonimos (otros "Garcia Gavilan").
    '"Garcia Gavilan"',
    '"Garcia-Gavilan"',
]

# Palabras clave (normalizadas) usadas para decidir si vale la pena descargar
# el cuerpo de un articulo cuando el titular no menciona su nombre. Los
# comunicados de prensa (CIBER, universidades, etc.) rara vez incluyen el
# nombre del investigador en el titular, solo en el cuerpo de la noticia.
HEALTH_TOPIC_HINTS = [
    "dieta",
    "nutricion",
    "nutricional",
    "alimentacion",
    "alimento",
    "mediterranea",
    "mediterraneo",
    "cardiovascular",
    "diabetes",
    "insulina",
    "obesidad",
    "microbiota",
    "colesterol",
    "biomarcador",
    "cognitiv",
    "metabolic",
    "metabolismo",
    "metabolom",
    "envejecimiento",
    "epidemiolog",
    "ciberobn",
    "predimed",
    "legumbre",
    "aceite de oliva",
    "sardina",
    "pescado",
    "carne roja",
    "azucar",
    "salud osea",
    "osteoporo",
    "deterioro cognitivo",
    "saciedad",
]

HOMONYM_PATTERNS = [
    r"\bjose\s+manuel\s+garcia\b",
]

SPANISH_MONTHS = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}


def normalize_text(value: str) -> str:
    normalized = unicodedata.normalize("NFD", value)
    normalized = "".join(ch for ch in normalized if unicodedata.category(ch) != "Mn")
    normalized = normalized.lower()
    normalized = re.sub(r"[^a-z0-9\s]", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def is_homonym(text: str) -> bool:
    # Homonimos conocidos: con "garcia gavilan" a secas colaban noticias
    # suyas (p. ej. el directivo de Blue Prism en 2020).
    normalized = normalize_text(text)
    return any(re.search(pattern, normalized) for pattern in HOMONYM_PATTERNS)


def is_full_name_query(query_term: str) -> bool:
    lowered = query_term.lower()
    return '"' in lowered and ("jesus" in lowered or re.search(r"\bj\.?\s*f\b", lowered) is not None)


def contains_name_variant(text: str) -> bool:
    normalized = normalize_text(text)

    # "Gavilan" tambien es una palabra comun del espanol (el ave rapaz), y
    # "Garcia"/"Jesus" son extremadamente frecuentes en noticias. Por eso NO
    # basta con que las palabras aparezcan sueltas en el texto (eso genero
    # falsos positivos, p. ej. noticias sobre "Mons. Garcia Cuerva" que en
    # otra parte del texto mencionaban un "gavilan"); siempre se exige que
    # "Garcia" y "Gavilan" aparezcan adyacentes, como apellido compuesto.
    if is_homonym(normalized):
        return False

    patterns = [
        r"\bjesus\s+f(?:rancisco)?\s+garcia\s+gavilan\b",
        r"\bjesus\s+garcia\s+gavilan\b",
        r"\bj\s*f\s+garcia\s+gavilan\b",
        r"\bgarcia\s+gavilan\b",
    ]

    return any(re.search(pattern, normalized) for pattern in patterns)


def looks_health_related(text: str) -> bool:
    normalized = normalize_text(text)
    return any(hint in normalized for hint in HEALTH_TOPIC_HINTS)


def fetch_article_body_text(url: str, *, max_chars: int = 20000) -> str:
    """Descarga un articulo y devuelve texto plano (best-effort, sin dependencias externas)."""
    if not url:
        return ""

    try:
        response = requests.get(
            url,
            timeout=15,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; JFGG-NewsBot/1.0; +https://github.com/GavilanBiost/gavilanbiost.github.io)"
            },
        )
        response.raise_for_status()
    except requests.RequestException:
        return ""

    raw_html = response.text[: max_chars * 4]
    raw_html = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html)
    text = re.sub(r"(?s)<[^>]+>", " ", raw_html)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_chars]


def format_pub_date(raw_date: str) -> tuple[datetime, str]:
    if not raw_date:
        return datetime.min, "Fecha no disponible"

    try:
        dt = parsedate_to_datetime(raw_date)
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt, dt.strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        # Mostrar fecha cruda evita perder informacion util cuando llega en
        # formatos no RFC822 (p. ej., cadenas localizadas del proveedor).
        raw_clean = re.sub(r"\s+", " ", html.unescape(raw_date)).strip()
        if raw_clean:
            return datetime.min, raw_clean
        return datetime.min, "Fecha no disponible"


def extract_relative_date_from_text(text: str) -> tuple[datetime, str]:
    if not text:
        return datetime.min, "Fecha no disponible"

    normalized = normalize_text(html.unescape(text))
    match = re.search(
        r"\bhace\s+(\d+)\s+(minuto|minutos|hora|horas|dia|dias|semana|semanas|mes|meses|ano|anos)\b",
        normalized,
    )
    if not match:
        return datetime.min, "Fecha no disponible"

    amount = int(match.group(1))
    unit = match.group(2)
    now = datetime.utcnow()

    if unit in {"minuto", "minutos"}:
        dt = now - timedelta(minutes=amount)
    elif unit in {"hora", "horas"}:
        dt = now - timedelta(hours=amount)
    elif unit in {"dia", "dias"}:
        dt = now - timedelta(days=amount)
    elif unit in {"semana", "semanas"}:
        dt = now - timedelta(weeks=amount)
    elif unit in {"mes", "meses"}:
        dt = now - timedelta(days=30 * amount)
    else:
        dt = now - timedelta(days=365 * amount)

    return dt, dt.strftime("%d/%m/%Y")


def extract_date_from_text(text: str) -> tuple[datetime, str]:
    if not text:
        return datetime.min, "Fecha no disponible"

    plain = html.unescape(text)
    plain = re.sub(r"<[^>]+>", " ", plain)
    plain = re.sub(r"\s+", " ", plain).strip()

    # Formato dd/mm/yyyy o dd-mm-yyyy
    match_dmy = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b", plain)
    if match_dmy:
        day, month, year = map(int, match_dmy.groups())
        try:
            dt = datetime(year, month, day)
            return dt, dt.strftime("%d/%m/%Y")
        except ValueError:
            pass

    # Formato yyyy-mm-dd
    match_ymd = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", plain)
    if match_ymd:
        year, month, day = map(int, match_ymd.groups())
        try:
            dt = datetime(year, month, day)
            return dt, dt.strftime("%d/%m/%Y")
        except ValueError:
            pass

    # Formato "25 de marzo de 2026"
    match_spanish = re.search(
        r"\b(\d{1,2})\s+de\s+([a-záéíóú]+)\s+de\s+(\d{4})\b",
        plain,
        flags=re.IGNORECASE,
    )
    if match_spanish:
        day = int(match_spanish.group(1))
        month_name = normalize_text(match_spanish.group(2))
        year = int(match_spanish.group(3))
        month = SPANISH_MONTHS.get(month_name)
        if month:
            try:
                dt = datetime(year, month, day)
                return dt, dt.strftime("%d/%m/%Y")
            except ValueError:
                pass

    return datetime.min, "Fecha no disponible"


def get_item_text(item: ET.Element, tag_name: str) -> str:
    elem = item.find(tag_name)
    if elem is None or elem.text is None:
        return ""
    return elem.text.strip()


def resolve_article_url(raw_url: str) -> str:
    """Resuelve links de Google News a la URL final del artículo cuando es posible."""
    if not raw_url:
        return ""

    parsed = urlparse(raw_url)
    if parsed.netloc.lower() not in {"news.google.com", "www.news.google.com"}:
        return raw_url

    try:
        response = requests.get(
            raw_url,
            timeout=15,
            allow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; JFGG-NewsBot/1.0; +https://github.com/GavilanBiost/gavilanbiost.github.io)"
            },
        )
        if response.ok:
            final_url = response.url or raw_url
            # Desde IPs europeas Google redirige a su pagina de consentimiento.
            if "consent.google.com" not in final_url:
                return final_url
    except requests.RequestException:
        pass

    try:
        response = requests.get(
            raw_url,
            timeout=15,
            allow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0"},
        )
        if response.ok:
            final_url = response.url or raw_url
            if final_url and "google.com" not in urlparse(final_url).netloc:
                return final_url
    except requests.RequestException:
        pass

    return raw_url


def article_key(link: str) -> tuple:
    """Identifica el artículo aunque cambien el protocolo o las etiquetas de campaña."""
    url = urlparse(link)
    if url.hostname in {"www.bing.com", "bing.com"} and url.path == "/news/apiclick.aspx":
        target = parse_qs(url.query).get("url", [""])[0]
        if urlparse(target).scheme in {"http", "https"}:
            url = urlparse(target)
    host = (url.hostname or "").removeprefix("www.")
    query = tuple(sorted(
        (k, v) for k, v in parse_qsl(url.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in {"gclid", "fbclid"}
    ))
    if host == "news.google.com":
        return host, url.path.removeprefix("/rss"), ()
    return host, url.path.rstrip("/"), url.params, query


def headline_key(item: dict) -> tuple:
    """Google añade el medio al título. Bing a menudo solo identifica el portal."""
    title = item["title"]
    source = item["source"]
    headline, sep, suffix = title.rpartition(" - ")
    if sep and normalize_text(suffix) == normalize_text(source):
        title = headline
    if source.startswith(("Bing News", "Google News")):
        source = article_key(item["link"])[0]

    # Conservar también titulares en alfabetos no latinos.
    def key(text):
        text = unicodedata.normalize("NFKD", text.casefold())
        return "".join(ch for ch in text if ch.isalnum())

    return key(source), key(title)


def merge_news(items: list[dict], excluded: list[str]) -> list[dict]:
    """Conservar las menciones por medio y preferir enlaces directos a Google News."""
    def via_google(item):
        return urlparse(item["link"]).hostname in {"news.google.com", "www.news.google.com"}

    kept = []
    urls = set()
    headlines = set()
    dated_headlines = set()
    for pos, item in sorted(enumerate(items), key=lambda pair: via_google(pair[1])):
        title = normalize_text(item["title"])
        if any(fragment in title for fragment in excluded):
            continue
        url = article_key(item["link"])
        headline = headline_key(item)
        dated = (headline, item["pub_date"])
        if url in urls or dated in dated_headlines or (via_google(item) and headline in headlines):
            continue
        urls.add(url)
        headlines.add(headline)
        dated_headlines.add(dated)
        kept.append((pos, item))

    # La ordenación estable conserva el orden de las noticias del mismo día.
    return [item for _, item in sorted(kept, key=lambda pair: (-pair[1]["pub_dt"].toordinal(), pair[0]))]


def read_archive() -> list[dict]:
    """El histórico es obligatorio. Un error de lectura debe detener la publicación."""
    with open(ARCHIVE_FILE, encoding="utf-8") as f:
        items = json.load(f)
    if not isinstance(items, list) or not items:
        raise ValueError("Histórico de noticias vacío o inválido")
    for item in items:
        item["pub_dt"], _ = extract_date_from_text(item["pub_date"])
    return items


def save_archive(items: list[dict]) -> None:
    records = [
        {key: item[key] for key in ("title", "link", "source", "pub_date")}
        for item in items
    ]
    path = Path(ARCHIVE_FILE)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def build_search_queries(use_date_windows: bool = True) -> list[str]:
    current_year = datetime.utcnow().year
    date_windows = [""]

    # Dividir por año fuerza a Google News a devolver resultados historicos.
    if use_date_windows:
        for year in range(current_year, MIN_HISTORY_YEAR - 1, -1):
            date_windows.append(f" after:{year}-01-01 before:{year + 1}-01-01")

    queries = []
    seen = set()
    for base_term in NAME_QUERY_TERMS:
        for window in date_windows:
            query = f"{base_term}{window}".strip()
            if query not in seen:
                seen.add(query)
                queries.append(query)
    return queries


def register_candidate(
    all_news: list[dict],
    *,
    title: str,
    link: str,
    description: str,
    source: str,
    pub_date_raw: str,
    content: str = "",
    trusted: bool = False,
) -> None:
    url = urlparse(link)
    if not title or url.scheme not in {"http", "https"} or not url.hostname:
        return

    if is_homonym(f"{title} {description} {content}"):
        return

    # Las fichas de perfil (p. ej. la pagina del investigador en el IISPV)
    # salen en las busquedas internas pero no son noticias.
    if contains_name_variant(title) and len(normalize_text(title).split()) <= 5:
        return

    combined_text = f"{title} {description}"
    # No confiar en que el proveedor (Bing/GDELT) respete la frase exacta de
    # la consulta: siempre se revalida localmente para evitar falsos
    # positivos (p. ej. articulos que solo comparten "Jesus"/"Garcia").
    if not trusted and not contains_name_variant(f"{combined_text} {content}"):
        # Los comunicados de prensa sobre su investigacion casi nunca lo
        # nombran en el titular, solo en el cuerpo. Si el titular sugiere un
        # tema de su area, se descarga el articulo para buscar su nombre ahi
        # antes de descartarlo.
        if not looks_health_related(combined_text):
            return
        body_text = fetch_article_body_text(link)
        if not body_text or not contains_name_variant(body_text):
            return

    pub_dt, pub_date = format_pub_date(pub_date_raw)
    if pub_dt == datetime.min:
        # Algunos feeds (p. ej. SMC Espana) usan "26/08/2026 - 00:30".
        pub_dt, pub_date = extract_date_from_text(f"{pub_date_raw} {combined_text}")
    if pub_dt == datetime.min:
        pub_dt, pub_date = extract_relative_date_from_text(combined_text)

    all_news.append({
        "title": title,
        "link": link,
        "source": source,
        "pub_date": pub_date,
        "pub_dt": pub_dt,
    })


def fetch_news() -> list[dict]:
    archive = read_archive()
    # Si el archivo se truncó aunque siga siendo JSON válido, no publicar el recorte.
    published = home_data.read_search_index().get("noticias", [])
    saved_links = {item["link"] for item in archive}
    if any(card["url"] not in saved_links for card in published):
        raise ValueError("Faltan noticias publicadas en el histórico")
    all_news = []

    for provider in NEWS_PROVIDERS:
        provider_name = provider["name"]
        rss_template = provider["rss_template"]
        use_date_windows = provider.get("supports_date_windows", False)
        query_terms = provider.get("query_terms") or build_search_queries(
            use_date_windows=use_date_windows
        )
        max_pages = provider.get("max_pages", 1)
        delay_seconds = provider.get("delay_seconds", 0)

        for query_term in query_terms:
            for page in range(1, max_pages + 1):
                feed_url = rss_template.format(query=quote_plus(query_term), page=page)
                print(f"[{provider_name}] Consultando: {query_term} (pagina {page})")

                if delay_seconds:
                    time.sleep(delay_seconds)

                try:
                    response = requests.get(
                        feed_url,
                        timeout=20,
                        headers={"User-Agent": "Mozilla/5.0"},
                        verify=provider.get("verify_tls", True),
                    )
                    response.raise_for_status()
                except requests.RequestException as exc:
                    # WordPress responde 404 al pasar de la ultima pagina.
                    if page == 1:
                        print(f"  [{provider_name}] Error en feed: {exc}")
                    break

                try:
                    root = ET.fromstring(response.content)
                except ET.ParseError as exc:
                    print(f"  [{provider_name}] XML invalido: {exc}")
                    break

                items = root.findall(".//item")
                if not items:
                    break

                skip_title_pattern = provider.get("skip_title_pattern")
                for item in items:
                    title = get_item_text(item, "title")
                    if skip_title_pattern and re.search(skip_title_pattern, normalize_text(title)):
                        continue
                    register_candidate(
                        all_news,
                        title=title,
                        link=resolve_article_url(get_item_text(item, "link")),
                        description=get_item_text(item, "description"),
                        source=get_item_text(item, "source") or provider_name,
                        pub_date_raw=(
                            get_item_text(item, "pubDate")
                            or get_item_text(item, "published")
                            or get_item_text(item, "updated")
                        ),
                        content=get_item_text(item, CONTENT_ENCODED_TAG),
                        trusted=provider.get("trusted_feed", False)
                        or (
                            provider.get("trust_full_name_queries", False)
                            and is_full_name_query(query_term)
                        ),
                    )

    try:
        with open(MANUAL_NEWS_FILE, encoding="utf-8") as f:
            manual_news = json.load(f)
    except FileNotFoundError:
        manual_news = []
    manual = []
    for entry in manual_news:
        register_candidate(
            manual,
            title=entry["title"],
            link=entry["link"],
            description="",
            source=entry["source"],
            pub_date_raw=entry["date"],
            trusted=True,
        )

    with open(EXCLUDED_NEWS_FILE, encoding="utf-8") as f:
        excluded = list(filter(None, map(normalize_text, json.load(f))))

    # Las correcciones manuales tienen prioridad. Los feeds solo añaden menciones.
    merged = merge_news(manual + archive + all_news, excluded)
    print(f"Histórico: {len(archive)}. Total tras revisar las fuentes: {len(merged)}")
    return merged


def news_year(item: dict) -> str:
    return str(item["pub_dt"].year) if item["pub_dt"] != datetime.min else ""


def build_news_card(item: dict) -> str:
    return layout.card(
        title=item["title"] or "Sin título",
        url=item["link"] or "#",
        meta=f"{item['source'] or 'Google News'} · {item['pub_date'] or 'Fecha no disponible'}",
        year=news_year(item),
        external=True,
    )


def update_home(news_items: list[dict]) -> None:
    """Guarda las noticias en los JSON que leen la portada y el buscador."""
    cards = [
        home_data.card_entry(
            title=item["title"] or "Sin título",
            url=item["link"] or "#",
            meta=f"{item['source'] or 'Google News'} · {item['pub_date'] or 'Fecha no disponible'}",
            description=item["source"] or "",
            year=news_year(item),
        )
        for item in news_items
    ]
    count = home_data.update_section("noticias", cards)
    print(f"✓ Se actualizaron {count} noticias en la portada")


def create_news_page(all_news: list[dict]) -> None:
    """Crea la página news.html con todas las noticias agrupadas por año."""
    generated_at = layout.last_updated_timestamp()

    # Agrupar noticias por año, de más reciente a más antiguo.
    news_by_year: dict[int, list[dict]] = {}
    for item in all_news:
        year = item["pub_dt"].year if item["pub_dt"] != datetime.min else 0
        news_by_year.setdefault(year, []).append(item)

    body_parts = []
    for year in sorted(news_by_year, reverse=True):
        label = str(year) if year != 0 else "Sin fecha"
        body_parts.append(f'<h3 class="archive-year">{html.escape(label)}</h3>')
        for item in news_by_year[year]:
            body_parts.append(build_news_card(item))

    if not body_parts:
        body_parts.append(
            '<p class="archive-empty">No se encontraron noticias con menciones a Jesús F García Gavilán.</p>'
        )

    years = [str(year) for year in sorted(news_by_year, reverse=True) if year != 0]

    page = "\n".join(
        [
            layout.head(
                "Noticias y divulgación · Jesús F. García Gavilán",
                "Noticias, entrevistas y menciones en prensa sobre investigaciones en nutrición, metabolómica y salud en las que participa Jesús F. García Gavilán.",
                f"{layout.SITE_URL}/news.html",
            ),
            layout.navbar(current="/news.html"),
            '    <div class="page-shell">',
            '        <main id="main-content">',
            '            <section class="content-section" id="noticias" data-archive aria-labelledby="noticias-heading">',
            '                <div class="page-header">',
            '                    <p class="eyebrow">PRENSA · MENCIONES</p>',
            '                    <h1 id="noticias-heading">Noticias</h1>',
            '                    <p>Menciones en prensa y divulgación de la investigación en la que he participado.</p>',
            "                </div>",
            f'                <p class="page-meta" id="noticias-archive-last-updated">Última actualización: {generated_at}</p>',
            layout.archive_filters("Buscar noticias", years),
            '                <div id="noticias-archive-content">',
            "\n".join(body_parts),
            "                </div>",
            '                <p class="archive-empty" data-archive-empty hidden>Sin coincidencias. Prueba otra palabra clave o quita los filtros.</p>',
            layout.page_actions(),
            "            </section>",
            "        </main>",
            "    </div>",
            layout.footer(),
        ]
    )

    with open("news.html", "w", encoding="utf-8") as f:
        f.write(page + "\n")


if __name__ == "__main__":
    print("Buscando noticias...")
    all_news = fetch_news()
    print(f"Noticias relevantes encontradas: {len(all_news)}")
    
    # Actualizar la portada con solo las últimas noticias
    update_home(all_news)

    # Crear página de archivo con todas las noticias por año
    create_news_page(all_news)
    save_archive(all_news)
    print(f"✓ news.html creado con {len(all_news)} noticias agrupadas por año")
