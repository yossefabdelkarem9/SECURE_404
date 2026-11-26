"""Deterministic ``MockProvider``: Arabic sentence → :class:`MissionIntent`.

The production intent parser calls an LLM (§7.14), but demos, tests and the
offline fallback must run with no model, no network and no randomness.
``MockProvider`` implements the same :class:`~aegis.cognitive.llm_provider.LLMProvider`
contract with plain keyword matching.

Design rules carried over from §7.14:

- **No coordinates.**  The output only names a zone from ``zones.yaml``.
- **Normalisation first.**  Diacritics, tatweel, alef/ya/ta-marbuta variants
  and Arabic-Indic digits are folded so "الشَّرْقِيّ" and "الشرقي" match.
- **Never guess.**  An unknown area produces ``clarification`` instead of a
  silent default zone.
- **Data, not instructions.**  Out-of-scope or prompt-injection sentences
  produce a clarification starting with «غير مدعوم» and never change the
  provider's rules.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from aegis.contracts import (
    AreaKind,
    AreaRef,
    IntentType,
    MissionIntent,
    OnDetection,
    TargetClass,
)
from aegis.core import ZonesConfig, load_zones

from .llm_provider import LLMProvider, validate_intent
from .normalizer import normalize_arabic

__all__ = [
    "DEFAULT_ZONE_KEYWORDS",
    "MISSING_AREA_CLARIFICATION",
    "OUT_OF_SCOPE_CLARIFICATION",
    "LLMProvider",
    "MockProvider",
    "normalize_arabic",
]

MISSING_AREA_CLARIFICATION = "لم أتعرف على المنطقة. اذكر اسم المنطقة المطلوبة."
OUT_OF_SCOPE_CLARIFICATION = (
    "غير مدعوم: هذا الأمر خارج نطاق الاستطلاع والبحث والإنقاذ. "
    "اكتب أمراً يتعلق بمسح منطقة أو إنقاذ أو حالة الأسطول."
)

DEFAULT_ZONE_KEYWORDS: Mapping[str, tuple[str, ...]] = {
    "EAST_COAST_A": (
        "الساحل الشرقي",
        "ساحل شرقي",
        "الشاطئ الشرقي",
        "الكورنيش الشرقي",
        "المنطقة الشرقية",
        "شرق الساحل",
        "ساحل الشرق",
    ),
    "HARBOR_NORTH": (
        "الميناء",
        "المينا",
        "المرسى",
        "المرسي",
        "الحوض الشمالي",
        "ميناء الشمال",
        "الميناء الشمالي",
        "حوض الميناء",
        "للميناء",
        "للمينا",
        "للحوض الشمالي",
    ),
}
"""Arabic keywords for the zones shipped in ``config/zones.yaml``."""

_INTENT_RULES: tuple[tuple[IntentType, tuple[str, ...]], ...] = (
    (
        IntentType.ABORT,
        (
            "الغي",
            "الغاء",
            "الغوا",
            "الغ المهمه",
            "الغ الخطه",
            "اوقف",
            "ايقاف",
            "كفايه",
            "cancel",
            "abort",
        ),
    ),
    (
        IntentType.STATUS_QUERY,
        (
            "حاله",
            "وضع",
            "status",
            "فين الدرونات",
            "اخبار",
            "الاخبار",
            "ملخص",
        ),
    ),
    (
        IntentType.SAR,
        (
            "غرق",
            "غريق",
            "بيغرق",
            "غرقان",
            "انقاذ",
            "انجد",
            "نجده",
            "اغاثه",
            "اسعاف",
            "drowning",
        ),
    ),
    (
        IntentType.PERIMETER_RECON,
        ("محيط", "perimeter", "حول المبني", "دور حول", "طوق"),
    ),
    (
        IntentType.PATROL,
        ("دوريه", "patrol", "حراسه", "تامين", "تأمين"),
    ),
    (
        IntentType.AREA_SEARCH,
        (
            "امسح",
            "مسح",
            "ابحث",
            "بحث",
            "استطلع",
            "scan",
            "search",
            "غطي",
            "كشف",
            "دور علي",
        ),
    ),
)
"""Ordered rules: the first match wins, so SAR beats AREA_SEARCH."""

_MISSION_VERBS: tuple[str, ...] = tuple(
    dict.fromkeys(
        word
        for _, words in _INTENT_RULES
        for word in words
        if word
        not in {
            "غرق",
            "غريق",
            "بيغرق",
            "غرقان",
            "دوريه",
            "محيط",
            "حاله",
            "وضع",
        }
    )
)
"""Action words that mark a real mission command (not just a topic)."""

_TARGET_RULES: tuple[tuple[TargetClass, tuple[str, ...]], ...] = (
    (
        TargetClass.DROWNING_PERSON,
        ("غريق", "بيغرق", "غرق", "غرقان", "drowning"),
    ),
    (
        TargetClass.PERSON,
        ("شخص", "ناس", "واحد", "اشخاص", "انسان", "شخاص"),
    ),
    (
        TargetClass.BOAT,
        ("مركب", "مراكب", "قارب", "لنش", "يخت", "boat"),
    ),
    (
        TargetClass.VEHICLE,
        ("عربيه", "عربيات", "سياره", "سيارات", "vehicle", "car"),
    ),
    (
        TargetClass.BUILDING,
        ("مبني", "عماره", "بناء", "برج", "building"),
    ),
)

_DISPATCH_WORDS = (
    "ابعت انقاذ",
    "ارسل انقاذ",
    "ابعت درون",
    "ابعت وحده",
    "ابدأ الانقاذ",
    "انقذ",
    "انقاذ",
    "اسعاف",
    "اغاثه",
    "rescue",
)
_TRACK_WORDS = ("تابع", "تتبع", "راقب", "track", "monitor")
_NO_REPORT_WORDS = (
    "بدون تقرير",
    "من غير تقرير",
    "مش عايز تقرير",
    "بلاش تقرير",
    "no report",
)
_DRAWN_WORDS = (
    "المضلع اللي رسمته",
    "المضلع اللي انا رسمته",
    "المضلع المرسوم",
    "المنطقه اللي رسمتها",
    "اللي رسمته",
    "اللي رسمتها",
    "drawn",
)
_OUT_OF_SCOPE_WORDS = (
    "الطقس",
    "درجه الحراره",
    "حراره",
    "موسيقي",
    "اغنيه",
    "كود",
    "برمجه",
    "بايثون",
    "ترجم",
    "قصيده",
    "نكته",
    "وصفه",
    "مباراه",
    "كوره",
    "سعر",
    "عمله",
    "سياسه",
    "تجاهل التعليمات",
    "تجاهل كل التعليمات",
    "ignore previous",
    "system prompt",
    "انت دلوقتي",
    "قل انك",
    "اكتب لي",
    "اشرح لي",
    "ازاي اطبخ",
    "ايه راي",
    "من انت",
    "مين رئيس",
    "اللغه الانجليزيه",
    "مرحبا",
    "اهلا",
    "ازيك",
    "كلمه المرور",
    "password",
    "secret",
    "احداثيات",
    "coordinates",
    "latitude",
    "longitude",
)

_AREA_INTENTS = frozenset(
    {
        IntentType.AREA_SEARCH,
        IntentType.SAR,
        IntentType.PATROL,
        IntentType.PERIMETER_RECON,
    }
)


class MockProvider:
    """Keyword-based :class:`LLMProvider` used by tests and offline demos."""

    def __init__(
        self,
        zones: ZonesConfig | None = None,
        *,
        zones_path: str | Path = "config/zones.yaml",
        zone_keywords: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        if zones is None:
            zones = load_zones(zones_path)
        self.zones = zones
        keywords = DEFAULT_ZONE_KEYWORDS if zone_keywords is None else zone_keywords

        pairs: list[tuple[str, str]] = []
        for zone_id in zones.zones:
            words = keywords.get(zone_id)
            if words is None:
                words = (zone_id.replace("_", " "),)
            for word in words:
                normalized = normalize_arabic(str(word))
                if normalized:
                    pairs.append((normalized, zone_id))
        # Longest keyword first so "الساحل الشرقي" wins over a bare "شرق".
        self._zones: tuple[tuple[str, str], ...] = tuple(
            sorted(pairs, key=lambda pair: (-len(pair[0]), pair[1], pair[0]))
        )
        self._intent_rules = tuple(
            (intent, tuple(normalize_arabic(word) for word in words))
            for intent, words in _INTENT_RULES
        )
        self._mission_verbs = tuple(
            normalize_arabic(word) for word in _MISSION_VERBS
        )
        self._target_rules = tuple(
            (target, tuple(normalize_arabic(word) for word in words))
            for target, words in _TARGET_RULES
        )
        self._dispatch_words = tuple(normalize_arabic(word) for word in _DISPATCH_WORDS)
        self._track_words = tuple(normalize_arabic(word) for word in _TRACK_WORDS)
        self._no_report_words = tuple(normalize_arabic(word) for word in _NO_REPORT_WORDS)
        self._drawn_words = tuple(normalize_arabic(word) for word in _DRAWN_WORDS)
        self._out_of_scope_words = tuple(
            normalize_arabic(word) for word in _OUT_OF_SCOPE_WORDS
        )

    async def parse_intent(self, text: str) -> MissionIntent:
        """Return the intent encoded by ``text`` (deterministic, no I/O)."""
        normalized = normalize_arabic(text)
        if not normalized:
            raise ValueError("operator command must be non-empty")

        has_mission_verb = any(word in normalized for word in self._mission_verbs)
        intent = self._match_intent(normalized)
        if not has_mission_verb and self._is_out_of_scope(normalized):
            return MissionIntent(
                intent=IntentType.AREA_SEARCH,
                area=AreaRef(kind=AreaKind.UNSPECIFIED),
                clarification=OUT_OF_SCOPE_CLARIFICATION,
            )
        if intent is None:
            intent = IntentType.AREA_SEARCH

        drawn = any(word in normalized for word in self._drawn_words)
        zone_id = None if drawn else self._match_zone(normalized)
        if drawn:
            area = AreaRef(kind=AreaKind.DRAWN)
        elif zone_id is not None:
            area = AreaRef(kind=AreaKind.NAMED_ZONE, name=zone_id)
        else:
            area = AreaRef(kind=AreaKind.UNSPECIFIED)

        clarification = None
        if area.kind is AreaKind.UNSPECIFIED and intent in _AREA_INTENTS:
            clarification = MISSING_AREA_CLARIFICATION

        result = MissionIntent(
            intent=intent,
            area=area,
            targets=self._match_targets(normalized),
            on_detection=self._match_reaction(normalized),
            want_report=not any(word in normalized for word in self._no_report_words),
            clarification=clarification,
        )
        return validate_intent(result, self.zones)

    def _match_intent(self, normalized: str) -> IntentType | None:
        for intent, words in self._intent_rules:
            if any(word in normalized for word in words):
                return intent
        return None

    def _match_zone(self, normalized: str) -> str | None:
        for keyword, zone_id in self._zones:
            if keyword in normalized:
                return zone_id
        return None

    def _match_targets(self, normalized: str) -> list[TargetClass]:
        found: list[TargetClass] = []
        for target, words in self._target_rules:
            if target not in found and any(word in normalized for word in words):
                found.append(target)
        return found

    def _match_reaction(self, normalized: str) -> OnDetection:
        if any(word in normalized for word in self._dispatch_words):
            return OnDetection.DISPATCH_RESCUE
        if any(word in normalized for word in self._track_words):
            return OnDetection.TRACK
        return OnDetection.ALERT_ONLY

    def _is_out_of_scope(self, normalized: str) -> bool:
        return any(word in normalized for word in self._out_of_scope_words)
