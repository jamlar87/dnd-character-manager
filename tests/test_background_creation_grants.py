"""Background grants must land on the created character sheet.

Creation merges the background's two skills, its tools and any concrete languages
on top of the class picks (PHB 2014 p.125-141). The wizard also reads the same
data through ``GET /api/backgrounds/{name}``, so panel and sheet agree by
construction. Both paths are pinned here.
"""

import json
import sqlite3

SKILLS = ["Athletics"]  # one class pick, so background additions are unambiguous


def _get(cid, db_path):
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    row = con.execute("SELECT * FROM characters WHERE id=?", (cid,)).fetchone()
    con.close()
    return dict(row) if row else {}


def _lists(row):
    return {
        "skills": json.loads(row["skills"] or "[]"),
        "tools": json.loads(row["tool_proficiencies"] or "[]"),
        "languages": json.loads(row["languages"] or "[]"),
    }


def _create(client, headers, background, **payload):
    body = {
        "name": "Background Probe",
        "race": "Human",
        "class_name": "Fighter",
        "level": 1,
        "skills": SKILLS,
        "background": background,
        "abilities": {"strength": 16, "dexterity": 12, "constitution": 14,
                      "intelligence": 10, "wisdom": 10, "charisma": 10},
    }
    body.update(payload)
    r = client.post("/api/character/create", json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_manual_background_grants_are_merged(client, auth_headers, seeded_db):
    cid = _create(client, auth_headers, "Soldier")
    lists = _lists(_get(cid, seeded_db["db_path"]))
    assert lists["skills"][:1] == SKILLS
    assert "Intimidation" in lists["skills"], lists["skills"]
    assert any("gaming set" in t for t in lists["tools"]), lists["tools"]


def test_core_background_prose_grants_are_merged(client, auth_headers, seeded_db):
    """The fourteen PHB backgrounds have no manual row — prose is the only source."""
    cid = _create(client, auth_headers, "Acolyte")
    lists = _lists(_get(cid, seeded_db["db_path"]))
    assert {"Insight", "Religion"} <= set(lists["skills"]), lists["skills"]


def test_variant_background_inherits_parent_grants(client, auth_headers, seeded_db):
    cid = _create(client, auth_headers, "Sage (Cobalt Scholar)")
    lists = _lists(_get(cid, seeded_db["db_path"]))
    assert {"Arcana", "History"} <= set(lists["skills"]), lists["skills"]


def test_tool_background_grants_land_on_sheet(client, auth_headers, seeded_db):
    cid = _create(client, auth_headers, "Criminal (Myriad Operative)")
    lists = _lists(_get(cid, seeded_db["db_path"]))
    assert "Thieves' tools" in lists["tools"], lists["tools"]


def test_unknown_background_does_not_break_creation(client, auth_headers, seeded_db):
    cid = _create(client, auth_headers, "No Such Background")
    lists = _lists(_get(cid, seeded_db["db_path"]))
    assert lists["skills"] == SKILLS


def test_background_perception_counts_for_passive(client, auth_headers, seeded_db):
    """Passive perception is computed after the merge, so Sailor's Perception counts."""
    cid = _create(client, auth_headers, "Sailor")
    row = _get(cid, seeded_db["db_path"])
    assert "Perception" in _lists(row)["skills"]
    # Human +1 WIS keeps the modifier at 0; proficiency bonus at L1 is +2.
    assert row["passive_perception"] == 12, row["passive_perception"]


def test_background_endpoint_matches_sheet(client, auth_headers, seeded_db):
    r = client.get("/api/backgrounds/Soldier", headers=auth_headers)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["found"] is True
    cid = _create(client, auth_headers, "Soldier")
    lists = _lists(_get(cid, seeded_db["db_path"]))
    assert set(data["skills"]) <= set(lists["skills"])


def test_background_endpoint_unknown_is_404(client, auth_headers):
    r = client.get("/api/backgrounds/No%20Such%20Background", headers=auth_headers)
    assert r.status_code == 404
    assert r.json()["found"] is False
