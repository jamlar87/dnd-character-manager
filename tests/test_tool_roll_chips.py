"""Tool roll chips on the sheet's Tools section.

Every tool badge carries the exact proficiency portion added to checks made
with that tool: plain "+N" when proficient, bold "★ +NN" when the tool is an
expertise pick (double proficiency). Regression cover for the chips rendered
in templates/sheet.html (the edit-mode live render in static/sheet/edit.js
mirrors them).
"""

import json
import re
import sqlite3


def _insert_rogue(db_path, tools, expertise):
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    try:
        cur = con.execute(
            "INSERT INTO characters (user_id, name, race, class_name, level, "
            "tool_proficiencies, expertise_skills, proficiency_bonus, feature_data) "
            "VALUES (?, ?, 'Half-Elf', 'Rogue', 5, ?, ?, 3, '[]')",
            (1, "Chip Test", json.dumps(tools), json.dumps(expertise)),
        )
        con.commit()
        return int(cur.lastrowid or 0)
    finally:
        con.close()


def _tools_section(html):
    m = re.search(
        r'<span id="prof-badges-tool_proficiencies">(.*?)</span>\s*<span class="prof-display"',
        html, re.S)
    assert m, "tools badge container missing from rendered sheet"
    return m.group(1)


def test_expertise_tool_gets_doubled_chip(seeded_db, client, auth_headers):
    # Stored tool casing differs from the expertise pick ("Thieves' tools" vs
    # "Thieves' Tools") — matching must be case-insensitive.
    char_id = _insert_rogue(seeded_db["db_path"], ["Thieves' tools"], ["Thieves' Tools"])
    resp = client.get(f"/character/{char_id}", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    section = _tools_section(resp.text)
    # Level 5 → proficiency +3; expertise doubles to +6, starred.
    assert 'tool-roll expert' in section
    assert '★ +6' in section
    assert 'Doubled proficiency (+6)' in section


def test_plain_proficient_tool_gets_single_chip(seeded_db, client, auth_headers):
    char_id = _insert_rogue(
        seeded_db["db_path"],
        ["Thieves' Tools", "Alchemist's Supplies"],
        ["Thieves' Tools"],
    )
    resp = client.get(f"/character/{char_id}", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    section = _tools_section(resp.text)
    # Expertise tool stays starred; the other tool shows the plain +3 chip.
    assert 'tool-roll expert' in section
    assert re.search(r"Alchemist(?:&#39;|')s Supplies.*?class=\"tool-roll\"[^>]*>\+3", section, re.S)


def test_no_tools_no_chips(seeded_db, client, auth_headers):
    char_id = _insert_rogue(seeded_db["db_path"], [], [])
    resp = client.get(f"/character/{char_id}", headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert 'prof-badges-tool_proficiencies' not in resp.text
