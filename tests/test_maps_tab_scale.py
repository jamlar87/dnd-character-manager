"""The Maps tab has to survive a corpus-sized library: 689 maps must not become 689 DOM rows.

The list is the one screen in the app that grows without bound (the manual ingest took it from 1 map
to 689), so these lock in what keeps it usable: a slim payload, collapsed groups, and a filter.
"""
from __future__ import annotations

import pathlib
import re

from js_bundle import read_js

APP = pathlib.Path(__file__).resolve().parent.parent


def test_the_list_payload_leaves_the_canvas_state_behind(client, seeded_db, auth_headers):
    """`SELECT m.*` shipped fog, draw_data and the player key for every map: state the list never
    reads, 323 KB of it at 689 maps, on every tab switch."""
    for i in range(3):
        client.post("/api/dm/map/create", json={"name": f"Map {i}", "grid_size": 100},
                    headers=auth_headers)
    body = client.get("/api/dm/maps", headers=auth_headers).json()
    assert body["count"] >= 3
    row = body["maps"][0]
    for blob in ("fog", "draw_data", "notes", "player_key", "camera"):
        assert blob not in row, f"the list should not carry {blob}"
    for needed in ("id", "name", "grid_type", "grid_size", "source_manual", "source_page",
                   "image_path", "token_count", "scene_count"):
        assert needed in row, f"the list needs {needed}"


def test_the_list_still_reports_token_and_scene_counts(client, seeded_db, auth_headers):
    """Slimming the SELECT must not drop the counts the cards show."""
    mid = client.post("/api/dm/map/create", json={"name": "Counted"}, headers=auth_headers).json()["id"]
    body = client.get("/api/dm/maps", headers=auth_headers).json()
    mine = [m for m in body["maps"] if m["id"] == mid][0]
    assert mine["token_count"] == 0 and mine["scene_count"] == 0


def test_the_tab_renders_collapsed_groups_rather_than_every_row():
    js = read_js("dm_tools.js")
    assert "function renderMapList(" in js
    assert "_openBooks" in js, "sections must be collapsed by default, not all open"
    assert "function filterMaps(" in js, "689 maps need a filter"
    assert re.search(r"_openBooks\.has\(book\)", js)
    # the row markup may only be emitted inside an open section
    body = js.split("function renderMapList(")[1].split("\nasync function renderMaps")[0]
    assert "items.map(mapRow)" in body
    assert "${open ?" in body or "${open ?" in body, "rows must be conditional on the section being open"


def test_showing_the_maps_tab_is_what_loads_it():
    """Reported: "I get a hung 'loading Maps...' when loading directly into the maps tab, but if i
    click into another tab and back it load correctly."

    The fetch lived in the tab's click handler, so the restore-last-tab path on page load activated
    the tab — showing its static "Loading maps…" placeholder — without ever fetching. Clicking away
    and back fired the handler, which is why that worked. Loading now belongs to activateTab, so every
    path in (restore, click, anything later) behaves the same.
    """
    js = read_js("dm_tools.js")
    activate = js.split("function activateTab(")[1].split("\n}")[0]
    assert "if (tabName === 'maps') renderMaps();" in activate, (
        "showing the maps tab must load it, not only clicking it")
    click = js.split("tab.addEventListener('click'")[1].split("});")[0]
    assert "renderMaps()" not in click, (
        "the click path must not be the only place that loads the tab")
    # and the restore must not run inline: it sits above state declared with `let` further down, and
    # an async loader that throws on that reference fails silently — no error, no fallback, just the
    # placeholder. `renderMaps` reads _mapsCache on its first line.
    restore = js.split("// Restore last active tab on page load")[1].split("}, 0);")[0]
    assert "setTimeout(" in restore, "the restore must be deferred past the script's own evaluation"
    assert js.index("setTimeout(function() {") > 0
    assert js.index("let _mapsCache") > js.index("// Restore last active tab on page load"), (
        "if _mapsCache ever moves above the restore, this test should be revisited")


def test_the_book_group_handler_does_not_embed_escaped_text():
    """Reported: the Wildemount group would not expand.

    Its heading was `onclick="toggleMapBook(this, '${dmEsc(book).replace(/'/g, "\\'")}')"`. dmEsc turns
    an apostrophe into &#39;, which leaves no literal apostrophe for the .replace() to find — so the
    guard was unreachable, the browser decoded &#39; back inside the attribute, and the handler arrived
    as `toggleMapBook(this, 'Explorer's Guide to Wildemount')`: a syntax error, so the click did
    nothing. Any group whose name contains an apostrophe was dead, which is why Netherdeep opened and
    Wildemount (and the Dungeon Master's Guide) did not.

    Handlers now pass an index into the rendered order, so no name is ever quoted into JS.
    """
    js = read_js("dm_tools.js")
    offenders = [ln.strip()[:90] for ln in js.splitlines()
                 if 'onclick="' in ln and "dmEsc(" in ln and "'${" in ln]
    assert not offenders, f"escaped text interpolated into an inline handler: {offenders}"
    # CSP: no inline handler survives, so the heading carries the index in a
    # data attribute and ui/events.js hands it to toggleMapBook().
    assert 'data-action="toggleMapBook"' in js, "the group heading must be wired to toggleMapBook"
    assert 'data-call=\'{"a":[{"d":"bi","int":true}]}\'' in js, "the heading must pass an index"
    assert 'onclick="toggleMapBook' not in js, "inline handler came back"
    assert "const book = _bookOrder[index];" in js, "the index must resolve to the book name"
    assert "_bookOrder = ordered.map(([book]) => book);" in js


def test_deleting_a_map_does_not_quote_its_name_into_the_handler():
    """Same defect one step away: a map named "The King's Road" would break its own delete button."""
    js = read_js("dm_tools.js")
    # CSP: wired through data-action, id carried in a data attribute.
    assert 'data-action="deleteMap"' in js
    assert 'data-call=\'{"a":[{"d":"map-id","int":true}]}\'' in js, "the id must ride in a data attribute"
    assert 'onclick="deleteMap(' not in js, "inline handler came back"
    assert "async function deleteMap(id) {" in js
    assert "(_mapsCache || []).find(x => x.id === id)" in js


def test_the_source_link_is_visible_and_its_absence_is_stated():
    """Rendered at `var(--text-muted)` and 0.72rem — the same grey as the metadata beside it — the
    source link was invisible: reported as "I don't see the source links on the map tab". It gets the
    theme's link colour, an underline, and its own line, and a map with no recorded source says so
    rather than showing nothing."""
    js = read_js("dm_tools.js")
    row = js.split("function mapRow(")[1].split(".join('')")[0]
    assert "color:var(--accent)" in row, "the source link must use the theme's link colour"
    assert "text-decoration:underline" in row, "a link that is not underlined reads as metadata"
    assert "Source: " in row, "label it, so it is not mistaken for more metadata"
    assert "no source recorded" in row, "absence should be stated, not silent"
    assert "/api/reference/open/" in row


def test_a_deleted_map_does_not_linger_in_the_cached_list():
    js = read_js("dm_tools.js")
    delete_fn = js.split("async function deleteMap(")[1].split("function toggleShareEncounter")[0]
    assert "_mapsCache = null" in delete_fn, "the list is cached; deleting must drop the cache"
