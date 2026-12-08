"""Tests: background proficiency grants.

Three data shapes have to keep working together:

* manual rows that carry their own proficiency lists;
* ``Base (Variant)`` rows that shipped with empty lists and inherit the parent's;
* the fourteen core PHB backgrounds, which have no manual row and are read from
  the ``BACKGROUND_INFO`` prose instead.
"""

import json
import unicodedata
from pathlib import Path

import pytest

from services.backgrounds import background_grants, background_row

MANUAL = Path(__file__).parent.parent / "data" / "manual_data" / "backgrounds.json"
ROWS = json.loads(MANUAL.read_text(encoding="utf-8"))

PHB_SKILLS = {
    "Acrobatics", "Animal Handling", "Arcana", "Athletics", "Deception", "History",
    "Insight", "Intimidation", "Investigation", "Medicine", "Nature", "Perception",
    "Performance", "Persuasion", "Religion", "Sleight of Hand", "Stealth", "Survival",
}

CORE_BACKGROUNDS = [
    "Acolyte", "Charlatan", "Criminal", "Entertainer", "Folk Hero", "Guild Artisan",
    "Hermit", "Noble", "Outlander", "Sage", "Sailor", "Soldier", "Urchin",
]

# Real backgrounds that grant no skills in this dataset (feature-only entries).
NO_SKILL_ALLOWED = {
    "Orzhov Syndicate",           # ingestion stripped proficiencies; needs manual audit
    "Cult of the Dragon Infiltrator", "Dragon Scholar", "Cultural Chameleon",
    "World-Weary (Elves Only)", "Changeling",
}

JUNK_NAME_MARKERS = ("Guild Spells", "Optional Feature:", "Template")


def _norm(name: str) -> str:
    return unicodedata.normalize("NFC", name.strip()).casefold()


class TestManualRows:
    """backgrounds.json must stay free of ingestion debris."""

    def test_names_are_ascii(self):
        bad = [r["name"] for r in ROWS if any(ord(c) > 127 for c in r["name"])]
        assert not bad, f"non-ASCII background names (homoglyph stubs): {bad}"

    def test_no_duplicate_names(self):
        seen, dupes = set(), []
        for row in ROWS:
            key = _norm(row["name"])
            if key in seen:
                dupes.append(row["name"])
            seen.add(key)
        assert not dupes, f"duplicate background rows: {dupes}"

    def test_no_junk_rows(self):
        junk = [r["name"] for r in ROWS if any(m in r["name"] for m in JUNK_NAME_MARKERS)]
        assert not junk, f"non-background rows in backgrounds.json: {junk}"

    def test_rows_carry_a_feature(self):
        for row in ROWS:
            feature = row.get("feature")
            assert isinstance(feature, dict) and feature.get("name"), \
                f"background {row['name']!r} has no feature name"

    def test_rows_share_one_key_set(self):
        # Ingestion used to emit two shapes: canonical `skill_proficiencies` rows and
        # legacy `skills` rows missing equipment/languages. Downstream code tolerates
        # both, but the data file must not drift back into two schemas.
        canonical = {
            "name", "skill_proficiencies", "tool_proficiencies", "languages",
            "equipment", "feature", "description", "source",
        }
        odd = [sorted(set(r) ^ canonical - {"_source_manual"}) for r in ROWS
               if set(r) - {"_source_manual"} != canonical]
        assert not odd, f"rows with a non-canonical key set: {odd[:3]}"

    def test_proficiency_fields_are_string_lists(self):
        for row in ROWS:
            for key in ("skill_proficiencies", "tool_proficiencies", "languages", "equipment"):
                value = row.get(key)
                assert isinstance(value, list), f"{row['name']}.{key} is {type(value).__name__}"
                assert all(isinstance(v, str) and v.strip() for v in value), \
                    f"{row['name']}.{key} has a blank entry: {value}"

    def test_no_row_shadows_a_core_background(self):
        # A row named exactly "Sailor" wins the lookup over the PHB prose, so the
        # Sharn imports had to be renamed "Sailor (Sharn)"; a bare duplicate is a bug.
        clashes = sorted(r["name"] for r in ROWS if r["name"] in CORE_BACKGROUNDS)
        assert not clashes, f"manual rows shadowing core backgrounds: {clashes}"

    def test_feature_is_named_after_a_feature_not_the_background(self):
        lazy = [
            row["name"] for row in ROWS
            if (row.get("feature") or {}).get("name", "").strip().casefold()
            in {row["name"].casefold(), f"{row['name'].casefold()} background", "sharn ties"}
        ]
        assert not lazy, f"placeholder feature names: {lazy}"

    def test_core_description_omits_proficiency_clauses(self):
        # The chips already list proficiencies; the prose must not repeat them.
        for name in CORE_BACKGROUNDS:
            desc = background_grants(name)["description"]
            assert "proficienc" not in desc.lower(), f"{name} description repeats proficiencies"
            assert desc.strip(), f"{name} has no flavour text left"

    def test_every_row_supplies_skills_or_is_documented(self):
        # Variant rows are legitimately empty: they inherit from their parent row,
        # so the check is on resolved grants, not on the raw JSON list.
        gaps = [
            r["name"] for r in ROWS
            if not background_grants(r["name"])["skills"]
            and r["name"] not in NO_SKILL_ALLOWED
        ]
        assert not gaps, f"background rows without skill data: {gaps}"


