"""Detailed pop-out descriptions for every proficiency bubble on the sheet.

The sheet renders proficiency chips (armor / weapons / tools / languages) and
saving-throw badges. Clicking a chip should explain what the proficiency does,
so the route builds a payload of rich descriptions keyed by "<kind>|<display
name>" and the front-end (static/sheet/prof-info.js) renders them as pop-outs.

Content policy: SRD-flavoured rules text (PHB p.149 weapons, PHB armor tables,
DMG tool usage). Anything we cannot describe precisely falls back to accurate
generic text instead of invented detail. Weapon stat lines come straight from
core.data.WEAPONS so they never drift from the catalog.
"""

from __future__ import annotations

from core.data import WEAPONS


def _norm(name: str) -> str:
    """Canonical lookup form: lowercase, de-apostrophed, whitespace-collapsed,
    de-pluralised (one trailing 's', never on 'ss'/'us'). Mirrored in
    prof-info.js only for safety; the server keys payloads by exact display
    names, so JS lookups stay literal."""
    n = name.strip().lower().replace("\u2019", "'").replace("'", "")
    n = " ".join(n.split())
    if len(n) > 2 and n.endswith("s") and not n.endswith(("ss", "us")):
        n = n[:-1]
    return n


# ── Armor categories (PHB ch.5) ──────────────────────────────────────────────
ARMOR_INFO = {
    "light": (
        "Any light armor lets your full Dexterity protect you.",
        ["Base AC: <strong>10 + your Dexterity modifier</strong> (wearing light armor with no Dex bonus uses the armor's own base).",
         "No speed penalty, no stealth drawback.",
         "Examples: padded, leather, studded leather."],
    ),
    "medium": (
        "Medium armor balances protection with mobility.",
        ["AC: <strong>armor base + your Dexterity modifier (maximum +2)</strong>.",
         "Stealth-friendly — no disadvantage granted by the armor itself.",
         "Examples: hide, chain shirt, scale mail, breastplate, half plate."],
    ),
    "heavy": (
        "Heavy armor is the toughest option — and the most demanding.",
        ["AC: <strong>armor base only</strong> — Dexterity adds nothing.",
         "Each heavy armor has a Strength requirement. Without it: speed reduced by 10 feet, and disadvantage on Strength/Dexterity ability checks, saving throws, and attacks.",
         "Examples: ring mail, splint, plate."],
    ),
    "shield": (
        "A shield turns one occupied hand into standing armour.",
        ["While wielding a shield you gain <strong>+2 AC</strong>.",
         "Shield Bash: you can use the shield to shove or strike as an improvised weapon attack; the target can't use reactions against it until the start of your next turn.",
         "A shield occupies one hand — two-handed weapons are out of reach while it is raised."],
    ),
}

# ── Weapon groups (strings that aren't a single catalog weapon) ─────────────
WEAPON_GROUP_INFO = {
    "simple weapon": (
        "Simple weapons: trained-from-childhood arms.",
        ["You may add your <strong>proficiency bonus</strong> to attack rolls made with simple weapons.",
         "Includes clubs, daggers, greatclubs, handaxes, javelins, light hammers, maces, quarterstaffs, sickles, spears, slings, darts, and the simple bows/crossbows.",
         "Everyone is proficient with these unless a feature says otherwise."],
    ),
    "martial weapon": (
        "Martial weapons: advanced training pays off.",
        ["You may add your <strong>proficiency bonus</strong> to attack rolls made with martial weapons.",
         "Includes axes, swords, polearms, and military bows/crossbows — things that require real drill to wield well.",
         "Fighters, rogues, and most martial classes start with them; wizards generally do not."],
    ),
    "renaissance firearm": (
        "Black-powder arms of the Renaissance era (DMG p.267).",
        ["Add your proficiency bonus to attack rolls with these weapons.",
         "They have the <strong>loading</strong> property — one shot per action, however many attacks you have.",
         "Misfires on a natural 1: stop, then spend an action to fix it."],
    ),
    "modern firearm": (
        "Modern firearms (DMG p.268).",
        ["Add your proficiency bonus to attack rolls with these weapons.",
         "Automatic pistols and revolvers trade reload discipline for volume of fire.",
         "Same misfire rule as other firearms on a natural 1."],
    ),
    "futuristic firearm": (
        "Futuristic energy weapons (DMG p.268).",
        ["Add your proficiency bonus to attack rolls with these weapons.",
         "Energy cells hold limited shots; reloading takes an action or bonus action depending on the weapon.",
         "Radiant damage bypasses some resistances."],
    ),
}

