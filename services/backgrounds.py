"""Background grants — skills, tools, languages, equipment, feature.

One reader for ``data/manual_data/backgrounds.json`` that answers "what does this
background grant?" for two consumers: character creation (merges the grants into a
new row) and the wizard's info panel (``GET /api/backgrounds/{name}``).

Lookup order, most specific first:

1. the manual row for the exact name;
2. the manual row for its parent, for ``Base (Variant)`` rows that shipped with
   empty proficiency lists (Criminal (Myriad Operative), Sage (Cobalt Scholar)…);
3. the prose in ``BACKGROUND_INFO`` for the fourteen core PHB backgrounds, which
   have no manual row at all and would otherwise grant nothing.

Four legacy rows spell their skill list ``skills`` instead of
``skill_proficiencies``; both spellings are read here, so grant behaviour never
depends on the JSON being normalised first.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from services.loaders.files import _load_manual_json

__all__ = [
    "normalize_background_name",
    "background_row",
    "background_grants",
    "clear_background_index",
]

# "Two of your choice" is an instruction, not a language: it cannot be applied to
# a sheet without the player picking one, so it is not a grant.
_CHOICE_MARKERS = ("choice", "choose", "any ")

# Parents that live under a different name than the variant's parenthetical.
# PHB: "Variant Criminal: Spy" keeps the Criminal proficiencies.
_BASE_ALIASES = {"spy": "criminal"}

_SKILL_RE = re.compile(r"Skill Proficienc(?:y|ies):\s*([^.]*)", re.I)
_TOOL_RE = re.compile(r"Tool Proficienc(?:y|ies):\s*([^.]*)", re.I)
_LANG_RE = re.compile(r"Languages?:?\s*([^.]*)", re.I)
_EQUIP_RE = re.compile(r"Equipment:\s*([^.]*)", re.I)
_FEATURE_RE = re.compile(r"Feature:\s*([^.]*)", re.I)


def normalize_background_name(name: str) -> str:
    """NFC + casefold: lookups tolerate stray accents, case and whitespace."""
    return unicodedata.normalize("NFC", (name or "").strip()).casefold()


def _as_list(value) -> list[str]:
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return []


def _split_prose_list(raw: str) -> list[str]:
    """Split "Deception, Stealth" / "Insight and Religion" into entries."""
    raw = (raw or "").strip().rstrip(".").strip()
    if not raw:
        return []
    parts = [p.strip() for p in re.split(r",| and ", raw)]
    return [p for p in parts if p]


@lru_cache(maxsize=1)
def _index() -> dict[str, dict]:
    index: dict[str, dict] = {}
    for row in _load_manual_json("backgrounds.json") or []:
        key = normalize_background_name(row.get("name", ""))
        if key and key not in index:  # first row wins — duplicates are data bugs
            index[key] = row
    return index


def clear_background_index() -> None:
    _index.cache_clear()
    _core_prose.cache_clear()
    from services.loaders.files import clear_cache

    clear_cache()


def background_row(name: str) -> dict | None:
    """The manual-data row for ``name``, or None for core-only backgrounds."""
    return _index().get(normalize_background_name(name))


@lru_cache(maxsize=1)
def _core_prose() -> dict[str, str]:
    from core.constants import BACKGROUND_INFO

    return {normalize_background_name(k): v for k, v in BACKGROUND_INFO.items()}


def _empty(name: str) -> dict:
    return {
        "name": name,
        "found": False,
        "source": "",
        "description": "",
        "feature": {},
        "skills": [],
        "tools": [],
        "languages": [],
        "equipment": [],
    }


def _from_row(name: str, row: dict) -> dict:
    languages = [
        lang
        for lang in _as_list(row.get("languages"))
        if not any(marker in lang.lower() for marker in _CHOICE_MARKERS)
    ]
    feature = row.get("feature")
    return {
        "name": row.get("name", name),
        "found": True,
        "source": row.get("source", ""),
        "description": row.get("description", ""),
        "feature": feature if isinstance(feature, dict) else {},
        "skills": _as_list(row.get("skill_proficiencies") or row.get("skills")),
        "tools": _as_list(row.get("tool_proficiencies")),
        "languages": languages,
        "equipment": _as_list(row.get("equipment")),
    }


def _base_name(name: str) -> str | None:
    """Parent of a "Base (Variant)" background name, alias-resolved."""
    if "(" not in name:
        return None
    base = name.split("(")[0].strip()
    if not base:
        return None
    return _BASE_ALIASES.get(base.casefold(), base)


def _strip_clauses(prose: str) -> str:
    """Drop the proficiency/equipment/feature clauses the chip rows already show.

    ``BACKGROUND_INFO`` stores each core background as one blob —
    "You served in a temple. Skill Proficiencies: Insight, Religion. Languages: …"
    Feeding that whole blob into the panel repeats every chip in prose, so the
    description keeps only the flavour sentence.
    """
    out = prose
    for pattern in (_SKILL_RE, _TOOL_RE, _LANG_RE, _EQUIP_RE, _FEATURE_RE):
        out = pattern.sub("", out)
    out = re.sub(r"\s+([.,;])", r"\1", out)
    out = re.sub(r"\s{2,}", " ", out).strip(" .;,")
    if out and out[-1] not in ".!?":
        out += "."
    return out


_TOOL_CANON = {
    "thieves' tools": "Thieves' tools",
    "thieves tools": "Thieves' tools",
    "navigator's tools": "Navigator's tools",
    "navigators' tools": "Navigator's tools",
    "disguise kit": "Disguise kit",
    "forgery kit": "Forgery kit",
    "poisoner's kit": "Poisoner's kit",
    "one gaming set": "One type of gaming set",
    "one type of gaming set": "One type of gaming set",
    "land vehicles": "Vehicles (land)",
    "water vehicles": "Vehicles (water)",
}


def _canonical_tool(value: str) -> str:
    """Manual rows and ``BACKGROUND_INFO`` prose spell the same tool differently.

    The sheet shows these as chips beside class picks, so one casing has to win:
    whatever ``_TOOL_CANON`` says, else the source spelling.
    """
    key = re.sub(r"\s+", " ", (value or "").strip().casefold())
    return _TOOL_CANON.get(key, (value or "").strip())


def background_grants(name: str) -> dict:
    """Proficiencies a background grants, normalised for callers.

    ``languages`` excludes free-choice grants; ``skills``/``tools`` are the lists
    to merge into a character row. ``found`` says whether any source knew the
    background at all — the wizard panel 404s when it is False.
    """
    name = (name or "").strip()
    row = background_row(name)
    grants = _from_row(name, row) if row else _empty(name)

    if not grants["skills"] and not grants["tools"]:
        base = _base_name(name)
        if base:
            parent = background_grants(base)
            if parent["found"]:
                for key in ("skills", "tools", "languages", "equipment"):
                    for value in parent[key]:
                        if value not in grants[key]:
                            grants[key].append(value)
                grants["found"] = True

    if not grants["skills"] and not grants["tools"]:
        prose = _core_prose().get(normalize_background_name(name))
        if prose:
            for key, pattern in (
                ("skills", _SKILL_RE),
                ("tools", _TOOL_RE),
                ("languages", _LANG_RE),
                ("equipment", _EQUIP_RE),
            ):
                match = pattern.search(prose)
                if not match:
                    continue
                for value in _split_prose_list(match.group(1)):
                    if key == "languages" and any(
                        marker in value.lower() for marker in _CHOICE_MARKERS
                    ):
                        continue
                    if value not in grants[key]:
                        grants[key].append(value)
            feature_match = _FEATURE_RE.search(prose)
            if feature_match and not grants["feature"]:
                grants["feature"] = {"name": feature_match.group(1).strip(), "description": ""}
            grants["found"] = True
            grants["description"] = grants["description"] or _strip_clauses(prose)

    grants["tools"] = [_canonical_tool(tool) for tool in grants["tools"]]
    return grants
