"""Regression tests for undefined-name (NameError 500) bugs + cross-user write holes.

The monolith extraction repeatedly dropped imports and let route handlers read
character rows by id without an ownership scope. pytest stayed green through all
of it because these paths had no coverage.

The pyflakes sweep below is the standing guard: it is the ONLY detector that
catches the undefined-name class of bug (pyflakes flags it, pytest does not).
"""

import json
import re
import secrets
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
PYFLAKES_TARGETS = ["main.py", "routes", "services", "core", "scripts"]


# ── helpers ────────────────────────────────────────────────────────────────

def _connect(seeded_db):
    con = sqlite3.connect(str(seeded_db["db_path"]))
    con.row_factory = sqlite3.Row
    return con


def make_char(seeded_db, name, user_id=1, **cols):
    """Insert a character row and return its id. NOT NULL cols get defaults."""
    cols.setdefault("race", "Human")
    cols.setdefault("class_name", "Fighter")
    keys = list(cols)
    con = _connect(seeded_db)
    con.execute(
        f"INSERT INTO characters (user_id, name{''.join(', ' + k for k in keys)}) "
        f"VALUES (?, ?{', ?' * len(keys)})",
        [user_id, name, *[cols[k] for k in keys]],
    )
    cid = con.execute("SELECT last_insert_rowid()").fetchone()[0]
    con.commit()
    con.close()
    return cid


def add_user(seeded_db, email, is_admin=0):
    """Create a non-admin user (with session) and return (user_id, token)."""
    from core.security import _hash
    token = secrets.token_hex(32)
    con = _connect(seeded_db)
    con.execute(
        "INSERT INTO users (email, password_hash, is_admin) VALUES (?, ?, ?)",
        (email, _hash("Test1234!"), is_admin),
    )
    uid = con.execute("SELECT last_insert_rowid()").fetchone()[0]
    con.execute("INSERT INTO sessions (user_id, token) VALUES (?, ?)", (uid, token))
    con.commit()
    con.close()
    return uid, token


def headers_for(token):
    return {
        "Cookie": f"dnd_token={token}; csrf_token=test-csrf-token",
        "X-CSRF-Token": "test-csrf-token",
    }


def char_field(seeded_db, char_id, column):
    con = _connect(seeded_db)
    row = con.execute(f"SELECT {column} FROM characters WHERE id=?", (char_id,)).fetchone()
    con.close()
    return row[column] if row else None


# ── static guard ───────────────────────────────────────────────────────────

class TestNoUndefinedNames:
    """pyflakes over the app modules must stay clean of undefined names."""

    @staticmethod
    def _pyflakes_report():
        proc = subprocess.run(
            [sys.executable, "-m", "pyflakes", *PYFLAKES_TARGETS],
            cwd=REPO, capture_output=True, text=True,
        )
        return proc.stdout + proc.stderr

    def test_no_undefined_names(self):
        pytest.importorskip("pyflakes")
        bad = [ln for ln in self._pyflakes_report().splitlines() if "undefined name" in ln]
        assert bad == [], "undefined names are runtime NameError 500s:\n" + "\n".join(bad)

    def test_no_unused_imports(self):
        """Unused imports rot silently: they keep stale modules importable at
        startup and hide real dead code. Kept at zero via explicit __all__
        re-export blocks where a name is consumed downstream (e.g.
        services/leveling.py re-exports core.data names for routes/*)."""
        pytest.importorskip("pyflakes")
        bad = [ln for ln in self._pyflakes_report().splitlines()
               if "imported but unused" in ln]
        assert bad == [], "unused imports crept back in:\\n" + "\n".join(bad)


# ── /api/character/{id}/toggle-attune ──────────────────────────────────────

