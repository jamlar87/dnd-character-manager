"""Limited-use feats (Lucky) surface on the Actions tab with spendable uses.

The ASI row recorded in feature_data only carries the feat's *name*
(`asi_feat_name`), never a uses counter, so a feat like Lucky used to be
invisible on the Actions tab and there was nothing for /use-feature to
decrement. `build_feat_use_features` seeds a real feature_data row for any feat
registered in data.FEAT_USES.
"""

import json
import sqlite3

import pytest


def _feature_names(rows):
    return [(r.get("name") or "").lower() for r in rows]


# ── pure builder ──────────────────────────────────────────────────────────────

def test_lucky_row_carries_three_long_rest_uses():
    from services.leveling import build_feat_use_features

    rows = build_feat_use_features([{"level": 10, "type": "feat", "feat": "lucky"}])

    assert len(rows) == 1
    row = rows[0]
    assert row["name"] == "Lucky"
    assert row["uses"] == 3
    assert row["uses_max"] == 3
    assert row["recharge"] == "long"
    assert row["action_type"] == "Special"
    assert row["source"] == "Feat"
    assert row["level"] == 10
    assert row["limited_use"] is True
    assert row["action_desc"], "Actions tab needs text next to the dots"


def test_existing_entry_is_not_duplicated():
    from services.leveling import build_feat_use_features

    rows = build_feat_use_features(
        [{"level": 10, "type": "feat", "feat": "lucky"}],
        ["Lucky"],
    )
    assert rows == []


def test_feats_without_a_uses_registry_are_skipped():
    from services.leveling import build_feat_use_features

    # Gunner is a plain passive feat — no resource to spend.
    rows = build_feat_use_features([
        {"level": 4, "type": "feat", "feat": "Gunner"},
        {"level": 8, "type": "asi", "ability": "Dexterity"},
    ])
    assert rows == []


def test_ability_improvements_are_not_mistaken_for_feats():
    from services.leveling import build_feat_use_features

    rows = build_feat_use_features([{"level": 8, "type": "asi", "feat": "lucky"}])
    assert rows == []


@pytest.mark.parametrize("spelling", ["lucky", "Lucky", "LUCKY"])
def test_feat_key_spelling_is_normalized(spelling):
    from services.leveling import build_feat_use_features

    rows = build_feat_use_features([{"level": 10, "type": "feat", "feat": spelling}])
    assert _feature_names(rows) == ["lucky"], f"{spelling!r} should resolve to Lucky"


def test_lucky_is_registered_in_the_feat_uses_table():
    import data

    assert "lucky" in data.FEAT_USES
    assert data.FEAT_USES["lucky"]["max"] == 3
    assert data.FEAT_USES["lucky"]["recharge"] == "long"
    assert data.FEAT_USES_BY_NAME["lucky"] is data.FEAT_USES["lucky"]


def test_inspiring_leader_row_is_one_short_rest_use():
    import data
    from services.leveling import build_feat_use_features

    assert data.FEAT_USES["inspiring_leader"]["recharge"] == "short"

    rows = build_feat_use_features([{"level": 8, "type": "feat", "feat": "inspiring_leader"}])

    assert [r["name"] for r in rows] == ["Inspiring Leader"]
    assert rows[0]["uses"] == 1 == rows[0]["uses_max"]
    assert rows[0]["recharge"] == "short"
    assert "charisma" in rows[0]["action_desc"].lower()


# ── end to end: sheet render + spend ─────────────────────────────────────────

def _insert_character(db_path, user_id, asi_history):
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    try:
        cur = con.execute(
            "INSERT INTO characters (user_id, name, race, class_name, level, "
            "asi_history, feature_data) VALUES (?, ?, 'Human', 'Rogue', 10, ?, '[]')",
            (user_id, "Orla Test", json.dumps(asi_history)),
        )
        con.commit()
        return int(cur.lastrowid or 0)
    finally:
        con.close()


def _stored_feature_data(db_path, char_id):
    con = sqlite3.connect(str(db_path))
    con.row_factory = sqlite3.Row
    try:
        row = con.execute("SELECT feature_data FROM characters WHERE id = ?", (char_id,)).fetchone()
        return json.loads(row["feature_data"] or "[]")
    finally:
        con.close()


def test_actions_tab_renders_lucky_dots(seeded_db, client, auth_headers):
    char_id = _insert_character(
        seeded_db["db_path"], 1,
        [{"level": 10, "type": "feat", "feat": "lucky"}],
    )

    resp = client.get(f"/character/{char_id}", headers=auth_headers)
    assert resp.status_code == 200, resp.text

    html = resp.text
    assert "Lucky" in html
    # The dots block renders "used/max" right after the dots themselves.
    assert "3/3" in html
    assert 'data-feat-name="Lucky"' in html


def test_sheet_render_persists_the_lucky_row(seeded_db, client, auth_headers):
    char_id = _insert_character(
        seeded_db["db_path"], 1,
        [{"level": 10, "type": "feat", "feat": "lucky"}],
    )

    client.get(f"/character/{char_id}", headers=auth_headers)

    rows = [r for r in _stored_feature_data(seeded_db["db_path"], char_id) if r.get("name") == "Lucky"]
    assert len(rows) == 1
    assert rows[0]["uses_max"] == 3
    assert rows[0]["recharge"] == "long"


def test_second_render_does_not_duplicate_the_row(seeded_db, client, auth_headers):
    char_id = _insert_character(
        seeded_db["db_path"], 1,
        [{"level": 10, "type": "feat", "feat": "lucky"}],
    )

    client.get(f"/character/{char_id}", headers=auth_headers)
    client.get(f"/character/{char_id}", headers=auth_headers)

    rows = [r for r in _stored_feature_data(seeded_db["db_path"], char_id) if r.get("name") == "Lucky"]
    assert len(rows) == 1