# ── Tools (PHB p.153 + common table usage) ───────────────────────────────────
# Exact-name entries win; ARTISAN_TOOLS covers every "Artisan's Tools (...)" variant;
# anything unmatched falls back to TOOL_FALLBACK below.
TOOL_INFO = {
    "alchemist supplies lab": (
        "A working alchemical laboratory.",
        ["Supports Craft checks to create alchemical items — antitoxin, alchemist's fire, oil, acid, potions of healing.",
         "Brewing downtime rules turn these into craftable income."],
    ),
    "brewer supplies": (
        "Brewing equipment for ale, wine, and spirits.",
        ["Craft checks to produce drinkable stock worth selling.",
         "The classic adventurer side-hustle: sell your brews at a profit or trade them for favors."],
    ),
    "cartographer tools": (
        "Inks, pens, and measuring instruments for map-making.",
        ["Chart new territory, copy old maps, and spot errors in survey work.",
         "Cartographers' tools support Navigation and investigation checks involving terrain and geography."],
    ),
    "disguise kit": (
        "Cosmetics, props, and false papers for changing your face.",
        ["Power Disguise checks — contest your result against passive Wisdom (Insight) or an opposed Insight check.",
         "Required groundwork for infiltration, court intrigue, and getting past borders."],
    ),
    "forgery kit": (
        "Papers, seals, and inks for forging documents.",
        ["Create forged documents or examine existing ones for tampering.",
         "Contest your Forgery check against the observer's passive Wisdom (Insight) or an active inspection."],
    ),
    "herbalism kit": (
        "Herbs, poultices, and field remedies.",
        ["Support Medicine checks beyond stable-death care — treating ongoing maladies and crafting basic salves.",
         "Worth its weight in any campaign with long wilderness stretches."],
    ),
    "navigator tools": (
        "Charts, compasses, and sight-taking instruments.",
        ["Navigation checks for overland, ship, and planar travel.",
         "Without a navigator's toolkit, bad weather can leave even experienced crews lost."],
    ),
    "thieves tools": (
        "Lockpicks, files, and small prying implements.",
        ["Open locks and disarm traps with thief's tools and a Dexterity check against the DC.",
         "Needed for sleight-of-hand work: picking pockets, planting evidence, and disabling mechanical devices.",
         "Some rogue tricks and magic item uses explicitly require them."],
    ),
    "land vehicle": (
        "Proficiency with ground vehicles — carts, wagons, chariots.",
        ["Handles the complex piloting calls: racing, rough terrain, forced marches, and keeping a team synchronized.",
         "Your DM decides whether checks apply; proficiency marks you as the driver others trust."],
    ),
    "water vehicle": (
        "Proficiency with watercraft — ships, boats, and vessels.",
        ["Piloting, ramming, storm handling, and navigation under sail or oar.",
         "Essential for any campaign that spends time on open water."],
    ),
    "musical instrument": (
        "An instrument serves as a Performance focus.",
        ["Bards and performers channel Performance checks through their instrument.",
         "Certain bard subclass features and magic items require an instrument as a focus or component pouch substitute.",
         "(Choose the specific instrument when you take this proficiency.)"],
    ),
}