class TestToggleAttune:
    def test_attune_equipped_item_requiring_attunement(self, client, auth_headers, seeded_db):
        cid = make_char(
            seeded_db, "Attune Test", class_name="Fighter", level=5,
            equipped=json.dumps([{"name": "Cloak of Protection"}]),
            attuned_items="[]",
        )
        r = client.post(f"/api/character/{cid}/toggle-attune",
                        json={"item": "Cloak of Protection"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["action"] == "attuned"
        assert body["attuned"] == ["Cloak of Protection"]
        assert body["slots_used"] == 1

    def test_rejects_item_without_attunement(self, client, auth_headers, seeded_db):
        cid = make_char(
            seeded_db, "No Attune", class_name="Fighter", level=5,
            equipped=json.dumps([{"name": "Bag of Holding"}]),
            attuned_items="[]",
        )
        r = client.post(f"/api/character/{cid}/toggle-attune",
                        json={"item": "Bag of Holding"}, headers=auth_headers)
        assert r.status_code == 400
        assert "does not require attunement" in r.json()["error"]

    def test_other_users_cannot_attune(self, client, auth_headers, seeded_db):
        cid = make_char(
            seeded_db, "Victim Char", class_name="Fighter", level=5,
            equipped=json.dumps([{"name": "Cloak of Protection"}]),
            attuned_items="[]",
        )
        _uid, token = add_user(seeded_db, "attune-attacker@test.com")
        r = client.post(f"/api/character/{cid}/toggle-attune",
                        json={"item": "Cloak of Protection"}, headers=headers_for(token))
        assert r.status_code == 404
        assert json.loads(char_field(seeded_db, cid, "attuned_items")) == []


# ── /api/character/{id}/add-spell, toggle-prepared, unlearn-spell ──────────

class TestSpellWriteEndpointsScope:
    def test_add_spell_then_toggle_prepared_then_unlearn(self, client, auth_headers, seeded_db):
        cid = make_char(seeded_db, "Caster", class_name="Wizard", level=5)
        r = client.post(f"/api/character/{cid}/add-spell",
                        json={"name": "Magic Missile", "level": 1, "prepared": True},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        spell_id = r.json()["id"]

        r = client.post(f"/api/character/{cid}/toggle-prepared",
                        json={"id": spell_id, "prepared": False}, headers=auth_headers)
        assert r.status_code == 200, r.text

        r = client.post(f"/api/character/{cid}/unlearn-spell",
                        json={"id": spell_id}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["spell_name"] == "Magic Missile"

        con = _connect(seeded_db)
        left = con.execute("SELECT COUNT(*) FROM character_spells WHERE character_id=?",
                           (cid,)).fetchone()[0]
        con.close()
        assert left == 0

    def test_add_spell_rejects_other_users_character(self, client, seeded_db):
        cid = make_char(seeded_db, "Wizard Victim", class_name="Wizard", level=5)
        _uid, token = add_user(seeded_db, "spell-attacker@test.com")
        r = client.post(f"/api/character/{cid}/add-spell",
                        json={"name": "Fireball", "level": 3, "prepared": True},
                        headers=headers_for(token))
        assert r.status_code == 404
        con = _connect(seeded_db)
        n = con.execute("SELECT COUNT(*) FROM character_spells WHERE character_id=?",
                        (cid,)).fetchone()[0]
        con.close()
        assert n == 0

    def test_toggle_prepared_and_unlearn_reject_other_users_character(self, client, auth_headers, seeded_db):
        cid = make_char(seeded_db, "Owner Casts", class_name="Wizard", level=5)
        r = client.post(f"/api/character/{cid}/add-spell",
                        json={"name": "Shield", "level": 1, "prepared": True},
                        headers=auth_headers)
        spell_id = r.json()["id"]
        _uid, token = add_user(seeded_db, "spell-attacker2@test.com")
        h = headers_for(token)
        assert client.post(f"/api/character/{cid}/toggle-prepared",
                           json={"id": spell_id, "prepared": False}, headers=h).status_code == 404
        assert client.post(f"/api/character/{cid}/unlearn-spell",
                           json={"id": spell_id}, headers=h).status_code == 404
        con = _connect(seeded_db)
        row = con.execute("SELECT prepared FROM character_spells WHERE id=?", (spell_id,)).fetchone()
        con.close()
        assert row is not None and row[0] == 1


# ── /api/character/{id}/summons (was NameError: time) ──────────────────────
class TestCreateSummon:
    def test_create_summon_returns_generated_id(self, client, auth_headers, seeded_db):
        cid = make_char(seeded_db, "Summoner", class_name="Wizard", level=5, summons="[]")
        r = client.post(f"/api/character/{cid}/summons",
                        json={"name": "Wolf", "form": "Wolf", "hp_max": 11},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        summon = r.json()["summon"]
        assert re.fullmatch(r"summon_\d+", summon["id"]), summon
        assert summon["name"] == "Wolf"

        listed = client.get(f"/api/character/{cid}/summons", headers=auth_headers).json()
        assert [s["id"] for s in listed["summons"]] == [summon["id"]]


# ── /api/character/{id}/apply-level-up (was NameError: class_level) ─────────

class TestLegacyFlatMetamagicLevelUp:
    """Legacy frontends send metamagic as a flat list, not a per-level dict."""

    def test_flat_metamagic_list_levels_up(self, client, auth_headers, seeded_db):
        cid = make_char(
            seeded_db, "Sorcerer Legacy", class_name="Sorcerer", level=2,
            class_levels='{"Sorcerer": 2}', constitution=12, charisma=16,
            hp_max=14, hp_current=14, ac=12, skills="[]",
            metamagic="[]", metamagic_history="[]", feature_data="[]",
            asi_history="[]", summons="[]",
        )
        r = client.post(
            f"/api/character/{cid}/apply-level-up",
            json={
                "target_level": 3,
                "class_to_level": "Sorcerer",
                "metamagic": ["careful_spell", "twinned_spell"],
                "hp_choices": {"3": "average"},
            },
            headers=auth_headers,
        )
        assert r.status_code == 200, r.text
        stored = json.loads(char_field(seeded_db, cid, "metamagic"))
        assert sorted(stored) == ["careful_spell", "twinned_spell"]
        history = json.loads(char_field(seeded_db, cid, "metamagic_history"))
        assert history and history[0]["level"] == 3
        assert sorted(history[0]["choices"]) == ["careful_spell", "twinned_spell"]


# ── manual search / AI summary endpoints must not be anonymous ─────────────

class TestManualSearchRequiresAuth:
    """These consume LLM quota and expose manual text; the nav JS already
    expects a non-JSON reply and tells the user to log in."""

    ENDPOINTS = [
        ("/api/dm/search-manuals", {"query": "goblin"}),
        ("/api/dm/search-manuals/summarize", {"query": "goblin"}),
        ("/api/ai/summary/pdf", {"query": "x", "summary": "y"}),
    ]

    @pytest.mark.parametrize("path,payload", ENDPOINTS)
    def test_anonymous_post_is_not_served(self, client, path, payload):
        r = client.post(path, json=payload, follow_redirects=False)
        assert r.status_code in (303, 401, 403), f"{path} served an anonymous request: {r.status_code}"

    @pytest.mark.parametrize("path,payload", ENDPOINTS)
    def test_authenticated_post_is_served(self, client, auth_headers, path, payload):
        r = client.post(path, json=payload, headers=auth_headers)
        assert r.status_code == 200, r.text


# ── ?dm_preview=1 must be DM-scoped, not "any logged-in user" ──────────────

def make_campaign(seeded_db, user_id, name, char_ids=()):
    """Create a campaign owned by user_id listing char_ids (dm_campaigns.characters JSON)."""
    con = _connect(seeded_db)
    con.execute(
        "INSERT INTO dm_campaigns (user_id, name, characters) VALUES (?,?,?)",
        (user_id, name, json.dumps([{"id": cid, "name": f"Char {cid}"} for cid in char_ids])),
    )
    camp_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
    con.commit()
    con.close()
    return camp_id


def link_campaign_character(seeded_db, camp_id, char_id):
    con = _connect(seeded_db)
    con.execute("INSERT INTO dm_campaign_characters (campaign_id, character_id, status) VALUES (?,?,?)",
                (camp_id, char_id, "active"))
    con.commit()
    con.close()


class TestDmPreviewScope:
    """dm_preview used to bypass the ownership check entirely."""

    def test_owner_may_preview_own_character(self, client, auth_headers, seeded_db):
        cid = make_char(seeded_db, "Own Preview")
        r = client.get(f"/character/{cid}?dm_preview=1", headers=auth_headers,
                       follow_redirects=False)
        assert r.status_code == 200

    def test_unrelated_user_is_blocked(self, client, seeded_db):
        cid = make_char(seeded_db, "Secret Hero")
        _uid, token = add_user(seeded_db, "peeker@test.com")
        r = client.get(f"/character/{cid}?dm_preview=1", headers=headers_for(token),
                       follow_redirects=False)
        assert r.status_code == 404
        assert "Secret Hero" not in r.text

    def test_unrelated_user_is_blocked_without_dm_preview_too(self, client, seeded_db):
        cid = make_char(seeded_db, "Plain Secret")
        _uid, token = add_user(seeded_db, "peeker2@test.com")
        r = client.get(f"/character/{cid}", headers=headers_for(token), follow_redirects=False)
        assert r.status_code == 404

    def test_admin_may_preview(self, client, admin_headers, seeded_db):
        cid = make_char(seeded_db, "Admin Viewed")
        r = client.get(f"/character/{cid}?dm_preview=1", headers=admin_headers,
                       follow_redirects=False)
        assert r.status_code == 200

    def test_shared_character_stays_viewable(self, client, seeded_db):
        cid = make_char(seeded_db, "Shared Hero", shared=1)
        _uid, token = add_user(seeded_db, "viewer@test.com")
        r = client.get(f"/character/{cid}", headers=headers_for(token), follow_redirects=False)
        assert r.status_code == 200
        assert "Shared Hero" in r.text

    def test_campaign_dm_may_preview_via_json_blob(self, client, seeded_db):
        dm_uid, dm_token = add_user(seeded_db, "the-dm@test.com")
        cid = make_char(seeded_db, "Campaign Hero")
        make_campaign(seeded_db, dm_uid, "DM Campaign", [cid])
        r = client.get(f"/character/{cid}?dm_preview=1", headers=headers_for(dm_token),
                       follow_redirects=False)
        assert r.status_code == 200

    def test_campaign_dm_may_preview_via_join_table(self, client, seeded_db):
        dm_uid, dm_token = add_user(seeded_db, "join-dm@test.com")
        cid = make_char(seeded_db, "Joined Hero")
        camp = make_campaign(seeded_db, dm_uid, "Join Campaign")
        link_campaign_character(seeded_db, camp, cid)
        r = client.get(f"/character/{cid}?dm_preview=1", headers=headers_for(dm_token),
                       follow_redirects=False)
        assert r.status_code == 200

    def test_dm_of_a_different_campaign_is_blocked(self, client, seeded_db):
        dm_uid, dm_token = add_user(seeded_db, "other-dm@test.com")
        cid = make_char(seeded_db, "Not Their Hero")
        make_campaign(seeded_db, dm_uid, "Unrelated Campaign")  # exists, but does not list cid
        r = client.get(f"/character/{cid}?dm_preview=1", headers=headers_for(dm_token),
                       follow_redirects=False)
        assert r.status_code == 404


class TestCharacterCampaignScope:
    def test_unrelated_user_gets_404(self, client, seeded_db):
        cid = make_char(seeded_db, "Campaign Secret")
        _uid, token = add_user(seeded_db, "camp-peeker@test.com")
        r = client.get(f"/api/character/{cid}/campaign", headers=headers_for(token))
        assert r.status_code == 404

    def test_owner_sees_own_campaign(self, client, auth_headers, seeded_db):
        cid = make_char(seeded_db, "Owner Camp Char")
        make_campaign(seeded_db, 1, "Owner Campaign", [cid])
        r = client.get(f"/api/character/{cid}/campaign", headers=auth_headers)
        assert r.status_code == 200
        assert r.json()["campaign"]["name"] == "Owner Campaign"

    def test_campaign_dm_sees_campaign(self, client, seeded_db):
        dm_uid, dm_token = add_user(seeded_db, "camp-dm@test.com")
        cid = make_char(seeded_db, "DM Camp Char")
        make_campaign(seeded_db, dm_uid, "DM View Campaign", [cid])
        r = client.get(f"/api/character/{cid}/campaign", headers=headers_for(dm_token))
        assert r.status_code == 200
        assert r.json()["campaign"]["name"] == "DM View Campaign"


class TestDashboardScoping:
    """The dashboard lists your own and shared characters — for everyone, admin included.

    It used to special-case admins with "see all characters", so the owner's own 16 were listed
    alongside 9 characters belonging to three other accounts. Seeing everyone is now a deliberate
    trip (?all=1, linked only for admins) rather than the default.
    """

    def test_admin_dashboard_defaults_to_own_and_shared(self, client, admin_headers, seeded_db):
        make_char(seeded_db, "Admin Own Hero", user_id=2)      # 2 is the seeded admin, 1 the user
        make_char(seeded_db, "Someone Elses Hero", user_id=18)
        r = client.get("/dashboard", headers=admin_headers)
        assert r.status_code == 200
        assert "Admin Own Hero" in r.text
        assert "Someone Elses Hero" not in r.text, "the default view must not list other users' characters"
        assert "All Characters" not in r.text

    def test_admin_can_ask_for_every_user(self, client, admin_headers, seeded_db):
        make_char(seeded_db, "Admin Own Hero", user_id=2)
        make_char(seeded_db, "Someone Elses Hero", user_id=18)
        r = client.get("/dashboard?all=1", headers=admin_headers)
        assert r.status_code == 200
        assert "Someone Elses Hero" in r.text, "an admin asked for the full list"
        assert "Admin view" in r.text and "All Characters" in r.text

    def test_regular_user_never_sees_another_users_private_character(self, client, seeded_db):
        cid = make_char(seeded_db, "Private Hero", user_id=18)
        uid, token = add_user(seeded_db, "regular@test.com")
        make_char(seeded_db, "Regular Own Hero", user_id=uid)
        r = client.get("/dashboard", headers=headers_for(token))
        assert r.status_code == 200
        assert "Regular Own Hero" in r.text
        assert "Private Hero" not in r.text
        assert cid  # the row exists, it is just not listed

    def test_shared_character_is_listed_for_and_badged_to_others(self, client, seeded_db):
        make_char(seeded_db, "Public Hero", user_id=18, shared=1)
        uid, token = add_user(seeded_db, "shared-viewer@test.com")
        r = client.get("/dashboard", headers=headers_for(token))
        assert "Public Hero" in r.text, "a shared character is exactly what 'public' means"
        assert "Public" in r.text, "and it should be labelled as such"

    def test_a_non_admin_cannot_open_the_all_users_view(self, client, seeded_db):
        make_char(seeded_db, "Hidden Hero", user_id=18)
        uid, token = add_user(seeded_db, "sneaky@test.com")
        r = client.get("/dashboard?all=1", headers=headers_for(token))
        assert r.status_code == 200
        assert "Hidden Hero" not in r.text, "?all=1 is an admin link; it must be ignored for others"

    def test_only_admins_are_offered_the_link(self, client, admin_headers, seeded_db):
        assert "?all=1" in client.get("/dashboard", headers=admin_headers).text
        uid, token = add_user(seeded_db, "no-link@test.com")
        assert "?all=1" not in client.get("/dashboard", headers=headers_for(token)).text

    def test_admin_view_is_escaped_back_out_of(self, client, admin_headers, seeded_db):
        make_char(seeded_db, "Owned Hero", user_id=2)
        r = client.get("/dashboard?all=1", headers=admin_headers)
        assert "Show only mine" in r.text, "an admin needs a way back to their own list"

    def test_owner_badge_only_marks_other_peoples_characters(self, client, admin_headers, seeded_db):
        theirs_uid, _ = add_user(seeded_db, "badge-owner@test.com")   # a real account: the badge
        mine = make_char(seeded_db, "Badge Mine", user_id=2)          # carries the owner's EMAIL,
        theirs = make_char(seeded_db, "Badge Theirs", user_id=theirs_uid)  # so the row must join
        html = client.get("/dashboard?all=1", headers=admin_headers).text

        def card_block(char_id):
            """The card's own markup: from its id to the next card's id (cards are siblings)."""
            marker = f'id="char-card-{char_id}"'
            start = html.index(marker)
            nxt = html.find('id="char-card-', start + len(marker))
            return html[start:nxt if nxt != -1 else len(html)]

        # the owner badge carries the owner's email; the admin's own card must not get one
        assert "badge-muted" not in card_block(mine)
        assert "badge-muted" in card_block(theirs), "which account does this character belong to?"


class TestTheAiEndpointsScopeTheirCampaign:
    """campaign_id came from the query string or the body with only require_user() in front of it,
    so any logged-in user could name another DM's campaign and pull their whole party — names,
    AC/HP, saves, spells and features — into a profile they were then shown. Every other campaign
    route scopes by owner (_user_where / _require_owned); these two did not.
    """

    def test_party_profile_refuses_a_campaign_the_caller_does_not_own(self, seeded_db, client, auth_headers):
        char = make_char(seeded_db, "Theirs", user_id=99)
        camp = make_campaign(seeded_db, 99, "Someone else's campaign", [char])
        r = client.get(f"/api/dm/ai/party-profile?campaign_id={camp}", headers=auth_headers)
        assert r.status_code == 404, r.text
        assert r.json()["profile"] is None

    def test_party_profile_still_serves_the_callers_own_campaign(self, seeded_db, client, auth_headers):
        char = make_char(seeded_db, "Mine", user_id=1)
        camp = make_campaign(seeded_db, 1, "Mine", [char])
        r = client.get(f"/api/dm/ai/party-profile?campaign_id={camp}", headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["profile"] is not None

    def test_a_malformed_campaign_id_is_a_bad_request_not_a_crash(self, seeded_db, client, auth_headers):
        r = client.get("/api/dm/ai/party-profile?campaign_id=abc", headers=auth_headers)
        assert r.status_code == 400

    def test_build_encounter_ignores_a_campaign_the_caller_does_not_own(self, seeded_db, client, auth_headers):
        theirs = [make_char(seeded_db, f"Their {i}", user_id=99) for i in range(3)]
        camp = make_campaign(seeded_db, 99, "Theirs", theirs)
        for cid in theirs:
            link_campaign_character(seeded_db, camp, cid)
        r = client.post("/api/dm/ai/build-encounter",
                        json={"campaign_id": camp, "party_size": 4, "party_level": 5},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["party"]["size"] == 4, "another user's roster must not size this encounter"

    def test_build_encounter_still_uses_the_callers_own_campaign(self, seeded_db, client, auth_headers):
        mine = [make_char(seeded_db, f"Mine {i}", user_id=1) for i in range(2)]
        camp = make_campaign(seeded_db, 1, "Mine", mine)
        for cid in mine:
            link_campaign_character(seeded_db, camp, cid)
        r = client.post("/api/dm/ai/build-encounter",
                        json={"campaign_id": camp, "party_size": 4, "party_level": 5},
                        headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["party"]["size"] == 2, "the caller's own roster still tailors the encounter"

    def test_a_malformed_party_size_does_not_500(self, seeded_db, client, auth_headers):
        """int('five') raised out of the route body, so the client showed a generic failure with no
        hint that the payload was at fault."""
        r = client.post("/api/dm/ai/build-encounter",
                        json={"party_size": "four", "party_level": "five"}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert r.json()["party"]["size"] == 4
        assert r.json()["party"]["level"] == 5
