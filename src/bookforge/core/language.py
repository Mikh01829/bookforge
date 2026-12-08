"""Idiomas: lista para la interfaz y detección sencilla a partir del texto.

La detección cuenta palabras muy frecuentes («de», «the», «und»...) de cada
idioma. Las que solo existen en un idioma pesan más. Con unos cientos de
palabras de muestra acierta en los idiomas europeos más comunes, que es lo que
se necesita para rellenar el metadato de idioma y elegir el idioma del OCR.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from bookforge.i18n import _


@dataclass(frozen=True)
class Language:
    code: str  # ISO 639-1
    name: str


def available_languages() -> tuple[Language, ...]:
    """Idiomas que ofrece la interfaz (además de «Sin especificar»)."""
    return (
        Language("es", _("Español")),
        Language("en", _("Inglés")),
        Language("fr", _("Francés")),
        Language("de", _("Alemán")),
        Language("it", _("Italiano")),
        Language("pt", _("Portugués")),
        Language("ca", _("Catalán")),
        Language("gl", _("Gallego")),
        Language("eu", _("Euskera")),
        Language("nl", _("Neerlandés")),
        Language("la", _("Latín")),
        Language("ru", _("Ruso")),
        Language("pl", _("Polaco")),
        Language("zh", _("Chino")),
        Language("ja", _("Japonés")),
    )


def language_name(code: str | None) -> str:
    """Nombre legible de un código de idioma."""
    for language in available_languages():
        if language.code == code:
            return language.name
    return code or _("Sin especificar")


def _word_set(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Palabras frecuentes (artículos, preposiciones...) de cada idioma.
_STOPWORDS: dict[str, frozenset[str]] = {
    "es": _word_set(
        "el la de que y en los las del se por con una un para es no su sus al lo como más "
        "pero le ya fue este esta ha porque entre cuando muy sin sobre también hasta hay "
        "donde desde todo nos durante ellos él era eso esto qué mucho"
    ),
    "pt": _word_set(
        "o a de que e do da em um uma para é com não os as no na se por mais dos das como mas "
        "foi ao ele ela tem à seu sua ou ser quando muito há nos já está eu também só pelo "
        "pela até isso entre depois sem mesmo aos ter seus quem nas me esse eles você essa "
        "num nem meu às minha foram isto este era"
    ),
    "ca": _word_set(
        "el la de que i a en els les del es per amb un una no al com més però seu seva va ha "
        "és són dels aquest aquesta molt també quan on hi ho pel fins sobre entre jo ell ella "
        "tot tots perquè ens li sense nosaltres han"
    ),
    "it": _word_set(
        "il di che e la a per un in è non una del le si con i da della lo come ma gli al più "
        "dei nel sono anche ha questo alla se delle o era nella sua suo mi quando molto dopo "
        "ci loro essere fatto così perché tutto degli nei sul già"
    ),
    "fr": _word_set(
        "le de la et les des en un du une que est pour qui dans a par plus pas au sur ne se "
        "ce il sont aux avec son sa ses mais comme on ou nous elle leur été cette fait était "
        "tout lui je vous aussi être très ils cela"
    ),
    "en": _word_set(
        "the of and to a in is that it was for on as with he be at by this had not are but "
        "from or have an they which one you were her all she there would their we him been "
        "has when who will more no if out so what his"
    ),
    "de": _word_set(
        "der die und in den von zu das mit sich des auf für ist im dem nicht ein eine als "
        "auch es an werden aus er hat dass sie nach wird bei einer um am sind noch wie einem "
        "über einen so zum war haben nur oder aber vor zur bis mehr durch man ich wenn"
    ),
    "nl": _word_set(
        "de en van het een in is dat op te zijn met voor niet aan er om ook als bij maar of "
        "door naar dan nog wordt uit werd tot worden deze die zich hij ze wat was al geen kan "
        "meer over hun we ik je"
    ),
}

# Palabra → idiomas en los que es frecuente.
_WORD_LANGUAGES: dict[str, tuple[str, ...]] = {}
for _code, _words in _STOPWORDS.items():
    for _word in _words:
        _WORD_LANGUAGES[_word] = (*_WORD_LANGUAGES.get(_word, ()), _code)

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_UNIQUE_WEIGHT = 3  # peso de una palabra que solo es frecuente en un idioma


def detect_language(text: str, *, min_words: int = 30) -> str | None:
    """Código ISO 639-1 del idioma predominante de ``text`` o ``None`` si no está claro."""
    words = _WORD_RE.findall(text.lower())
    if len(words) < min_words:
        return None
    scores: Counter[str] = Counter()
    for word in words:
        languages = _WORD_LANGUAGES.get(word)
        if not languages:
            continue
        weight = _UNIQUE_WEIGHT if len(languages) == 1 else 1
        for code in languages:
            scores[code] += weight
    if not scores:
        return None
    ranking = scores.most_common(2)
    best_code, best_score = ranking[0]
    runner_up = ranking[1][1] if len(ranking) > 1 else 0
    # Debe haber suficientes palabras frecuentes y una ventaja clara.
    if best_score < 0.08 * len(words) or best_score < 1.2 * runner_up:
        return None
    return best_code
