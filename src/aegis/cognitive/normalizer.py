"""Arabic text normalisation for intent parsing (spec §7.14).

The operator writes Egyptian colloquial Arabic with arbitrary diacritics,
tatweel, alef/ya/ta-marbuta variants and Arabic-Indic digits.  The intent
parser compares that text against a small gazetteer, so the comparison must
not depend on those orthographic choices.

``normalize_arabic`` is deliberately lossy and deterministic:

- removes harakat, Quranic annotation marks and tatweel (U+0640);
- folds ``أ إ آ ٱ`` to bare alef, ``ى`` to ``ي`` and ``ة`` to ``ه``;
- converts Arabic-Indic (٠-٩) and Persian (۰-۹) digits to ASCII;
- removes zero-width and bidi control characters;
- collapses whitespace and trims the result.

It never transliterates, never lower-cases Arabic (there is no case) and
never changes the order of words, so the original sentence can still be
stored verbatim in the plan and the report.
"""

from __future__ import annotations

import re

__all__ = [
    "ARABIC_INDIC_DIGITS",
    "PERSIAN_DIGITS",
    "normalize_arabic",
    "normalize_digits",
    "strip_diacritics",
]

_DIACRITICS = re.compile(
    r"[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640]"
)
"""Harakat, Quranic marks and tatweel — all removed before matching."""

_INVISIBLE = re.compile(
    "[\u00ad\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]"
)
"""Soft hyphen, bidi marks and zero-width characters."""

_WHITESPACE = re.compile(r"\s+")

ARABIC_INDIC_DIGITS = "٠١٢٣٤٥٦٧٨٩"
PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
_ASCII_DIGITS = "0123456789"

_DIGITS = str.maketrans(
    ARABIC_INDIC_DIGITS + PERSIAN_DIGITS,
    _ASCII_DIGITS + _ASCII_DIGITS,
)

_ALEF = str.maketrans(
    {
        "\u0623": "\u0627",  # أ -> ا
        "\u0625": "\u0627",  # إ -> ا
        "\u0622": "\u0627",  # آ -> ا
        "\u0671": "\u0627",  # ٱ -> ا
        "\u0649": "\u064a",  # ى -> ي
        "\u0629": "\u0647",  # ة -> ه
    }
)


def strip_diacritics(text: str) -> str:
    """Remove harakat, Quranic marks, tatweel and invisible controls."""
    return _INVISIBLE.sub("", _DIACRITICS.sub("", text))


def normalize_digits(text: str) -> str:
    """Convert Arabic-Indic and Persian digits to ASCII digits."""
    return text.translate(_DIGITS)


def normalize_arabic(text: str) -> str:
    """Fold Arabic text into the canonical form used by every provider."""
    cleaned = strip_diacritics(text)
    cleaned = cleaned.translate(_ALEF)
    cleaned = normalize_digits(cleaned)
    return _WHITESPACE.sub(" ", cleaned).strip()
