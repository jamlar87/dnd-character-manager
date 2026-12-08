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

# Measured Dec 2026: 298 across 32 files. Lower this as files migrate.
_JS_BUDGET = 298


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