GAMING_SET_INFO = {
    "cards": "Card decks for games of chance — and cheaters' mark. Support Deception/Insight contests when gambling.",
    "dice": "Dice for games of luck. Support Gambling-table contests (Deception vs Insight/Perception).",
    "tiles": "Drifting-tile gambling games read opponents and bluff convincingly.",
    "three card poker": "Three-card poker: bluffing, reads, and side stakes.",
    "five card stud": "Five-card stud: memory, tells, and nerve at the table.",
    "lost gamble": "The Lost Gamble — a game whose rules everyone forgets and nobody wins twice.",
}

TOOL_FALLBACK = (
    "A specialized kit for its craft or trade.",
    ["Grants access to checks and activities that assume professional training with the kit.",
     "Exactly how far proficiency carries you is a DM call — in many tables it means advantage or adding your proficiency bonus on relevant checks."],
)

# ── Languages (PHB standard + common exotics) ────────────────────────────────
LANGUAGE_INFO = {
    "common": "The diplomatic tongue of humanity and most trade routes. Spoken nearly everywhere civilized people gather.",
    "dwarvish": "Dwarf hold-language: clipped consonants and a tradition of rune-carving. Common in mountain strongholds.",
    "elvish": "Flowing and melodic, tied to fey courts and old magic. Common among elves and their allies.",
    "giant": "Harsh, guttural languages of giant kind — ogres, hill giants, and their neighbors share roots here.",
    "gnomish": "Underground tongue of gnomes and grungs, dense with wordplay and geological jargon.",
    "halfing": "Halfling speech — warm, informal, and ubiquitous in shires and caravanserais.",
    "orc": "The blunt trading pidgin of orc warbands and anyone who deals with them.",
    "undercommon": "The lingua franca of the Underdark — spoken in dwarf holds, merchant enclaves, and wherever things that should not meet do so.",
    "deep speech": "The language of aberrations: mind flayers, Aboleths, and things from beneath the sea. Learning it risks marking you as alien-knowledgeable — and alien-targeted.",
    "draconic": "The old tongue of dragons, harsh with hiss and roar. Known to cultists, sorcerers of dragon blood, and duly feared scholars.",
    "infernal": "Speech of the Nine Hells — devils, fiends, and any pact-maker who values deniability.",
    "celestial": "The tongues of Upper Planes and celestials: holy syllables used by Aasimars, monks, and divine casters.",
    "primordial": "The elemental tongue — earth, air, fire, and water given voice. Spoken by elemental-ouched beings and some genies.",
    "sylvan": "The language of fey, woodlands, and the quiet places between worlds.",
    "abyssal": "The twisted speech of the Infinite Layers of the Abyss — demons, fomorians, and worse.",
    "undercommon dialect": "A local branch of Undercommon, marked by one hold or trade-house.",
}

LANGUAGE_FALLBACK = (
    "A rare or secret language.",
    ["Few can speak or read it; knowing one opens doors — and dangers — others never learn about.",
     "Secret tongues carry social weight: who taught you, and why they trusted you with it."],
)

# ── Saving throws ────────────────────────────────────────────────────────────
SAVE_INFO = {
    "str": (
        "Strength saving throws resist effects that overpower the body.",
        ["Being hurled, pinned, restrained by magical force, or crushed by telekinesis-style magic.",
         "Adds your proficiency bonus if you are proficient (barbarian, fighter, and similar save profiles)."],
    ),
    "dex": (
        "Dexterity saving throws dodge what you can see coming.",
        ["Area effects — fireballs, breath weapons, lightning bolts — traps, falling debris, and explosive runes.",
         "The most common save in play: rogues and explorers live or die by it."],
    ),
    "con": (
        "Constitution saving throws endure what wears the body down.",
        ["Poison, disease, exhaustion, inhaled hazards, constricting coils — and the Concentration checks casters make when damaged.",
         "Every spellcasting build wants a decent CON save simply to keep spells alive."],
    ),
    "int": (
        "Intelligence saving throws are rare — most mind-affecting effects target Wisdom instead.",
        ["When they appear, they test pure cognition: logic-draining magic, mental algorithms, and similar edge cases.",
         "Intellect-focused monsters and a few iconic spells call for these."],
    ),
    "wis": (
        "Wisdom saving throws defend the mind and will.",
        ["Charm, frighten, possession, and most soul-aimed magic — Hold Person, Power Word Kill aside.",
         "The second-most-common save: clerics, druids, and wise counselors train for it."],
    ),
    "cha": (
        "Charisma saving throws assert your self against outside domination.",
        ["Binding and oath-magic — planar binding, soul-altering effects — and turning your own presence against you.",
         "Paladins, warlocks, and force-of-personality builds cultivate these."],
    ),
}