class TestGrants:
    """background_grants resolves manual rows, variants and core prose."""

    def test_manual_row_grants(self):
        grants = background_grants("Soldier (Sharn)")
        assert grants["found"] is True
        assert grants["skills"] == ["Athletics", "Intimidation"]
        assert any("gaming set" in tool.lower() for tool in grants["tools"]), grants["tools"]

    def test_legacy_skills_key_is_read(self):
        # Clasp Agent spells its skills "skills" instead of "skill_proficiencies".
        assert background_grants("Clasp Agent")["skills"] == ["Deception", "Stealth"]

    @pytest.mark.parametrize("name,parent", [
        ("Criminal (Myriad Operative)", "Criminal"),
        ("Sailor (Revelry Pirate)", "Sailor"),
        ("Sage (Cobalt Scholar)", "Sage"),
    ])
    def test_variants_inherit_parent_grants(self, name, parent):
        variant, base = background_grants(name), background_grants(parent)
        assert variant["skills"], f"{name} inherited nothing"
        for key in ("skills", "tools"):
            assert set(variant[key]) == set(base[key]), \
                f"{name} {key} {variant[key]} != {parent} {base[key]}"

    def test_spy_alias_maps_to_criminal(self):
        spy, criminal = background_grants("Spy (Augen Trust)"), background_grants("Criminal")
        assert spy["skills"] == criminal["skills"]
        assert spy["tools"] == criminal["tools"]

    @pytest.mark.parametrize("name", CORE_BACKGROUNDS)
    def test_core_prose_grants_parsed(self, name):
        grants = background_grants(name)
        assert grants["found"] is True
        assert len(grants["skills"]) >= 2, f"{name} prose yielded {grants['skills']}"
        assert set(grants["skills"]) <= PHB_SKILLS

    def test_free_choice_languages_are_not_grants(self):
        for row in ROWS:
            for lang in background_grants(row["name"])["languages"]:
                assert "choice" not in lang.lower(), \
                    f"{row['name']} leaked a choice grant: {lang}"

    def test_unknown_background_is_not_found(self):
        grants = background_grants("Definitely Not A Background")
        assert grants["found"] is False
        assert grants["skills"] == [] and grants["tools"] == []

    def test_row_lookup_is_case_and_whitespace_tolerant(self):
        row = background_row("  soldier (sharn) ")
        assert row is not None and row["name"] == "Soldier (Sharn)"
