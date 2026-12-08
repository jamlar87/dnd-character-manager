"""A budget for inline event handlers, so the cleanup stops sliding backwards.

Stage 5 of the front-end refactor took the templates from 539 inline handlers to
zero on every page except the map editor. What is left is the second half of the
same problem: handlers written into *markup strings* inside static/*.js — those
never show up in a template grep, and a CSP without 'unsafe-inline' silently
drops them all.

The two assertions differ on purpose:

  templates  → hard zero outside the map editor (map is explicitly out of scope
               for the refactor; its handlers are covered by the route's own work)
  static js  → a ratchet. The ceiling only ever goes down; when a file is
               migrated to data-action + the delegated dispatcher, lower the
               number in _JS_BUDGET.

If you add a screen and need a handler, use `data-action` / `data-call` — the
dispatcher in static/ui/events.js already covers click, change, input, submit and
keydown on any element.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Map editor: excluded by the refactor plan (static/vtt.js, static/grid.js,
# routes/maps.py, services/map_grid.py are off limits).
_MAP_TEMPLATES = {"map.html", "map_player.html", "_map_toolbar.html"}

_HANDLER_ATTR = re.compile(r"\son(click|change|input|submit|keydown|keyup|"
                           r"mouseover|mouseout|focus|blur|load|error)\s*=")

# Inside JS template literals the quote is often escaped, so allow `onclick=\"`.
_HANDLER_IN_JS = re.compile(r"\son(click|change|input|submit|keydown|keyup|"
                            r"mouseover|mouseout|focus|blur|load|error)\s*=\\?[\"']")

# Measured Dec 2026: 298 across 32 files, 262 after sheet/inventory-ui.js,
# 246 after sheet/status.js, 220 after sheet/levelup.js, 197 after
# sheet/features.js, 187 after the sheet/edit.js pickers, 159 after the sheet
# sub-modules, 147 after vtt.js, 124 after dm/loot.js + dm/combat.js, 96, 83,
# 70, 59, 50, 45, 36, 28, 17 and finally 2 as the dm/ and create/ modules moved
# to data-action tokens.
# The last 2 are prose, not code: an explanatory comment in dm/combat.js and one
# in dm_tools.js that quote the old `onclick="…"` form. Zero live handlers.
# Lower this as files migrate — nothing should ever need to raise it.
_JS_BUDGET = 2


def _template_hits():
    hits = {}
    for path in sorted((ROOT / "templates").rglob("*.html")):
        if path.name in _MAP_TEMPLATES:
            continue
        found = _HANDLER_ATTR.findall(path.read_text(errors="replace"))
        if found:
            hits[path.relative_to(ROOT)] = len(found)
    return hits


def _js_hits():
    hits = {}
    for path in sorted((ROOT / "static").rglob("*.js")):
        found = _HANDLER_IN_JS.findall(path.read_text(errors="replace"))
        if found:
            hits[path.relative_to(ROOT)] = len(found)
    return hits


def test_no_inline_handlers_in_templates_outside_the_map_editor():
    hits = _template_hits()
    assert not hits, (
        "inline handlers came back; use data-action/data-call with the dispatcher "
        f"in static/ui/events.js: {hits}"
    )


def test_js_markup_strings_stay_within_the_inline_handler_budget():
    hits = _js_hits()
    total = sum(hits.values())
    assert total <= _JS_BUDGET, (
        f"{total} inline handlers inside JS markup strings, budget {_JS_BUDGET}. "
        f"Worst files: {sorted(hits.items(), key=lambda kv: -kv[1])[:5]}"
    )


def test_portrait_tiles_are_fully_delegated():
    """The shared tile builders were migrated first; they must stay at zero."""
    js = (ROOT / "static" / "char-portrait.js").read_text()
    assert not _HANDLER_IN_JS.search(js), "char-portrait.js regrew an inline handler"
    # and the wiring that replaced them is still there
    assert "window.__cpTileWiring" in js
    assert "'error'" in js and ", true)" in js, "capture-phase error wiring is gone"
    assert "data-full" in js


_TAG = re.compile(r"<[a-zA-Z][^>]*>", re.S)


def test_no_element_carries_two_data_action_attributes():
    """HTML keeps only the first of duplicated attributes, so a second
    data-action silently never runs.

    This bit the drop zones: each carried data-action for dragover, dragleave
    and drop. The parser kept `handleDragOver` and dropped the other two, so
    drop never fired and dragleave never cleared the highlight. Use
    data-action-map / data-call-map (see static/ui/events.js) when one element
    answers several event types.
    """
    offenders = []
    for path in sorted((ROOT / "templates").rglob("*.html")):
        text = path.read_text(errors="replace")
        for match in _TAG.finditer(text):
            tag = match.group(0)
            # A single tag spanning a Jinja if/else legitimately holds one
            # data-action per branch — only one renders.
            if "{% if" in tag or "{%- if" in tag:
                continue
            for attr in ("data-action", "data-call"):
                count = len(re.findall(r"\b" + attr + r"\s*=", tag))
                if count > 1:
                    line = text.count("\n", 0, match.start()) + 1
                    offenders.append(f"{path.name}:{line} {attr} x{count}")
    assert not offenders, (
        "duplicate data-action/data-call on one element; the parser keeps only "
        "the first, so the rest never run — use data-action-map/data-call-map: "
        + "; ".join(offenders)
    )