# Lazy weapon-stat index built from the catalog
_WEAPON_INDEX: dict[str, dict] = {}
for _wname, _wdata in WEAPONS.items():
    _WEAPON_INDEX.setdefault(_norm(_wname), _wdata)
    # "Crossbow, Light" style keys are sometimes stored reversed ("Light Crossbow")
    if "," in _wname:
        _a, _b = _wname.split(",", 1)
        _WEAPON_INDEX.setdefault(_norm(_b.strip() + " " + _a.strip()), _wdata)


def _weapon_detail_html(name: str) -> str | None:
    """Build the stat-block HTML for a named weapon from the catalog."""
    entry = _WEAPON_INDEX.get(_norm(name))
    if not entry:
        return None
    props = ", ".join(entry.get("props") or []) or "none"
    cat = entry.get("category", "")
    src = entry.get("source", "")
    parts = [
        f"<div class='pi-row'><span>Damage</span><strong>{entry.get('damage', '?')} {entry.get('type', '')}</strong></div>",
        f"<div class='pi-row'><span>Properties</span>{props}</div>",
    ]
    if cat:
        parts.append(f"<div class='pi-row'><span>Type</span>{cat.replace('_', ' ')}</div>")
    if src:
        parts.append(f"<div class='pi-row'><span>Rules source</span>{src}</div>")
    return "".join(parts)


def _group_member_names(group_norm: str) -> list[str]:
    """Catalog weapons belonging to a firearm-era group (for richer pop-outs)."""
    tech = {"renaissance firearm": "renaissance", "modern firearm": "modern",
            "futuristic firearm": "futuristic"}.get(group_norm)
    if not tech:
        return []
    members = sorted(w for w, d in WEAPONS.items() if d.get("tech") == tech)
    return members