def test_spending_a_luck_point_decrements_and_survives_reload(seeded_db, client, auth_headers):
    char_id = _insert_character(
        seeded_db["db_path"], 1,
        [{"level": 10, "type": "feat", "feat": "lucky"}],
    )
    assert client.get(f"/character/{char_id}", headers=auth_headers).status_code == 200

    resp = client.post(
        f"/api/character/{char_id}/use-feature",
        json={"name": "Lucky"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["uses"] == 2

    rows = [r for r in _stored_feature_data(seeded_db["db_path"], char_id) if r.get("name") == "Lucky"]
    assert rows[0]["uses"] == 2

    assert "2/3" in client.get(f"/character/{char_id}", headers=auth_headers).text


def test_long_rest_resets_luck_points(seeded_db, client, auth_headers):
    char_id = _insert_character(
        seeded_db["db_path"], 1,
        [{"level": 10, "type": "feat", "feat": "lucky"}],
    )
    client.get(f"/character/{char_id}", headers=auth_headers)
    for _ in range(3):
        client.post(f"/api/character/{char_id}/use-feature", json={"name": "Lucky"}, headers=auth_headers)

    resp = client.post(
        f"/api/character/{char_id}/reset-features",
        json={"recharge": "long"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text

    rows = [r for r in _stored_feature_data(seeded_db["db_path"], char_id) if r.get("name") == "Lucky"]
    assert rows[0]["uses"] == 3 == rows[0]["uses_max"]


def test_actions_tab_renders_inspiring_leader_with_one_dot(seeded_db, client, auth_headers):
    char_id = _insert_character(
        seeded_db["db_path"], 1,
        [{"level": 8, "type": "feat", "feat": "inspiring_leader"}],
    )

    resp = client.get(f"/character/{char_id}", headers=auth_headers)
    assert resp.status_code == 200, resp.text

    html = resp.text
    assert 'data-feat-name="Inspiring Leader"' in html
    assert "1/1" in html
    assert "temporary HP" in html


def test_short_rest_recharge_resets_only_short_rest_feats(seeded_db, client, auth_headers):
    char_id = _insert_character(
        seeded_db["db_path"], 1,
        [
            {"level": 8, "type": "feat", "feat": "inspiring_leader"},
            {"level": 10, "type": "feat", "feat": "lucky"},
        ],
    )
    assert client.get(f"/character/{char_id}", headers=auth_headers).status_code == 200

    for name in ("Inspiring Leader", "Lucky"):
        resp = client.post(
            f"/api/character/{char_id}/use-feature", json={"name": name}, headers=auth_headers
        )
        assert resp.status_code == 200, resp.text

    resp = client.post(
        f"/api/character/{char_id}/reset-features",
        json={"recharge": "short"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text

    stored = {r["name"]: r for r in _stored_feature_data(seeded_db["db_path"], char_id)}
    assert stored["Inspiring Leader"]["uses"] == 1, "short rest restores Inspiring Leader"
    assert stored["Lucky"]["uses"] == 2, "short rest must not restore long-rest luck points"


# ── audit: every rest-recharged PHB feat is wired ────────────────────────────

@pytest.mark.parametrize("key,name,max_uses,recharge", [
    ("lucky", "Lucky", 3, "long"),
    ("inspiring_leader", "Inspiring Leader", 1, "short"),
    ("martial_adept", "Martial Adept", 1, "short"),
    ("magic_initiate", "Magic Initiate", 1, "long"),
    ("fey_touched", "Fey Touched", 1, "long"),
])
def test_rest_recharged_feats_build_a_spendable_row(key, name, max_uses, recharge):
    import data
    from services.leveling import build_feat_use_features

    spec = data.FEAT_USES[key]
    assert spec["max"] == max_uses
    assert spec["recharge"] == recharge
    assert spec["action_desc"]

    rows = build_feat_use_features([{"level": 4, "type": "feat", "feat": key}])
    assert [r["name"] for r in rows] == [name]
    assert rows[0]["uses"] == rows[0]["uses_max"] == max_uses
    assert rows[0]["recharge"] == recharge


def test_martial_adept_die_is_short_rest(seeded_db, client, auth_headers):
    char_id = _insert_character(
        seeded_db["db_path"], 1,
        [{"level": 4, "type": "feat", "feat": "martial_adept"}],
    )

    html = client.get(f"/character/{char_id}", headers=auth_headers).text
    assert 'data-feat-name="Martial Adept"' in html
    assert "superiority" in html
    assert "1/1" in html


def test_dot_fill_matches_remaining_uses(seeded_db, client, auth_headers):
    """Regression: the dots must track uses left, not the starting count."""
    char_id = _insert_character(
        seeded_db["db_path"], 1,
        [{"level": 10, "type": "feat", "feat": "lucky"}],
    )
    assert client.get(f"/character/{char_id}", headers=auth_headers).status_code == 200

    # Spend 2 of 3 luck points: one dot left.
    for _ in range(2):
        resp = client.post(
            f"/api/character/{char_id}/use-feature", json={"name": "Lucky"}, headers=auth_headers
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["uses"] in (2, 1)

    html = client.get(f"/character/{char_id}", headers=auth_headers).text
    start = html.index('data-feat-name="Lucky"')
    row = html[start:start + 2500]

    assert 'class="use-dot active"' in row
    assert row.count('class="use-dot active"') == 1, "one filled dot for one luck point left"
    assert row.count('class="use-dot"') == 2, "the two spent dots stay unfilled"
    assert "1/3" in row
    assert "depleted" not in row.split("use-dot")[0]

