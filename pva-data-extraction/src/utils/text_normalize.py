"""Normalize extracted document text before rule-based matching.

PDF/OCR text carries typographic variants that defeat plain regular expressions:
    Truvada®  Biktarvy™  Viread¹  GS‑7977 (non-breaking hyphen)  Gilead’s  ﬁxed (ligature)
    ＴＤＦ (full-width)  "Bik\u00adtarvy" (soft hyphen)  "Viet\u00a0Nam" (no-break space)

normalize_text() maps them to plain forms so every pattern (products, countries, dates, versions,
protocols, titles) matches regardless of these variants. Letter case is handled by the patterns
themselves (case-insensitive, except deliberately case-sensitive short abbreviations). The function
is idempotent and keeps line breaks, so it can be applied more than once.
"""

import re
import unicodedata

# Trademark-type symbols are removed ("Truvada®" -> "Truvada").
_SYMBOLS = dict.fromkeys(map(ord, "®™℠©℗"), None)
# Footnote markers: superscript/subscript characters become a space so "Viread¹" stays a whole word
# (NFKC would otherwise turn it into "Viread1").
_SCRIPTS = "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ª º"
_SCRIPT_TABLE = {ord(c): " " for c in _SCRIPTS if c != " "}
# Invisible characters are removed; they split words ("Bik\u00adtarvy").
_INVISIBLE = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff\u180e"), None)
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe58\ufe63\uff0d"), "-")
_QUOTES = {**dict.fromkeys(map(ord, "\u2018\u2019\u201a\u201b\u2032\u00b4\u0060"), "'"),
           **dict.fromkeys(map(ord, "\u201c\u201d\u201e\u201f\u2033\u00ab\u00bb"), '"')}
_SPACES = re.compile(r"[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]+")


def normalize_text(text):
    if not text:
        return text or ""
    text = text.translate(_SYMBOLS).translate(_SCRIPT_TABLE).translate(_INVISIBLE)
    # NFKC: ligatures (ﬁ -> fi), full-width letters/digits (ＴＤＦ -> TDF), compatibility forms.
    # Accented letters (Côte, São Tomé) are kept.
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(_DASHES).translate(_QUOTES)
    text = _SPACES.sub(" ", text)
    return text