def build_prof_info(names: dict[str, list[str]]) -> dict[str, dict]:
    """Return { '<kind>|<display name>': {'tag','title','html'} } for every
    rendered bubble. Kinds: armor, weapon, tool, language, save."""
    out: dict[str, dict] = {}

    def put(kind: str, name: str, tag: str, title: str, html: str) -> None:
        key = f"{kind}|{name}"
        if key not in out:
            out[key] = {"tag": tag, "title": title, "html": html}

    # Armor categories
    for name in names.get("armor", []):
        n = _norm(name)
        info = ARMOR_INFO.get(n) or next((v for k, v in ARMOR_INFO.items() if k in n), None)
        if info:
            intro, bullets = info
            html = f"<p class='pi-intro'>{intro}</p><ul class='pi-list'>" + \
                   "".join(f"<li>{b}</li>" for b in bullets) + "</ul>"
            put("armor", name, "Armor", name.title(), html)
        else:
            put("armor", name, "Armor", name.title(),
                "<p class='pi-intro'>Armor familiarity shaped by your training.</p>"
                "<p>No extra rules attach beyond wearing it without penalty.</p>")

    # Weapons: catalog named weapons, known groups, era groups, else generic
    for name in names.get("weapon", []):
        wn = _norm(name)
        weapon_html = _weapon_detail_html(name)
        if weapon_html is not None:
            html = (f"<p class='pi-intro'>You can add your <strong>proficiency bonus</strong> to attack "
                    f"rolls with this weapon ({wn}).</p>{weapon_html}")
            put("weapon", name, "Weapon", name.title(), html)
            continue
        group = WEAPON_GROUP_INFO.get(wn)
        if group:
            intro, bullets = group
            if wn in ("renaissance firearm", "modern firearm", "futuristic firearm"):
                members = _group_member_names(wn)
                if members:
                    bullets = list(bullets) + [f"<em>Catalog examples:</em> {', '.join(members)}."]
            html = f"<p class='pi-intro'>{intro}</p><ul class='pi-list'>" + \
                   "".join(f"<li>{b}</li>" for b in bullets) + "</ul>"
            put("weapon", name, "Weapons", name.title(), html)
            continue
        # Unmatched / custom weapon text — accurate generic fallback
        hint = ""
        low = wn
        if "firearm" in low or "gun" in low or "musket" in low or "pistol" in low:
            hint = "A firearm: remember the loading property limits you to one shot per action."
        elif "exotic" in low:
            hint = "An exotic weapon — usually gained via feat rather than class."
        elif "simple" in low:
            hint = "Simple weapons grant no special bonuses beyond proficiency itself."
        elif "martial" in low:
            hint = "Martial weapons grant no special bonuses beyond proficiency itself."
        html = ("<p class='pi-intro'>You know how to fight with this weapon — attacks with it add your "
                "<strong>proficiency bonus</strong>.</p>")
        if hint:
            html += f"<p class='pi-note'>{hint}</p>"
        put("weapon", name, "Weapon", name.title(), html)

    # Tools
    for name in names.get("tool", []):
        n = _norm(name)
        gs = None
        if "gaming set" in n:
            game = n.replace("gaming set", "").strip()
            gs = GAMING_SET_INFO.get(game)
        info = TOOL_INFO.get(n) or next((v for k, v in TOOL_INFO.items() if k in n), None)
        if info:
            intro, bullets = info
            html = f"<p class='pi-intro'>{intro}</p><ul class='pi-list'>" + \
                   "".join(f"<li>{b}</li>" for b in bullets) + "</ul>"
        elif gs:
            html = f"<p class='pi-intro'>{gs}</p>"
        elif any(k in n for k in ("artisan", "smith", "potter", "weaver", "carpenter", "cobbler",
                                  "cook", "mason", "bowyer", "calligrapher", "leatherworker",
                                  "tanner", "woodcarver", "journeyman", "purveyor")):
            intro, bullets = TOOL_FALLBACK
            html = (f"<p class='pi-intro'>{name}: {intro.lower()}</p><ul class='pi-list'>" +
                    "".join(f"<li>{b}</li>" for b in bullets) + "</ul>")
        else:
            intro, bullets = TOOL_FALLBACK
            html = f"<p class='pi-intro'>{intro}</p><ul class='pi-list'>" + \
                   "".join(f"<li>{b}</li>" for b in bullets) + "</ul>"
        put("tool", name, "Tool", name.title(), html)

    # Languages
    for name in names.get("language", []):
        n = _norm(name)
        text = LANGUAGE_INFO.get(n)
        if text is None:
            # tolerate "Common" vs "common", singular/plural drift
            text = next((v for k, v in LANGUAGE_INFO.items() if k in n or n in k), None)
        if text:
            put("language", name, "Language", name.title(), f"<p class='pi-intro'>{text}</p>")
        else:
            intro, bullets = LANGUAGE_FALLBACK
            html = f"<p class='pi-intro'>{intro}</p><ul class='pi-list'>" + \
                   "".join(f"<li>{b}</li>" for b in bullets) + "</ul>"
            put("language", name, "Language", name.title(), html)

    # Saving throws
    for name in names.get("save", []):
        n = _norm(name)
        info = SAVE_INFO.get(n)
        if info:
            intro, bullets = info
            html = f"<p class='pi-intro'>{intro}</p><ul class='pi-list'>" + \
                   "".join(f"<li>{b}</li>" for b in bullets) + "</ul>"
            put("save", name, "Saving Throw", f"{n.upper()} saving throw", html)
        else:
            put("save", name, "Saving Throw", f"{name.title()} saving throw",
                f"<p class='pi-intro'>Add your <strong>proficiency bonus</strong> to {name} saving throws.</p>")

    return out