"""Temas de la portada y del buscador. Cada ficha aporta un voto por tema."""

import html
import math
import re
import unicodedata
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

# Expresiones sobre texto sin acentos. El orden es el de la nube.
VOCABULARIO = {
    "machine learning": r"machine learning|aprendizaje automatico",
    "nutrición": r"nutric\w*|nutrition\w*|diet\w*|intake|foods?|alimenta(?:cion|rio|ria)s?|alimentos?",
    "PREDIMED": r"predimed",
    "R": r"r",
    "metabolómica": r"metabolom\w*",
    "Python": r"python",
    "dieta mediterránea": r"dieta mediterranea|mediterranean (?:style )?diet\w*|meddiet",
    "microbiota": r"microbiot\w*|microbiom\w*",
    "obesidad": r"obes\w*|overweight|sobrepeso",
    "mujeres": r"mujer(?:es)?|women|females?",
    "supervivencia": r"supervivencia|survival|cox|hazards?",
    "metabolitos": r"metabolit\w*",
    "cardiovascular": r"cardiovascular\w*|cardiometabol\w*|heart|corazon",
    "ómicas": r"(?:multi ?)?(?:omic|proteom|genom|transcriptom|metabolom|lipidom|epigenom)\w*",
    "diabetes": r"diabet\w*",
    "envejecimiento": r"older adults|age?ing|envejec\w*",
    "visualización": r"visuali[sz]\w*",
    "síndrome metabólico": r"metabolic syndrome|sindrome metabolico",
    "actividad física": r"physical activity|actividad fisica|exercise|ejercicio|sedentar\w*",
    "dimensionalidad": r"dimensional\w*|t sne|pca",
    "deep learning": r"deep learning|aprendizaje profundo",
    "inflamación": r"inflamm\w*|inflama\w*",
    "mortalidad": r"mortality|mortalidad",
    "regresión": r"regresion\w*|regression\w*",
    "IA": r"ia|ai|inteligencia artificial|artificial intelligence",
    "publicaciones": r"publicacion(?:es)?|publications?",
}


def normalize(text):
    text = unicodedata.normalize("NFD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", text).strip()


class ArticleText(HTMLParser):
    """Solo contenido editorial. Los tutoriales pueden tener varios <article>."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.depth = self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag == "article":
            self.depth += 1
        if tag in {"script", "style", "nav", "svg", "noscript"}:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag == "article":
            self.depth -= 1
        if tag in {"script", "style", "nav", "svg", "noscript"}:
            self.skip -= 1

    def handle_data(self, data):
        if self.depth and not self.skip:
            self.parts.append(data)


def document(card, section):
    parts = [card.get(k, "") for k in ("title", "originalTitle", "meta", "description")]
    parts.extend("R" if tag == "r" else tag for tag in card.get("tags", []))
    url = card["url"]
    if section in ("posts", "tutoriales") and re.fullmatch(r"/(?:post|tutoriales)/[^/]+\.html", url):
        parser = ArticleText()
        parser.feed(Path(url[1:]).read_text(encoding="utf-8"))
        parser.close()
        parts.extend(parser.parts)
    text = " ".join(parts)
    # No confundir la correlación r, el R² o los créditos de imágenes con temas.
    text = re.sub(r"\br\b|\bR(?=\s*(?:²|2\b|[=≈]))", " ", text)
    text = re.sub(r"generad[ao]s? (?:con|por) IA\b", " ", text, flags=re.I)
    return normalize(text)


def index_topics(index):
    """Crea las coincidencias que filtra React y resume esas mismas listas."""
    patterns = dict(VOCABULARIO)
    tags = Counter(tag for cards in index.values() for card in cards
                   for tag in set(card.get("tags", [])))
    # Estas etiquetas siguen disponibles en el buscador y en las fichas.
    excluded = {"blog", "hidrix"}
    known = {normalize(label) for label in patterns}
    for tag in sorted(tags):
        key = normalize(tag)
        if tags[tag] >= 2 and key and key not in excluded and key not in known:
            patterns[tag] = re.escape(key)
            known.add(key)

    rules = {name: re.compile(rf"\b(?:{pattern})\b") for name, pattern in patterns.items()}
    counts = Counter()
    for section, cards in index.items():
        for card in cards:
            text = document(card, section)
            # Las iniciales de la autoría de PubMed no son lenguajes de programación.
            title = normalize(card["title"]) if section == "publicaciones" else text
            matches = [name for name, rx in rules.items()
                       if rx.search(title if name in ("R", "IA") else text)]
            card["topics"] = matches
            counts.update(matches)

    maximum = max(counts.values(), default=0)
    return [
        {"label": name, "count": n,
         "weight": round(math.log(n) / math.log(maximum), 5) if maximum > 1 else 0}
        for name in patterns if (n := counts[name])
    ]


def render_cloud(cloud):
    buttons = []
    for item in cloud:
        label = html.escape(item["label"])
        n = item["count"]
        hint = f"{n} resultado" if n == 1 else f"{n} resultados"
        buttons.append(
            f'<button type="button" class="topic" style="--weight:{item["weight"]}" '
            f'data-count="{n}" data-hint="{hint}" aria-label="Buscar {label}, {hint}">{label}</button>'
        )
    return "\n".join(buttons)
