"""Reference art for monsters, items and the manual NPC library.

A different problem from character portraits: these are thousands of *shared*
rows (1,936 creatures, 1,559 items, 414 NPCs) and they are not DB rows at all —
they come from the entity index. Storing base64 in a row is impossible here and
a data URL in the HTML is exactly what made /dm-tools 3.3 MB.

So reference art lives as FILES under static/ref-portraits/<kind>/, served by a
route that offers `?size=` thumbnails, and **file existence is the state**:

  - lazy: a request for a missing image starts a background generation and
    answers 404, so the caller keeps showing its letter tile and the picture is
    there on the next view;
  - bulk: scripts/generate_portraits.py --kind prewarms the same directory.

Both paths write through here, so they cannot disagree, and both are resumable.
Generation is serialised (one request at a time) because the provider is a free
tier with rate limits.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "static"
ROOT = STATIC / "ref-portraits"

#: ControlNet strength for creature rolls that carry a drawn skeleton. Higher than the module default
#: because a limb *count* is the one thing text cannot hold: measured on Xorn, a 3-leg/3-arm prompt
#: with no skeleton came back 2/2 every time, and the extra limbs only appeared once the skeleton was
#: pushed hard (~1.25). Too high and the figure turns into a pose stick with stone texture.
COMFY_CN_STRENGTH_FORCED = float(os.environ.get("COMFY_CN_STRENGTH", "1.25"))

#: kind -> (width, height) for the HOSTED providers. The local comfy path ignores these and asks for the
#: SDXL-native 2:3 bucket (832x1216, see services.portraits), which is what the whole shelf is: item,
#: creature and npc tiles are all 701x1024 on disk. Item used to be the odd one out at 768x768, so a
#: hosted redo would have dropped a square tile into a portrait shelf.
KINDS: dict[str, tuple[int, int]] = {
    "creature": (768, 1024),
    "npc": (768, 1024),
    "item": (768, 1024),
}

_INFLIGHT: set[str] = set()
_LOCK = threading.Lock()
# one generation at a time — the free provider rate limits hard
_SEM = asyncio.Semaphore(1)


def slug_for(name: str) -> str:
    """Deterministic, collision-free, human-readable file name."""
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:80] or "unnamed"
    digest = hashlib.md5((name or "").encode("utf-8")).hexdigest()[:6]
    return f"{base}-{digest}"


def path_for(kind: str, name: str) -> Path:
    return ROOT / kind / f"{slug_for(name)}.webp"


#: Item display names may carry an SRD reference in parentheses — the AI background
#: generator is *instructed* to write them that way ("Granny's Kit (SRD: Healer's Kit)",
#: see routes/characters/ai_routes.BACKGROUND_ITEM_POOL), and the reference is the art
#: key. Keying on the whole display string therefore never matches: Orla's sheet showed
#: letter tiles for "Rope of Climbing (SRD: Rope of Climbing)" and for "Thieves' Tool"
#: (singular) while files for "Rope of Climbing" and "Thieves' Tools" sat on disk.
_SRD_REF_RE = re.compile(r"\(\s*SRD:\s*([^)]+?)\s*\)", re.I)
_TRAILING_PAREN_RE = re.compile(r"\s*\([^)]*\)\s*$")


def art_names(name: str) -> list[str]:
    """Candidate art keys for a display name, most specific first.

    The parenthesised SRD reference wins over the surrounding flavour text — that is
    what the reference is for. The rest are spelling variants of the same entity, each
    only ever *tried*: a candidate is used solely when its file already exists, so a
    name that resolves today keeps resolving to the same file.
    """
    name = (name or "").strip()
    if not name:
        return []
    out: list[str] = []

    def add(candidate: str) -> None:
        candidate = (candidate or "").strip()
        if candidate and candidate not in out:
            out.append(candidate)

    ref = _SRD_REF_RE.search(name)
    if ref:
        add(ref.group(1))
    add(name)
    stripped = _TRAILING_PAREN_RE.sub("", name).strip()
    if stripped and stripped != name:
        add(stripped)                      # "Spearman's Shield (shield)"
    for base in (name, stripped):
        if not base:
            continue
        add(base.title())                  # 'spear' -> 'Spear', 'backpack' -> 'Backpack'
        if base.endswith("s"):
            add(base[:-1])                 # "Thieves' Tools" -> "Thieves' Tool"
        else:
            add(base + "s")                # "Thieves' Tool" -> "Thieves' Tools"
    return out


#: base slug (no digest) -> files, so a case/punctuation difference that no candidate
#: spelling covered can still find its art. Keyed by DIRECTORY (not kind) so a test that
#: swaps ROOT, or any other rebind, can never read another directory's index; rebuilt
#: whenever the directory's mtime changes.
_BASE_INDEX: dict[str, tuple[float, dict[str, list[Path]]]] = {}


def _base_slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:80] or "unnamed"


def _files_by_base(kind: str) -> dict[str, list[Path]]:
    directory = ROOT / kind
    try:
        stamp = directory.stat().st_mtime
    except OSError:
        return {}
    cache_key = str(directory)
    cached = _BASE_INDEX.get(cache_key)
    if cached and cached[0] == stamp:
        return cached[1]
    index: dict[str, list[Path]] = {}
    try:
        for p in directory.glob("*.webp"):
            # '<base>-<6 hex>.webp' — drop the digest to compare names, not strings.
            index.setdefault(re.sub(r"-[0-9a-f]{6}$", "", p.stem), []).append(p)
    except OSError:
        return {}
    _BASE_INDEX[cache_key] = (stamp, index)
    return index


def path_for_existing(kind: str, name: str) -> Path | None:
    """The art file for `name`, trying the display-name variants; None when absent.

    A None result means "no art yet" — the caller keeps its letter tile and may kick a
    generation. Callers must not assume the file is named after `slug_for(name)`.
    """
    for candidate in art_names(name):
        p = path_for(kind, candidate)
        try:
            if p.is_file() and p.stat().st_size > 0:
                return p
        except OSError:
            continue
    # Last resort: same normalised name, different capitalisation or punctuation. The
    # index already keys on the digest-stripped stem, so compare candidate to candidate
    # (including the parenthetical-stripped forms — "Spearman’s Shield (shield)").
    index = _files_by_base(kind)
    for candidate in art_names(name):
        matches = index.get(_base_slug(candidate), [])
        if len(matches) == 1:
            return matches[0]
    return None


def have(kind: str, name: str) -> bool:
    p = path_for(kind, name)
    try:
        return p.is_file() and p.stat().st_size > 0
    except OSError:
        return False


#: Constructs are not animals. The bestiary wording — "full body, single creature" — is exactly why
#: the battering ram came out fleshy and the clockwork entries came out organic; the prompt asserts
#: the thing is alive. Each family gets its own material vocabulary, and every variant states plainly
#: that nothing here is living. Order matters: the first match wins, so the specific cues lead.
#:
#: These are kept SHORT on purpose. SDXL truncates at 77 tokens, so a wordy cue pushes the subject off
#: the end of the prompt entirely (see FANTASY_STYLE in services/portraits.py). The material words are
#: what matter; the connective prose is not worth a token.
CONSTRUCT_CUES = (
    (re.compile(r"\bclockwork\b|\bgearwork\b|\bmechanical\b", re.I),
     "a clockwork machine of brass and blackened steel, exposed gears, ratchets, riveted plates, "
     "a glowing arcane core, no flesh"),
    (re.compile(r"\bgolem\b", re.I),
     "a golem of fitted metal plates and stone, bolted seams, jointed limbs, a rune-lit core, "
     "no flesh"),
    (re.compile(r"\bairship\b|\bflying ship\b|\bvehicle\b|\bcarriage\b|\bwagon\b|\bboat\b", re.I),
     "a built vessel of timber, canvas and metal fittings, rigging and a rigid frame, "
     "no people and no crew"),
    (re.compile(r"\bbattering ram\b|\bsiege\b|\bballista\b|\btrebuchet\b|\bcatapult\b|\bmangonel\b", re.I),
     "a siege engine of heavy timber beams, iron bands, rope and counterweight, a built machine, "
     "no living thing"),
    (re.compile(r"\banimated\b|\bconstruct\b|\bautomaton\b|\bmodron\b|\bcauldronborn\b|\bdreadnought\b", re.I),
     "an artificial construct of metal, wood and stone, bolted plates, glowing seams, no flesh"),
)


def construct_cue(name: str, detail: str = "") -> str | None:
    """The material description for a construct, or None when this is an ordinary living thing.

    The name is checked against every cue. The subtitle only counts for the plain type words
    ("Construct · CR 5"), never for the specific families: a "Battering Shield" is an ordinary
    shield whose subtitle can mention siege equipment, and giving it a siege engine's description
    would be the same class of mistake as the battering ram looking alive.
    """
    if re.search(r"\b(?:token|charm|talisman|figurine)\b", name or "", re.I):
        # A swan-boat token is a small carved charm, not a boat: the vessel cue below matched the
        # word "Boat" in its name and drew a full masted ship where the record describes a feather.
        return None
    for pattern, description in CONSTRUCT_CUES:
        if pattern.search(name or ""):
            return description
    if re.search(r"\bconstruct\b|\bautomaton\b|\bmodron\b", detail or "", re.I):
        return CONSTRUCT_CUES[-1][1]
    return None


#: The construct problem again, one shelf over, and found the same way — by looking at the pictures.
#:
#: Item records carry a `snippet`, and for gear that snippet is frequently the RULES line rather than a
#: description of the object:
#:
#:     Chain Mail        "Heavy armor. AC 16. Requires STR 13, disadvantage on Stealth. 55 lb. 75 gp."
#:     Chain (10 feet)   "A chain has 10 hit points. It can be burst with a successful DC 20 Strength check."
#:     Crossbow bolt     "Ammunition. 1.5 lb. 1 gp."
#:     Crowbar           "Using a crowbar grants advantage to Strength checks where the crowbar's leverage…"
#:
#: Handed to the model as the visual tail, those produced — in a 48-tile art audit — plate armour for
#: Chain Mail ("Heavy armor"), a clockwork gear assembly for Chain ("burst … DC 20"), brass rifle
#: cartridges for Crossbow bolt ("Ammunition") and a curved pick head for Crowbar ("leverage"). Rules
#: text names dice, weights and saves; it never names the object's SHAPE, so the model free-fills from
#: the noun alone — and "crossbow" then reliably draws a bow.
#:
#: Two rules follow, and they are deliberately narrow:
#:   1. when a family cue matches, that cue IS the visual statement and the snippet is not appended
#:      (a rules line can only fight the cue);
#:   2. otherwise a snippet that reads as rules text is dropped rather than fed.
#: Neither rule invents anything: the cue states the ordinary shape of the object the record names.
ITEM_CUES = (
    # Named records whose own words fix the shape, and whose snippets name something else entirely.
    # Each one is here because a tile was measured wrong in an art audit, and each cue states only
    # what the record already says (its name, its type line or its description).
    (re.compile(r"\bring[- ]?mail\b", re.I),
          "a mail coat of thousands of interlocking silver rings"),
    (re.compile(r"\bbaubles?\b", re.I),
          "four glass globes hanging from a small brass fixture"),
    (re.compile(r"\bphilter\b", re.I),
          "a small glass vial of glowing liquid"),
    (re.compile(r"\bhoming tree\b", re.I),
          "a long carved wooden quarterstaff set with glowing embers"),
    (re.compile(r"\bspire of conflux\b", re.I),
          "a tall rune-carved wooden staff"),
    (re.compile(r"\barkenstone\b", re.I),
          "a large round faceted white gemstone"),
    (re.compile(r"\brain and thunder seed\b", re.I),
          "a single dark seed pod"),
    (re.compile(r"\bring of obscuring\b", re.I),
          "a single silver ring set with a smoky dark gem"),
    (re.compile(r"\bprosthetic limb\b", re.I),
          "a single articulated metal hand and forearm, one hand only"),
    (re.compile(r"\bspies'? murmurs?\b", re.I),
          "a small curved dark metal earpiece worn over one ear"),
    (re.compile(r"\bscroll of\b|\bspell scroll\b", re.I),
          "a rolled parchment scroll tied with a ribbon"),
    (re.compile(r"\bcase\b[^.]*\bbolt|bolt\s+case", re.I),
          "an open shallow wooden case holding a row of short bolts with small iron tips"),
    (re.compile(r"\bchain\s*mail\b|\bchainmail\b|\bhauberk\b", re.I),
          "a hauberk of thousands of interlocking iron rings"),
    (re.compile(r"\bchain shirt\b", re.I),
          "a sleeveless tunic of thousands of interlocking iron rings"),
    (re.compile(r"\belven chain\b|\bmithral (?:chain|shirt)\b", re.I),
          "a shirt of fine interlocking mithral rings, bright and light"),
    (re.compile(r"\bscale mail\b", re.I),
          "a coat of overlapping iron scales over leather"),
    (re.compile(r"\bmail\b", re.I),
          "a coat of interlocking iron rings"),
    (re.compile(r"\bchain\b", re.I),
          "a coiled length of heavy iron chain, large interlocking oval links"),
    (re.compile(r"\bcrossbow bolt\b|\bquarrel\b", re.I),
          "a short thin shaft with a small iron point and feather fletchings"),
    (re.compile(r"\bcrossbow\b", re.I),
          "a steel bow mounted crosswise on a wooden stock, a cord and a catch"),
    (re.compile(r"\bcrowbar\b|\bpry bar\b", re.I),
          "a straight iron bar with a flattened split claw at one end"),
    (re.compile(r"\bflail\b", re.I),
          "a handle with a chain ending in a spiked metal ball"),
    (re.compile(r"\bglaive\b", re.I),
          "a long wooden pole with one curved blade at the top"),
    (re.compile(r"\bdart\b", re.I),
          "a short weighted iron-tipped spike with feathers"),
    (re.compile(r"\bgrappling hook\b|\bgrapple\b", re.I),
          "barbed iron hooks on a shank tied to a rope"),
    (re.compile(r"\bclub\b", re.I),
          "a thick tapered wooden cudgel"),
    (re.compile(r"\bdagger\b|\bknife\b|\bscalpel\b", re.I),
          "a very short stubby blade with a small guard and a pommel"),
    (re.compile(r"\bdisguise\b", re.I),
          "an open wooden case of face paints, a false beard, a wig and brushes"),
    (re.compile(r"\bclimber'?s?\s+kit\b|\bpiton\b", re.I),
          "a coil of hemp rope, iron pitons, a small hammer and leather straps"),
    (re.compile(r"\bclothes\b|\btraveller'?s?\s+clothes\b|\btraveler'?s?\s+clothes\b", re.I),
          "a wool cloak, a linen tunic, leather boots and a belt"),
    (re.compile(r"\bchariot\b", re.I),
          "an empty two-wheeled wooden chariot with spoked wheels"),
    (re.compile(r"\bdonkey\b|\bmule\b", re.I),
          "a single grey donkey standing alone wearing a pack saddle"),
    (re.compile(r"\belephant\b", re.I),
          "a single elephant with tusks and a raised trunk"),
    (re.compile(r"\bgalley\b|\bkeelboat\b|\browboat\b|\blongship\b", re.I),
          "a long wooden ship with rows of oars, one mast and a square sail"),
    # ── The batch-01..10 residue. Same rule as above: every cue states only what the record already
    # says, and each is here because the auditor's tile showed the model reading the name some other
    # way. The families that repeat across the shelf lead; the one-offs follow.
    (re.compile(r"\bammunition\b|\barrows?\b|\bquarrels?\b|\bbolts?\b(?!\s*case)", re.I),
          "arrows: several arrows with wooden shafts, feather fletching and iron points"),
    (re.compile(r"\bsling bullet|\bbullets?\b", re.I),
          "a handful of small round lead sling bullets"),
    (re.compile(r"\bblowgun needle|\bneedle\b", re.I),
          "a thin slender steel needle with a small tuft at one end"),
    (re.compile(r"\bblowgun\b", re.I),
          "a long dark wooden blowpipe, a hollow tube to blow darts through"),
    (re.compile(r"\bbagpipes?\b", re.I),
          "a single set of bagpipes laid flat on a plain surface: an inflated tartan bag with three long drones and a chanter rising from it"),
    (re.compile(r"\bpipes? of\b", re.I),
          "a set of reed pipes: hollow reed tubes of different lengths bound with cord, a "
          "mouthpiece at one end, the object alone in frame"),
    (re.compile(r"\blonghorn\b|\bwar horn\b|\bhorn of\b|\bhunting horn\b", re.I),
          "a long curved brass horn banded with metal rings, a mouthpiece at the narrow end"),
    (re.compile(r"\bhand\s?axes?\b", re.I),
          "two small iron handaxes with wooden hafts, lying side by side on a plain surface"),
    (re.compile(r"\brelics?\b|\bmedallions?\b|\bholy symbol\b", re.I),
          "a small gilded medallion of a holy symbol on a short chain, laid flat"),
    (re.compile(r"\bsheaths?\b|\bscabbards?\b", re.I),
          "an empty slim leather sheath with a belt loop, on a plain surface"),
    (re.compile(r"\bpearls?\b", re.I),
          "five loose round lustrous pearls on a plain surface"),
    (re.compile(r"\bdowsing\b", re.I),
          "a forked hazel branch with two prongs, bark stripped, standing upright"),
    (re.compile(r"\bstar charm\b", re.I),
          "six smooth river stones bound with cord into a star shape"),
    (re.compile(r"\bnets?\b", re.I),
          "a rope net spread flat with weighted edges on the ground"),
    (re.compile(r"\bsnow ?boots?\b|\bboots?\b", re.I),
          "a pair of fur-lined boots with wooden snowshoe frames, empty, side by side"),
    (re.compile(r"\bbands?\b", re.I),
          "a single gold band ring set with small diamonds, empty, on a plain surface"),
    (re.compile(r"\bturbans?\b", re.I),
          "a folded cloth turban, empty, on a plain surface"),
    (re.compile(r"\bnecklace of teeth\b|\bteeth\b", re.I),
          "a necklace of strung pointed teeth on a plain surface"),
    (re.compile(r"\bkestrel\b|\bbird charm\b", re.I),
          "a small translucent pale glass bird, ghostly and translucent, on a plain surface"),
    (re.compile(r"\bboats?\b|\browboats?\b|\bdinghies?\b", re.I),
          "a small open rowing boat with two oars in oarlocks, empty"),
    (re.compile(r"\bclematis\b", re.I),
          "a single steel blade with carved flowering vines around its guard"),
    (re.compile(r"\bsending stones?\b", re.I),
          "a pair of smooth matching grey stones carved with the same rune, side by side"),
    (re.compile(r"\bmoon helmet\b", re.I),
          "a helm of clear transparent metal with a crescent crest, empty"),
    (re.compile(r"\bwalking sticks?\b|\bcane\b", re.I),
          "a single wooden walking stick with a curved handle and a brass ferrule"),
    (re.compile(r"\bchisels?\b", re.I),
          "a steel chisel with a wooden handle and a flat bevelled cutting edge"),
    (re.compile(r"\bfangs?\b|\btooth\b", re.I),
          "a single curved ivory fang, polished, laid on a plain surface"),
    (re.compile(r"\bmanuals?\b|\blibrams?\b|\bcodex\b", re.I),
          "a bound manuscript with a tooled leather cover, closed"),
    (re.compile(r"\bpariah'?s shield\b", re.I),
          "a round metal shield whose face carries a carved sorrowful human face in relief"),
    (re.compile(r"\bshields?\b", re.I),
          "a round steel shield with a plain rim and a central boss"),
    (re.compile(r"\bhand drum\b|\blonghorn\b|\bhorn of\b|"
                r"\binstrument of the bards\b", re.I),
          "a wooden musical instrument with binding, keys or a drum skin, made to be played"),
    (re.compile(r"\bpipe[- ]?weed\b|\bpipe\b(?!s)", re.I),
          "a carved wooden smoking pipe with a long stem and a small bowl"),
    (re.compile(r"\bbell\b", re.I),
          "a small bronze hand bell with a looped handle"),
    (re.compile(r"\blamp\b", re.I),
          "an iron oil lamp with a hinged lid and a burning wick"),
    (re.compile(r"\blantern\b", re.I),
          "a lantern of hinged iron and horn panes with a candle inside"),
    (re.compile(r"\btorch\b|\bcandle\b", re.I),
          "a wooden torch with a pitch-soaked burning head"),
    (re.compile(r"\bwaterskin\b|\bwineskin\b", re.I),
          "a bulging leather flask with a narrow stoppered neck and a wooden spout, hung from a shoulder strap"),
    (re.compile(r"\bsaddlebags?\b", re.I),
          "a pair of worn leather saddlebags with buckled flaps"),
    (re.compile(r"\bbackpack\b|\bpriest'?s pack\b|\bexplorer'?s pack\b|\bdungeoneer'?s pack\b", re.I),
          "a leather pack with straps, buckles and a bedroll tied on top"),
    (re.compile(r"\bbridles?\b|\bbit and bridle\b|\bhalters?\b", re.I),
          "a leather bridle with an iron bit and reins hanging on a plain peg, isolated on a plain blank grey background in soft even painted light"),
    (re.compile(r"\bhorseshoes?\b", re.I),
          "a set of four iron horseshoes with nail holes, the shoes alone in frame"),
    (re.compile(r"\bsaddles?\b|\btack\b", re.I),
          "a leather saddle with stirrups and girth straps"),
    (re.compile(r"\bwaters?kin\b|\bwater, fresh\b", re.I),
          "a leather waterskin and a wooden cup of clear water"),
    (re.compile(r"\bnet\b", re.I),
          "a wide rope mesh net with weighted edges, spread flat"),
    (re.compile(r"\blasso\b", re.I),
          "a coiled rope with a running loop at one end"),
    (re.compile(r"\bpistols?\b|\bmuskets?\b", re.I),
     "a wooden-stocked flintlock hand cannon with a brass barrel and a carved grip"),
    (re.compile(r"\bplate\b|\bhalf-plate\b|\bbreastplate\b", re.I),
     "an empty suit of riveted steel plate armour, isolated on a plain blank grey background in soft even painted light"),
    (re.compile(r"\bbelt of [a-z ]*giant strength\b", re.I),
     "a broad studded leather belt with a heavy metal buckle, coiled and empty"),
    (re.compile(r"\bthrower\b|\bwarhammer\b", re.I),
     "a heavy steel hammer with an engraved head and a short wooden haft, laid flat on a plain blank grey background"),
    (re.compile(r"\blenses?\b|\beyes of the (?:eagle|owl)\b", re.I),
     "a pair of round crystal lenses in brass frames on a slim bronze bridge, on a plain blank grey background, soft even painted light"),
    (re.compile(r"\bspyglass\b", re.I),
          "a brass telescope of two sliding tubes with leather binding"),
    (re.compile(r"\bspectacles\b|\beyeglasses\b", re.I),
          "a pair of small round brass-rimmed spectacles"),
    (re.compile(r"\bsignal whistle\b|\bwhistle\b", re.I),
          "a small rounded brass body the size of a thumb with a flat mouthpiece and a tiny air window, on a short cord"),
    (re.compile(r"\bpick,? miner'?s\b|\bminer'?s pick\b", re.I),
          "a wooden haft carrying a narrow pointed iron spike, set crosswise at the top of the haft"),
    (re.compile(r"\bsledge\b|\bmaul\b|\bhammer\b", re.I),
          "a heavy iron hammer head on a wooden haft"),
    (re.compile(r"\bportable ram\b|\bram,? portable\b|\bbattering ram\b", re.I),
          "a heavy timber beam with an iron-shod head, hung by ropes in a wooden frame, the beam alone"),
    (re.compile(r"\bmace\b", re.I),
          "a short hafted weapon with a flanged iron head"),
    (re.compile(r"\bgreat ?club\b|\bclub\b|\bcudgel\b", re.I),
          "a thick knotted wooden club"),
    (re.compile(r"\bquarterstaff\b|\bwooden staff\b", re.I),
          "a bare unadorned wooden pole with plain iron ferrules at the ends, laid flat on a plain surface"),
    (re.compile(r"\bsickle\b|\bscythe\b", re.I),
          "a short curved blade the length of a hand hooking back over a short wooden handle"),
    (re.compile(r"\bpikes?\b", re.I),
          "a very long ash pike shaft taller than a man, a small steel head and a butt spike"),
    (re.compile(r"\btrident\b", re.I),
          "a trident polearm: a long ash haft with three sharp parallel steel prongs at the top"),
    (re.compile(r"\bwarhammer\b|\bbroadsword\b|\bbastard sword\b", re.I),
          "a heavy steel weapon with a hardwood haft or grip, forged metal only"),
    (re.compile(r"\bthree-dragon ante\b|\bdice\b|\bplaying cards?\b", re.I),
          "a set of painted pasteboard cards and carved bone dice on a cloth"),
    (re.compile(r"\bhide (?:armou?r|armor)\b|\bhide armour\b", re.I),
          "a suit of hide armour laid out flat on a plain surface: raw hide and fur panels"),
    (re.compile(r"\bpadded (?:armou?r|armor)\b", re.I),
          "a suit of padded armour of thick stitched quilted cloth panels, laid out flat, isolated on a plain blank grey background"),
    (re.compile(r"\bdwarven plate\b|\bhalf-plate\b|\bbreastplates?\b|\bplate armour\b", re.I),
          "a fitted steel breastplate with riveted lames and shoulder guards, empty"),
    (re.compile(r"\bspears?\b|\bpolearm\b", re.I),
          "a long wooden shaft with a leaf-shaped iron spearhead"),
    (re.compile(r"\bbelt of .*strength\b|\bbelt\b", re.I),
          "a broad leather belt with a heavy studded metal buckle"),
    (re.compile(r"\bcloak\b|\brobes?\b|\braiment\b|\bclothes\b|\bturban\b", re.I),
          "a folded hooded cloth garment with a clasp"),
    (re.compile(r"\bheadbands?\b|\bcirclets?\b", re.I),
          "a slim plain silver circlet band, empty, the object alone in frame"),
    (re.compile(r"\bhelms?\b|\bhelmets?\b|\bheadband\b|\bturban\b|\bcap\b|\bhat\b", re.I),
     "a single metal or leather headpiece with straps, empty"),
    (re.compile(r"\bboots?\b|\bsnowboots?\b|\bshoes?\b", re.I),
          "a pair of empty leather boots standing side by side"),
    (re.compile(r"\bgauntlets?\b|\bgloves?\b|\bbracers?\b", re.I),
          "a pair of empty leather and iron arm guards"),
    (re.compile(r"\bpelts?\b|\bfurs?\b|\bwool\b|\bclothes, (?:spring|fall)\b", re.I),
          "a folded animal pelt with the fur showing"),
    (re.compile(r"\bapparatus of the crab\b", re.I),
          "a sealed iron barrel with brass fittings, riveted bands, small hatches and jointed legs"),
    (re.compile(r"\bfeather token\b", re.I),
          "a small carved feather-shaped charm of ivory on a cord"),
    (re.compile(r"\bhunting trap\b", re.I),
          "two rows of sharp interlocking iron teeth facing each other, jaws wide open, on a chain"),
    (re.compile(r"\bfigurine of wondrous power\b|\bfigurine\b|\btotem\b", re.I),
          "a small carved stone figurine of a crouching beast on a plain plinth, alone in frame"),
    (re.compile(r"\bsignet ring\b|\bband of\b|\bgold band\b|\bring of\b|\bring\b", re.I),
          "a single metal ring, band or seal ring"),
    (re.compile(r"\brods?\b|\bwands?\b|\bsceptres?\b", re.I),
          "a short carved rod of dark wood and metal"),
    (re.compile(r"\brake\b", re.I),
          "a long wooden handle with a row of blunt iron teeth set crosswise at its end, laid flat on a plain surface"),
    (re.compile(r"\byklwa\b", re.I),
          "a short spear whose blade is a broad flat iron leaf-shape, on a short wooden haft"),
    (re.compile(r"\bstones?\b|\bjewel\b|\bpearls?\b|\bgem\b|\bmoonstone\b|\bcarbuncle\b", re.I),
          "a single polished stone or cut gem with engraved runes"),
    (re.compile(r"\boats?\b|\bration\b|\blembas\b|\bbread\b", re.I),
          "a leaf-wrapped waybread cake lying on a broad green leaf"),
    (re.compile(r"\bhoney\b|\bjams?\b|\bpreserves?\b", re.I),
          "a clay pot of honey with a wooden dipper and a cloth cover"),
    (re.compile(r"\bpoison\b|\bantitoxin\b|\boil\b|\bacid\b|\balchemist'?s fire\b|\bointment\b|"
                r"\bpotions?\b|\bphilters?\b|\belixirs?\b", re.I),
          "a small glass vial or clay flask of liquid with a sealed stopper, one object"),
    (re.compile(r"\bfireworks?\b|\bsparklers?\b", re.I),
          "a bundle of rolled paper fireworks with a paper fuse"),
    (re.compile(r"\blances?\b", re.I),
          "a long heavy wooden lance with a steel tip and a flared hand guard"),
    (re.compile(r"\blongbows?\b|\bshortbows?\b|\bbows?\b", re.I),
          "a tall yew bow stave with a braided linen string"),
    (re.compile(r"\bsling\b", re.I),
          "a leather sling pouch on two braided cords"),
    (re.compile(r"\bspikes?\b", re.I),
          "a single tapering iron spike with a flat head"),
    (re.compile(r"\bsled\b|\bsledge\b|\bcart\b|\bcoach\b|\bcab\b|\bwagon\b", re.I),
          "an empty wooden cart or sledge with spoked or bladed runners"),
    (re.compile(r"\banimal feed\b|\bfeed\b|\boats?\b|\bgrain\b", re.I),
          "a burlap sack of grain spilling oats beside a wooden bucket"),
    (re.compile(r"\bink\b", re.I),
          "a small glass ink bottle with a cork stopper and a trimmed quill"),
    (re.compile(r"\benergy cell\b", re.I),
          "a sealed brass and glass power cell with glowing green contacts and riveted bands"),
    (re.compile(r"\broot\b", re.I),
          "a gnarled dried root with knotted fibres"),
    (re.compile(r"\bleaf\b|\bleaves\b", re.I),
          "a handful of dried green leaves tied with twine"),
    (re.compile(r"\bberr(?:y|ies)\b", re.I),
          "a small pile of dark ripe berries on a folded cloth"),
    (re.compile(r"\bfruit\b", re.I),
          "a single round ripe fruit with a short stalk and a leaf"),
    (re.compile(r"\bhide\b", re.I),
          "a folded tanned animal hide"),
)

#: Cues for the records whose NAME names nothing the shelf can draw, written after the residue pass
#: closed 167 of 266 tiles: 50 open records still had no shape cue at all, so their prompt was the bare
#: "Fantasy object: <name>." and the model free-filled from the noun. The evidence is the count, not a
#: guess — `item_cue(prompt_name(name))` returning None for a record is the whole test.
#:
#: These are consulted BEFORE ITEM_CUES, and each pattern names one record or one rename target rather
#: than a category, so a broad fallback cannot swallow them. Two rules learned writing them:
#:
#:   1. A rename can orphan a cue. "Raging Lust (Philter)" was renamed to "Raging Lust" and the word the
#:      philter cue matched went with it, so the record fell out of the cue table entirely — keep the
#:      load-bearing word in the replacement (test_the_rename_targets_still_reach_a_cue).
#:   2. A cue must not be written from the name alone. Records whose source description is a stub
#:      ("Yahcha. Standard adventuring gear worth 1 gp.") get no cue here: inventing an object for them
#:      is a product decision, and they sit in that report category instead.
ITEM_CUES_EXTRA = (
    #: The first draft of this table led with the record's noun and described it the way the source text
    #: talks about it - plural, and in situ ("a pewter mug, a small loaf of bread and a wedge of cheese on
    #: a plain board"). Judged at seed 99 that produced the two failure classes the table was written to
    #: prevent: the model drew N separate copies wherever a cue named a count ("five gems" -> six ornaments
    #: in a grid, "twenty-two beads" -> thirty, "three masks" -> four, "a set of toys" -> eleven scattered),
    #: and it built the scene the cue implied (a bath tub in a room with a wall and a floor, a boat on open
    #: water, bread on a table). So every cue below is written as ONE object, with no count, nothing beside
    #: it and no surface named - the count lives in the sentence about it, not in a number the sampler can
    #: draw, and "beside"/"on a board" were the ground instructions, not object descriptions.
    # gear and weapons whose names are filing labels
    (re.compile(r"staff fashioned from|single branch of pale white wood|pale wooden staff", re.I),
          "one long straight smooth staff of pale white wood"),
    (re.compile(r"double[- ]bladed|double-ended scimitar|double-ended blade", re.I),
          "one weapon: a long wooden grip with a curved blade at each end of it, one object"),
    (re.compile(r"ramhorn|curved horn", re.I),
          "one single curved horn of dark polished horn with a metal band at its base"),
    (re.compile(r"^\s*ram\s*$|battering ram", re.I),
          "one iron-shod wooden battering ram head with a chain"),
    (re.compile(r"gambeson|quilted cloth", re.I),
          "one thick quilted cloth gambeson, empty and laid out flat, sleeves spread"),
    (re.compile(r"\btambourine\b", re.I),
          "one shallow round tambourine, a frame drum with small metal discs set into its rim"),
    (re.compile(r"rain catcher|hide water funnel", re.I),
          "one wide hide funnel stretched over a wooden hoop, laid out flat"),
    (re.compile(r"ox cart", re.I),
          "one empty wooden ox cart with two spoked wheels and a yoke"),
    (re.compile(r"rowing boat", re.I),
          "one small empty wooden rowing boat with two oars, hull only"),
    (re.compile(r"bath tub|wooden tub", re.I),
          "one deep round wooden tub of staves bound with iron hoops"),
    (re.compile(r"saddled pony", re.I),
          "one small pony wearing a saddle and bridle"),
    (re.compile(r"carved wooden toys|wooden toy box", re.I),
          "one open wooden toy box with small carved toys inside"),
    # the five living tiers, one object each: the tier shows in the object, not in a spread of props
    (re.compile(r"bare wooden bowl|\bwooden bowl\b", re.I),
          "one plain wooden bowl, coarse and unadorned"),
    (re.compile(r"pewter mug", re.I),
          "one pewter mug with a simple ringed handle"),
    (re.compile(r"soldier's kit|sword belt", re.I),
          "one worn leather sword belt with a plain brass buckle"),
    (re.compile(r"silver goblet", re.I),
          "one silver goblet with a plain rim"),
    (re.compile(r"gilded goblet", re.I),
          "one gilded goblet with a finely patterned rim"),
    # clothing, ammunition, named weapons and the rest of the residue
    (re.compile(r"fine elven clothing|folded elven tunic", re.I),
          "one folded elven tunic of fine cloth with leaf embroidery, laid out flat and empty"),
    (re.compile(r"birding arrow|blunt-tipped arrow", re.I),
          "one single arrow with grey fletchings and a small blunt rounded head"),
    (re.compile(r"blade of arahel", re.I),
          "one long straight sword with a keen blue-grey blade and a leather-wrapped grip"),
    (re.compile(r"dragongleam|mithral-banded spear", re.I),
          "one spear with a slim blade and a band of inlaid mithral"),
    (re.compile(r"dragonguard|dragon-motif breastplate", re.I),
          "one steel breastplate, a curved chest plate with a neck opening and armholes, gold dragon motif"),
    (re.compile(r"raging lust", re.I),
          "one small upright glass vial with a wax-sealed stopper, a single object"),
    (re.compile(r"lash of shadows", re.I),
          "one whip of dark scaled leather with a tapering lash and a small knotted tip"),
    (re.compile(r"mind lash", re.I),
          "one slim whip of grey-green leather with a tapered barbed tip"),
    (re.compile(r"moodmark paint", re.I),
          "one small clay jar with a cork stopper, filled with thick black paint"),
    (re.compile(r"moon through the trees|river-stone star", re.I),
          "one star pendant of polished river stones bound at the centre with cord"),
    (re.compile(r"will of the talon|war pick|dragon-head war pick", re.I),
          "one gold war pick, a slender steel head on a short haft with small gems set along it"),
    (re.compile(r"wraithstones", re.I),
          "one dark stone carved into the shape of a small animal"),
    (re.compile(r"painted gold masks|gold beak mask", re.I),
          "one small gold mask with a short hooked beak and painted feather markings"),
    (re.compile(r"chrysoprase", re.I),
          "one necklace strung with small green chrysoprase beads"),
    (re.compile(r"illusory tower", re.I),
          "one tall tower of transparent glassy stone with a spiral stair inside it"),
    (re.compile(r"ward against wild appetites|tooth ward", re.I),
          "one strand of animal teeth threaded on a leather thong"),
    (re.compile(r"dragon-bane|ancient elven sword", re.I),
          "one ancient rune-etched elven longsword with dragon motifs on the blade"),
    (re.compile(r"house stross insignia|faded cloth wing patch", re.I),
          "one torn faded scrap of cloth with dark wings embroidered on it"),
    (re.compile(r"banner of the house", re.I),
          "one white cloth banner on a wooden crossbar bearing a heraldic device"),
    (re.compile(r"runes of protection|runed breastplate", re.I),
          "one steel breastplate covered in rows of angular carved dwarven rune characters"),
    (re.compile(r"\bmoruin\b", re.I),
          "one graceful elven longbow of pale golden wood with a fine silver-inlaid grip"),
    (re.compile(r"horrid fetish", re.I),
          "one small leathery doll-like fetish with a bloated leering face and matted hair"),
    (re.compile(r"ice magic", re.I),
          "one worn leather-bound spellbook with icy-blue marks on its cover"),
    (re.compile(r"eye of baba yaga|four eyes", re.I),
          "one glassy orb with a small glassy eye on each of its four faces"),
    (re.compile(r"regalia of the crawling fey|crawling fey", re.I),
          "one slender mithral crown of interlaced leaves and spider motifs"),
    # rename targets that reached no cue at all - the rename had dropped the word the cue matched
    (re.compile(r"ghostly glass bird", re.I),
          "one small translucent glass bird ornament with a faint inner glow"),
    (re.compile(r"short stabbing blade", re.I),
          "one short single-edged stabbing blade with a wrapped leather grip"),
    (re.compile(r"timber battering beam", re.I),
          "one heavy timber battering beam with iron-shod ends and two iron carrying rings"),
    (re.compile(r"steel jaw spring trap", re.I),
          "one steel jaw spring trap with toothed jaws, a pressure plate and a chain"),
)


#: The wrong readings measured on the same audit, as NEGATIVES. The positive cue says what the object
#: is; this says what the model keeps drawing instead. Read `item_negative()` for why both are needed —
#: the short version is that "no plate" inside the positive prompt is not a ban, it is a mention.
ITEM_NEGATIVES = (
    (re.compile(r"\bsling bullet|\bbullets?\b", re.I),
     "pointed tip, conical bullet, rifle round, cartridge, projectile"),
    (re.compile(r"\bplate\b|\bhalf-plate\b|\bbreastplate\b", re.I),
     "wearer, body, mannequin, face, hands, legs, person"),
    (re.compile(r"\bbelt of [a-z ]*giant strength\b|\bbelts?\b", re.I),
     "giant, face, head, torso, waist, hips, wearer, person"),
    (re.compile(r"\bthrower\b|\bwarhammer\b", re.I),
     "dwarf, person, hands, helmet, skull, armour, face"),
    (re.compile(r"\beyes of the eagle\b", re.I),
     "eagle, bird, beak, feathers, head, animal"),
    (re.compile(r"\bring[- ]?mail\b|\bchain\s*mail\b|\bchainmail\b|\bhauberk\b|\bchain shirt\b|"
                r"\belven chain\b|\bmithral\b|\bm(?:ail)\b", re.I),
     "plate armour, metal pauldrons, jewellery ring, gold band, gemstones, chain necklace, "
     "cloth shirt"),
    (re.compile(r"\barmou?r\b|\bbreastplate\b|\bhide\b|\bpadded\b|\bhalf-plate\b|\bcloak\b|"
                r"\brobes?\b|\braiment\b|\bclothes\b|\bturban\b|\bpelts?\b|\bfurs?\b|\bbelts?\b|"
                r"\bboots?\b|\bgauntlets?\b|\bgloves?\b", re.I),
     "polished steel plate, riveted plackart, wearer, body, mannequin, face, hands, legs"),
    (re.compile(r"\bbell\b", re.I),
     "cathedral bell, church bell, wheeled yoke, cart, wagon, machinery"),
    (re.compile(r"\blamps?\b|\blanterns?\b|\btorch\b|\bcandles?\b", re.I),
     "electric lamp, light bulb, glass bulb, screw socket, power cord, plug, wall socket, chandelier"),
    (re.compile(r"\bammunition\b|\barrows?\b|\bquarrels?\b|\bbolts?\b|\bneedles?\b|\bbullets?\b|"
                r"\bdarts?\b|\bshaft\b", re.I),
     "brass cartridge, bullet casing, primer, jacketed bullet, metal round, shell casing"),
    (re.compile(r"\bbows?\b", re.I),
     "compound bow, metal riser, sight pin, scope, firearm, crossbow"),
    (re.compile(r"\bpistols?\b|\bmuskets?\b|\brifles?\b", re.I),
     "modern handgun, revolver, cylinder, automatic pistol, assault rifle, telescopic sight"),
    (re.compile(r"\bpick\b|\bminer'?s\b|\bpry bar\b|\bgrappling\b", re.I),
     "gear wheel, cog, toothed wheel, machine part, engine, plumbing, spade, shovel, flat blade"),
    (re.compile(r"\bink\b", re.I),
     "screw cap, ribbed cap, printed label, plastic bottle, modern packaging"),
    (re.compile(r"\bnet\b", re.I),
     "landing net, fishing net frame, rigid hoop, long handle, butterfly net"),
    (re.compile(r"\bwhistles?\b", re.I),
     "flared bore, engraved cylinder, bugle, telescope, horn, trumpet, plumbing"),
    (re.compile(r"\bsickles?\b|\bscythe\b", re.I),
     "double blade, two blades, glaive, giant blade, polearm"),
    (re.compile(r"\btridents?\b", re.I),
     "table fork, dining fork, cutlery, tines, two prongs, crescent, openwork ring"),
    (re.compile(r"\bbattering ram\b|\bportable ram\b", re.I),
     "sheep, ram, goat, horns, wool, animal, livestock"),
    (re.compile(r"\bmace\b|\bclub\b|\bcudgel\b|\bquarterstaff\b|\bwalking stick\b|\bwarhammer\b", re.I),
     "sword, blade, crossguard, axe, metal finial, spearhead, carved collar, ornate metal head"),
    (re.compile(r"\blances?\b|\bpikes?\b|\bspears?\b|\bglaive\b|\btrident\b|\bhalberd\b", re.I),
     "sword, short blade, dagger, crossguard, club"),
    (re.compile(r"\bhunting trap\b|\btrap\b", re.I),
     "spoked wheel, gear wheel, hub, rim, disc, wooden box, chest, crate"),
    (re.compile(r"\bvehicles?\b|\bcoach\b|\bcab\b|\bcart\b|\bwagon\b|\bsled\b|\bboat\b|\bship\b", re.I),
     "motor truck, motor car, motorboat, engine, exhaust, pneumatic tyre, smokestack, "
     "modern vehicle"),
    (re.compile(r"\bpotions?\b|\bphilters?\b|\belixirs?\b|\boils?\b|\bacid\b|\bpoison\b|\bointment\b|"
                r"\bflask\b|\bvials?\b", re.I),
     "screw cap, ribbed cap, printed label, plastic bottle, jerrycan, syringe, skull, bones, animal, creature"),
    (re.compile(r"\bhelms?\b|\bhelmets?\b|\bheadbands?\b|\bcaps?\b|\bturbans?\b|\bhats?\b", re.I),
     "face, head, wearer, person, portrait, eyes, nose, crown, hair"),
    (re.compile(r"\bshields?\b", re.I),
     "kite shield, heater shield, tower shield, heraldic charge"),
    (re.compile(r"\bclothes\b|\bcloak\b|\brobes?\b|\braiment\b|\btraveller'?s\b|\btraveler'?s\b", re.I),
     "zip, zipper, press stud, parka, cargo trousers, hiking boots, modern rucksack"),
    (re.compile(r"\bwaterskins?\b|\bwineskins?\b|\bsaddlebags?\b|\bbackpacks?\b", re.I),
     "satchel, handbag, purse, bag with a handle, D-ring, armour, cuirass, torso"),
    (re.compile(r"\bpipes?\b|\bbagpipes?\b|\bdrum\b|\blonghorn\b", re.I),
     "plumbing, barrel, drum, machinery, elbow joint, tap, drain, chain, trumpet"),
    (re.compile(r"\bbridles?\b|\bbit and bridle\b|\bhalters?\b", re.I),
     "horse, pony, muzzle, mane, ears, nostrils, rider, saddle"),
    (re.compile(r"\bscrolls?\b", re.I),
     "treasure chest, jewellery, gemstone, gold ring, amulet"),
    (re.compile(r"\brings?\b|\bbands?\b", re.I),
     "person, woman, man, hand, finger, wearer, water, splash, wave, ripple"),
    (re.compile(r"\bapparatus of the crab\b", re.I),
     "giant crab, live crab, sea creature, animal, armour"),
    (re.compile(r"\bprosthetic limb\b|\blimb\b", re.I),
     "two hands, extra fingers, duplicate limbs, human skin"),
    (re.compile(r"\bspies'? murmurs?\b|\bmurmur\b", re.I),
     "war helm, skull mask, face, full helmet, horned helmet"),
    (re.compile(r"\bsaddles?\b|\btack\b|\bhorseshoes?\b", re.I),
     "horse, hoof, leg, rider, cowboy, saddle, stirrup"),
    (re.compile(r"\bfigurines?\b|\btotems?\b|\bstatuettes?\b", re.I),
     "person, king, human, face, hands, crown, portrait"),
    (re.compile(r"\bstones?\b|\bgems?\b|\bjewels?\b|\bpearls?\b", re.I),
     "jewellery box, necklace, crown, treasure hoard"),
    (re.compile(r"\brods?\b|\bwands?\b|\bsceptres?\b", re.I),
     "person, hand, figure, scroll, staff"),
)

#: Words that make a snippet a rules line: ability/stat abbreviations, dice, coin and weight units, and
#: the weapon-property vocabulary. Deliberately narrow — "light" and "heavy" alone are ordinary English
#: in a real description, so the units and the abbreviations carry the decision.
_RULES_TOKEN = re.compile(
    r"^(ac|hp|dc|str|dex|con|int|wis|cha)$|"
    r"^\d+d\d+$|^\d+(\.\d+)?$|^(lb|gp|sp|cp|ft)\.?$|"
    r"^(hit|hits|point|points|advantage|disadvantage|check|checks|save|saving|requires|"
    r"proficiency|bludgeoning|piercing|slashing|finesse|versatile|ammunition|athletics|"
    # Field labels and rules vocabulary measured on the item shelf: "Type: Ring-mail.
    # Craftsmanship: Dwarven. Qualities: ..." scored below the share and went to the model as a
    # visual tail, which is how a mail coat was drawn as a finger ring.
    r"type|craftsmanship|qualities|rarity|attunement|charges?|modifier|rolls?)$", re.I)

#: A snippet that OPENS with a stat field label is a record's rules line whatever its share: there is no
#: reading of "Type: Ring-mail. Craftsmanship: Dwarven." that describes an object's shape.
_STAT_FIELD = re.compile(r"^\s*(?:type|craftsmanship|qualities|rarity|armou?r|weapon|wondrous item)\s*:",
                         re.I)

#: The same type line, written as prose. Measured on the batch-01..10 audit residues: the magic-item
#: summaries open "Wondrous item, legendary This item first appears to be a Large sealed iron barrel…",
#: "Weapon (arrow), very rare An arrow of slaying is a magic weapon meant to slay…", "Potion, uncommon
#: When you drink this potion…". The comma form carries no colon, so the rules test above waved it
#: through and the model received a category and a rarity where a shape belongs — the apparatus came
#: out as a live giant crab, the arrow of slaying as a polearm blade.
_TYPE_LINE = re.compile(
    r"^\s*(?:wondrous items?|weapons?|armou?rs?|potions?|scrolls?|staffs?|staves|rods?|wands?|rings?|"
    r"ammunition|shields?|wondrous)\b[^.]{0,48}?"
    r"\b(?:common|uncommon|rare|very rare|legendary|artifact|varies)\b", re.I)

#: Second-person address. A statement of an object's SHAPE never tells the reader what they can do;
#: rules and story text does it constantly ("You can use an action…", "you must be proficient…"),
#: and that reading is what puts a wearer, a driver or a crowd into a picture of a rope.
_SECOND_PERSON = re.compile(r"\b(?:you|your|yours|yourself)\b", re.I)

#: Hints that a snippet is about a scene rather than the object: it names a wearer doing something with
#: the item. Kept to verbs that only make sense of a person, so real descriptions pass untouched.
_USER_VERB = re.compile(r"\b(?:wears?|wearing|wore|wield\w*|holds?|holding|carries|carrying|drinks?|"
                        r"wears?|rides?|riding|dons?|strap\w* on)\b", re.I)


def snippet_is_type_line(snippet: str) -> bool:
    """True when the snippet opens with a category-and-rarity line rather than a description."""
    return bool(_TYPE_LINE.match((snippet or "").strip()))


def snippet_is_second_person(snippet: str) -> bool:
    """True when the snippet addresses the reader (rules/story prose), so it must not steer the art."""
    return bool(_SECOND_PERSON.search(snippet or "")) or bool(_USER_VERB.search(snippet or ""))


def snippet_is_mechanics(snippet: str, share: float = 0.34) -> bool:
    """True when the snippet is mostly rules text, so it must not be used as a visual tail.

    A share rather than a single hit: descriptions legitimately mention a weight or an AC in passing
    ("a shield of blackened steel, 6 lb."), and dropping those would throw away real description.
    """
    words = [w.strip(".,;:()!?\"'") for w in (snippet or "").split()]
    words = [w for w in words if w]
    if len(words) < 3:
        return False
    if _STAT_FIELD.match(snippet or ""):
        return True
    hits = sum(1 for w in words if _RULES_TOKEN.match(w))
    return hits / len(words) >= share


#: Words that cannot end a sentence: a capped snippet that stops on one of these is a severed clause,
#: and a diffusion model reads the fragment as damage. Measured case: the Arkenstone's tail ended
#: "...Named the Heart of the Mountain, the." — the "A globe with a thousand facets" that the audit
#: judged the tile against never reached the model.
_DANGLING = {
    "the", "a", "an", "of", "and", "or", "but", "with", "without", "in", "on", "at", "to", "for", "by",
    "from", "as", "that", "which", "who", "whose", "its", "his", "her", "their", "is", "are", "was",
    "were", "be", "been", "into", "over", "under", "than", "then", "when", "while",
}


def _trim_tail(snippet: str, cap: int = 15) -> str:
    """The visual tail: at most `cap` words, cut back to a sentence end rather than mid-clause."""
    words = (snippet or "").split()
    if len(words) <= cap:
        return " ".join(words)
    cut = " ".join(words[:cap])
    last = cut.rstrip(".,;:!?\"'").rsplit(" ", 1)[-1].lower()
    if cut[-1] not in ".!?" or last in _DANGLING:
        # Prefer the last complete sentence inside the cap; otherwise drop the dangling words only.
        for sep in (". ", "! ", "? "):
            j = cut.rfind(sep)
            if j > 0:
                return cut[:j + 1]
        while cut and cut.rsplit(" ", 1)[-1].rstrip(".,;:!?\"'").lower() in _DANGLING:
            cut = cut.rsplit(" ", 1)[0]
    return cut


#: Family bans are OFF by default. A controlled A/B at this shelf's own settings (CFG 2.0, 7 steps,
#: turbo SDXL) showed the appended family bans LEAKING as suggestions: the padded-cloth armour whose
#: family banned "polished steel plate" came back as polished gilded steel plate, and the trap whose
#: family banned "spoked wheel, hub, rim, disc" came back as exactly that riveted drum with a hub. With
#: the family bans removed, the same prompt drew quilted padded cloth and a ring frame without the drum.
#: Two of three pairs moved the right way; the third only changed framing, so the default is off.
#: COMFY_NEGATIVE still bans people, portraits, modern clothing, cars and the rest. Set
#: ITEM_NEGATIVE_FAMILIES=1 (or pass families=True) to append the family bans again.
ITEM_NEGATIVE_FAMILIES = os.environ.get("ITEM_NEGATIVE_FAMILIES", "") not in ("", "0")


def item_negative(name: str, base: str | None = None, families: bool = False) -> str:
    """The ordinary item bans plus the wrong readings THIS object's name has actually produced.

    A positive cue is not always enough. "Ring Mail" carries the cue "a mail coat of thousands of
    interlocking silver rings, no plate, not a finger ring" and still came back as a polished plate
    harness; "+1 Mithral Chain Shirt" carries "a sleeveless tunic of thousands of interlocking iron
    rings" and came back as a navy cloth shirt hung with gold chains. The model follows the noun's
    prior and reads a "no X" clause inside the positive prompt as X. Negation is the mechanism that
    works (see COMFY_NEGATIVE), so each family that failed this way names its wrong readings here and
    they are appended to the standard item bans rather than replacing them.

    Kept to a dozen words per entry: the negative has its own 77-token window, and a longer list
    starts crowding out the bans that already work.
    """
    from services.portraits import COMFY_NEGATIVE
    base = base or COMFY_NEGATIVE
    if not (families or ITEM_NEGATIVE_FAMILIES):
        return base
    for pattern, terms in ITEM_NEGATIVES:
        if pattern.search(name or ""):
            return f"{base}, {terms}"
    return base


def item_cue(name: str) -> str | None:
    """The ordinary shape of the object a gear record names, or None when the name needs no help."""
    # The record-specific cues first: they are narrower than the category patterns below.
    for pattern, description in ITEM_CUES_EXTRA + ITEM_CUES:
        if pattern.search(name or ""):
            return description
    return None


#: Records whose NAME outranks any shape clause, so the prompt's copy of the name is rewritten.
#: A diffusion model reads the noun at the head of the prompt first, and where the name carries a
#: different object the cue loses: "Silver Ring-mail of Girion" came back as a finger RING under every
#: cue wording tried (the shelf's own tile is a ring for the same reason), and "The Arkenstone (Heart of
#: the Mountain)" came back as a HEART under "a large round faceted white gemstone". The replacement
#: uses the record's own words for what the object is - it renames nothing in the database.
_NAME_OVERRIDES = {
    "dwarven plate": "Plate Armor",
    "dwarven thrower": "Throwing Hammer",
    "eyes of the eagle": "Brass-framed Crystal Lenses",
    "hide armor": "Rough Hide and Fur Panels",
    "bravus's yellow turban": "Yellow Turban with Matching Shawl",
    "grandfathers' wisdom": "Necklace of Teeth",
    "spectral kestrel": "Ghostly Glass Bird",
    "spider silk boat": "Small Two-person Rowing Boat",
    "padded": "Quilted Cloth Gambeson",
    "tantan": "Tambourine",
    "land vehicles": "Ox Cart",
    "water vehicles": "Rowing Boat",
    "pony for hire, per day": "Saddled Pony",
    "raging lust (philter)": "Philter of Raging Lust",
    "hot bath": "Wooden Tub",
    "double-bladed scimitar": "Double-ended Blade",
    "birding shaft": "Blunt-tipped Arrow",
    "painted gold masks": "Gold Beak Mask",
    "the eye of baba yaga": "Orb with Four Eyes",
    "ram": "Battering Ram",
    "regalia of the crawling fey": "Mithral Crown of the Crawling Fey",
    "ward against wild appetites": "Tooth Ward Necklace",
    "moon through the trees": "River-stone Star Charm",
    "dragonguard": "Gold Dragon-motif Breastplate",
    "dragon-bane": "Ancient Elven Sword",
    "runes of protection": "Runed Breastplate",
    "yggdrasil net": "Woven Rope Net",
    "clematis-tainted weapon": "Clematis-carved Blade",
    "whelm": "Ancient Hammer",
    "whisper": "Whispering Dagger",
    "cloak of the rat": "Plain Grey Hooded Cloak",
    "gold band set with diamonds": "Gold Ring Set with Diamonds",
    "tale and tooth": "Curved Ivory Tooth",
    "snowshoe rabbit snowboots": "White Fur Snowboots",
    "carbuncle's garnet": "Red Garnet Gem",
    "deadfall and fetch": "Two Handaxes",
    "eyes of the owl": "Paired Crystal Lenses",
    "featherwing": "Feather-inlaid Longbow",
    "gitzla's pokey stabba": "Short Stabbing Blade",
    "keshykiin ilmaa": "Frost Glaive",
    "goblin chisel": "Steel Beak Chisel",
    "nidhogg's tooth": "Curved Ivory Fang",
    "manual of the lesser golem": "Clothbound Manual",
    "stone rake": "Long-handled Iron Rake",
    "kiss of the changebringer": "Gilded Holy Relic",
    "hide armour": "Rough Hide and Fur Panels",
    "fox pelt": "Cured Fur Pelt",
    "sickle": "Hand Sickle",
    "gandalf's torch": "Burning Torch",
    "padded armor": "Quilted Cloth Gambeson",
    "padded armour": "Quilted Cloth Gambeson",
    "pick, miner's": "Mining Spike and Haft",
    "longhorn": "Long Brass War Horn",
    "dwarven half-plate armor": "Half-plate Armor",
    "dancing monkey fruit": "Tropical Green Fruit",
    "quarterstaff": "Plain Wooden Staff",
    "ram, portable": "Timber Battering Beam",
    "hunting trap": "Steel Jaw Spring Trap",
    "three-dragon ante set": "Set of Playing Cards and Dice",
    "signal whistle": "Small brass whistle",
    "potion of animal friendship": "Glass Vial of Potion",
    "sling bullet": "Lead sling balls",
    "ammunition, +1, +2, or +3": "Arrows, +1, +2, or +3",
    "ammunition, +1": "Arrows, +1",
    "ammunition, +2": "Arrows, +2",
    "ammunition, +3": "Arrows, +3",
    "silver ring-mail of girion": "Silver Mail Coat of Girion",
    "the arkenstone (heart of the mountain)": "The Arkenstone",
    "standard of living: poor (per day)": "Wooden Bowl",
    "standard of living: frugal (per day)": "Pewter Mug",
    "standard of living: martial (per day)": "Leather Sword Belt",
    "standard of living: prosperous (per day)": "Silver Goblet",
    "standard of living: rich (per day)": "Gilded Goblet",
    "carved wooden toys": "Wooden Toy Box",
    "dwarven toys": "Wooden Toy Box",
    "ramhorn": "Curved Horn",
    "dragongleam": "Spear",
    "house stross insignia": "Faded Cloth Wing Patch",
    "fine elven clothing": "Folded Elven Tunic",
    "rain catcher": "Hide Water Funnel",
    "will of the talon": "Dragon-head War Pick",
    "staff fashioned from a single branch of pale white wood": "Pale Wooden Staff",
    "double-bladed weapon": "Double-ended Scimitar",
    "ice magic by zadel akgrytan": "Ice Magic Spellbook",
}

#: A trailing parenthetical on an item name is an alias or a filing label ("(Heart of the Mountain)",
#: "(Rhingalad)"), and its nouns compete with the shape clause. Dropped from the prompt only.
_PARENTHETICAL = re.compile(r"\s*\([^)]*\)\s*$")


#: The same lever for a whole family of names: every ranged-weapon ammunition record is arrows or
#: bolts in the rules, but its name reads "Ammunition (range 25/100), loading" and the model draws
#: modern ammunition for it. The parenthetical is a weapon range, so it is kept and only the noun
#: is replaced.
_NAME_PATTERNS = (
    # "Warhammer" is a tabletop brand before it is a noun: its icon is a spiked skull-faced helmet, and a
    # silvered warhammer came back as crescent blades with a central spike. The brand word never reaches
    # the prompt; the weapon noun does.
    (re.compile(r"\bwarhammer\b", re.I), "hammer"),
    (re.compile(r"\bammunition\b", re.I), "arrows"),
)


def prompt_name(name: str) -> str:
    """The name as it goes into the prompt: overrides first, then a trailing alias dropped."""
    key = (name or "").strip().lower()
    if key in _NAME_OVERRIDES:
        return _NAME_OVERRIDES[key]
    # a record like "Quarterstaff (fine)" is the same noun as "Quarterstaff": an override written for the
    # plain noun has to reach it, or the draw keeps the parenthetical variant's own reading
    stripped = _PARENTHETICAL.sub("", name or "").strip().lower()
    if stripped and stripped != key and stripped in _NAME_OVERRIDES:
        return _NAME_OVERRIDES[stripped]
    for pattern, noun in _NAME_PATTERNS:
        m = pattern.search(name or "")
        if m:
            # keep the case of the word being replaced: "Silvered Warhammer" -> "Silvered Hammer"
            word = noun.capitalize() if m.group(0)[:1].isupper() else noun
            replaced = pattern.sub(word, name, count=1)
            if name[:1].isupper():
                replaced = replaced[:1].upper() + replaced[1:]
            return _PARENTHETICAL.sub("", replaced).strip() or replaced.strip()
    return _PARENTHETICAL.sub("", name or "").strip() or (name or "")


#: Which species leads the prompt for a humanoid record: (pattern, lead noun, traits).
#:
#: Only species a reference record actually names are listed, and only from the record's own words —
#: there is no guessing from a name like "Sage". A species is not cosmetic here: the shared negative
#: prompt used to ban "people, humans" outright, so a humanoid record had nothing human left to draw
#: and came back horned and scaled (see COMFY_NEGATIVE_LIVING in services.portraits). The traits clause
#: is what makes the model put the horns DOWN: tieflings and dragonborn keep theirs because they have
#: them, and everyone else is told plainly that there are none. "human form" leads the table so a
#: werewolf's human shape wins over the wolf in its own name.
_CREATURE_STATLINE = re.compile(
    r"^(?:Tiny|Small|Medium|Large|Huge|Gargantuan)\s*,\s*([^,]+)", re.I)

SPECIES_CUES = (
    (re.compile(r"\b(?:human|mortal|true)\s+form\b", re.I),
     "a human", "Ordinary human skin and a plain human face."),
    (re.compile(r"\bhalf[- ]elf\b", re.I),
     "a half-elf", "Smooth skin and slightly pointed ears."),
    (re.compile(r"\bhalf[- ]orc\b", re.I),
     "a half-orc", "Green-grey skin and small lower tusks."),
    (re.compile(r"\bel(?:f|ves|ven|vish)\b", re.I),
     "an elf", "Smooth fair skin and long pointed ears."),
    (re.compile(r"\bdwar(?:f|ves|ven|vish)\b", re.I),
     "a dwarf", "Smooth skin and a long full beard."),
    (re.compile(r"\bgnom(?:e|es|ish)\b", re.I),
     "a gnome", "Smooth skin and a long nose."),
    (re.compile(r"\bhalfling\b", re.I),
     "a halfling", "A small rounded build, curly hair and bare feet."),
    (re.compile(r"\bgoliath\b", re.I),
     "a goliath", "Grey stone-grey skin with dark markings."),
    (re.compile(r"\btiefling\b", re.I),
     "a tiefling", "Human face, small curved brow horns, a thin tail."),
    (re.compile(r"\bdragonborn\b", re.I),
     "a dragonborn", "Scaled reptilian skin, a draconic snout, no hair."),
    (re.compile(r"\b(?:man|men|woman|women)\s+of\b", re.I),
     "a human", "Ordinary human skin and a plain human face."),
    (re.compile(r"\bhumans?\b(?!-)|\bhumanoid\s*\(human\)", re.I),
     "a human", "Ordinary human skin and a plain human face."),
)


def species_cue(text: str) -> tuple[str, str] | None:
    """('a human', traits) when the record's own words name a species, else None.

    "humanoid" on its own is deliberately NOT a match: it demotes the species to a vague adjective and
    the model falls back on its default fantasy face (the measured failure in services.portraits'
    npc_prompt — a dwarf came back slender with pointed ears). A record that says only "humanoid" gets
    no species clause rather than a wrong one.
    """
    for pattern, lead, traits in SPECIES_CUES:
        if pattern.search(text or ""):
            return lead, traits
    return None


# --- what kind of creature the record is ----------------------------------------------------------
# The commonest bestiary failure the audit measured is wrong-kind: a humanoid drawn as a horned demon,
# a beast drawn as a monster, an undead drawn with living skin. species_cue fires only when the record
# names a real species ("human", "goblin") - 45 of the 278 flagged creature tiles - and the other 233
# were left with the name and a pasted stat line, so the model free-associated. That is the item
# shelf's failure before ITEM_CUES, one shelf over. The stat line does state the type, in a fixed shape
# ("Medium, monstrosity, unaligned"), so the type word becomes the clause and the stat line itself is
# dropped: words like "Medium, unaligned" describe a filing label, never a body.
#: SDXL's text encoder truncates at 77 tokens and the SUBJECT is what gets cut, so a prompt longer
#: than this loses the thing it is describing. 48 words at the measured 1.53 tokens/word stays under
#: the window; tests/test_prompt_token_budget.py enforces the same number.
PROMPT_WORD_BUDGET = 48

#: Words a trimmed sentence must not end on — see _fit_creature_prompt.
_DANGLING_WORDS = {"and", "or", "with", "a", "an", "the", "of", "to", "in", "on", "its", "their", "that"}

CREATURE_TYPE_CUES = (
    (re.compile(r"\bswarm\b", re.I),
     ("a swarm: a dense mass of many small creatures filling the frame", "swarm")),
    (re.compile(r"\b(?:beast|animal)\b", re.I),
     ("a natural beast: an ordinary animal of flesh and fur, scale or feather", "beast")),
    (re.compile(r"\bmonstrosity\b", re.I),
     # Deliberately not "claws and fangs": the flagged kruthik is chitinous and insectile, and a clause
     # that dictates anatomy fights the record's own prose instead of steering the model off a person.
     ("a monstrous creature of animal anatomy - chitin, scales, hide or feathers", "monster")),
    (re.compile(r"\bundead\b", re.I),
     ("an undead thing: dead grey flesh, bare bone and tattered grave cloth", "undead creature")),
    (re.compile(r"\bdragon\b", re.I),
     ("a dragon: a scaled reptilian body, a long snouted head, leathery wings, a heavy tail", "dragon")),
    (re.compile(r"\bcelestial\b", re.I),
     ("a celestial: a radiant winged being, luminous and unearthly, robed in light", "celestial")),
    (re.compile(r"\bfiend\b|\bdemon\b|\bdevil\b", re.I),
     ("a fiend: horns, leathery wings, cloven hooves, red or ash-grey skin, cruel features", "fiend")),
    (re.compile(r"\bfey\b|\bfaerie\b", re.I),
     ("a fey creature: delicate and elfin, pale luminous skin, pointed ears, leaves and blossoms "
      "in its dress", "fey creature")),
    (re.compile(r"\belemental\b", re.I),
     ("an elemental: a body of fire, water, air or raw stone", "elemental")),
    (re.compile(r"\booze\b|\bslime\b", re.I),
     ("an ooze: a gelatinous shapeless mass, glistening and translucent", "ooze")),
    (re.compile(r"\bplant\b|\bfungus\b|\bmushroom\b", re.I),
     ("a plant creature: bark, vines, leaves and roots shaped into a body", "plant creature")),
    (re.compile(r"\bgiant\b", re.I),
     ("a giant: a huge heavy humanoid with thick limbs and coarse clothing", "giant")),
    (re.compile(r"\baberration\b", re.I),
     ("an aberration: wrong anatomy, too many eyes, tentacles, twisted asymmetry", "aberration")),
    (re.compile(r"\bvermin\b|\binsect\b|\barachnid\b", re.I),
     ("a vermin: a scuttling chitinous creature of many legs", "vermin")),
    (re.compile(r"\blycanthrope\b|\bwere(?:wolf|bear|boar|rat|tiger)\b", re.I),
     ("a lycanthrope: a hybrid of human and beast, fur over a human frame, clawed hands", "lycanthrope")),
    (re.compile(r"\bhumanoid\b", re.I),
     ("a humanoid of human shape: two arms, two legs, a face, ordinary proportions", "humanoid")),
)


#: The bans that go with each type clause. The rule measured on the item shelf holds on this one: a ban
#: inside the POSITIVE prompt is a mention, not a ban. "Smooth skin, no horns, no tusks" in a human's
#: traits clause came back horned on the pilot - the third time this rule has been proved - so what the
#: creature IS now goes in the prompt and what it must NOT be goes in the negative, where negation is
#: the mechanism.
CREATURE_TYPE_BANS = (
    (re.compile(r"\bswarm\b", re.I), "single large creature"),
    (re.compile(r"\b(?:beast|animal)\b", re.I), "horns, tusks, extra eyes, human face, clothing"),
    (re.compile(r"\bmonstrosity\b", re.I), "human face, person, armour, clothing"),
    (re.compile(r"\bundead\b", re.I), "healthy skin, blush, living colour"),
    (re.compile(r"\bdragon\b", re.I), "fur, feathers, human face"),
    (re.compile(r"\bcelestial\b", re.I), "demon, devil, horns"),
    (re.compile(r"\bfiend\b|\bdemon\b|\bdevil\b", re.I), "feathers, halo, robes of light"),
    (re.compile(r"\bfey\b|\bfaerie\b", re.I), "armour, brute bulk"),
    (re.compile(r"\belemental\b", re.I), "human flesh, skin"),
    (re.compile(r"\booze\b|\bslime\b", re.I), "limbs, face, eyes"),
    (re.compile(r"\bplant\b|\bfungus\b|\bmushroom\b", re.I), "flesh, skin, fur"),
    (re.compile(r"\bgiant\b", re.I), "pointed ears, small stature"),
    (re.compile(r"\baberration\b", re.I), "ordinary animal, natural beast"),
    (re.compile(r"\bvermin\b|\binsect\b|\barachnid\b", re.I), "human face, person"),
    # A "humanoid (any race)" record has no species clause to carry bans, and the drift measured on the
    # creature shelf is exactly here: the gith family (819-826) came back as blue horned demons with
    # bare-skulled horns while the stat line said humanoid. Bans only what a humanoid record cannot be:
    # horns, an animal head, scales - never clothing or bearing, which a humanoid may have.
    (re.compile(r"\bhumanoid\b", re.I),
     "horns, animal head, snout, fur, scales, wings, glowing red eyes, demon, devil"),
)

#: The species bans, keyed by the same lead the species cue emits. A tiefling keeps its horns and a
#: dragonborn its scales, so those two ban almost nothing - the point is to ban only what the record
#: itself says is absent.
SPECIES_BANS = {
    "a human": "horns, tusks, fangs, claws, scales, fur, snout, wings, demon, devil",
    "a half-elf": "horns, tusks, fur, snout, scales, demon, devil",
    "a half-orc": "horns, wings, scales, demon, devil",
    "an elf": "horns, tusks, fur, snout, scales, demon, devil",
    "a dwarf": "horns, tusks, pointed ears, wings, scales, demon, devil",
    "a gnome": "horns, tusks, wings, scales, demon, devil",
    "a halfling": "horns, tusks, wings, scales, demon, devil",
    "a goliath": "horns, wings, tusks, scales, demon, devil",
    "a tiefling": "wings, feathers",
    "a dragonborn": "hair, fur, beard, horns",
}


def creature_negative(name: str, subtitle: str = "", snippet: str = "",
                      base: str | None = None) -> str:
    """The negative prompt for one creature tile: the shared living bans plus this record's own.

    The shared base is COMFY_NEGATIVE_LIVING (the bans minus "people, humans", because a humanoid
    record has nothing human left to draw otherwise). On top of it go the bans for the species and the
    type the record itself states - and only those, since a ban the record contradicts (horns on a
    tiefling) is a wrong instruction, not a protective one.
    """
    from services.portraits import COMFY_NEGATIVE_LIVING
    base = base or COMFY_NEGATIVE_LIVING
    terms: list[str] = []
    clause = creature_clause(name)
    if clause:
        # the bans the audit wrote inside this record's own clause ("..., no horns, no fur")
        terms += split_clause(clause)[1]
    sp = species_cue(" ".join((name or "", subtitle or "",
                               " ".join((snippet or "").split()[:12]))))
    if sp and SPECIES_BANS.get(sp[0]):
        terms += [t.strip() for t in SPECIES_BANS[sp[0]].split(",")]
    kind = creature_kind(subtitle)
    if kind:
        for pattern, bans in CREATURE_TYPE_BANS:
            if pattern.search(kind):
                terms += [t.strip() for t in bans.split(",")]
                break
    low_base = base.lower()
    seen, uniq = set(), []
    for t in terms:
        if not t or t.lower() in seen or t.lower() in low_base:
            continue
        seen.add(t.lower())
        uniq.append(t)
    return base + (", " + ", ".join(uniq) if uniq else "")


# --- what this particular creature looks like ----------------------------------------------------
# The bestiary's real problem is that the model has no prior for most of its names: a kruthik, a grell,
# a grick, a death kiss and a kuo-toa are all just sounds, so it draws the nearest thing it does know -
# a horned demon or a dragon-man - and no type clause can fix a creature whose anatomy is unusual. The
# audit already wrote a visual clause per record (the "clause" field of the creature sweep), naming the
# anatomy in words: "a segmented chitinous insect with many jointed legs and antennae". Those live in
# data/creature_clauses.json, keyed by record name, and lead the prompt.
_CLAUSES: dict[str, str] | None = None
_CLAUSE_BAN = re.compile(r"(?:\s*,?\s*\band\b)?\s*\bno\s+([a-z][a-z ,'-]{1,60}?)(?=\s*,|\s*\.|$|\sand\b)", re.I)


def creature_clauses() -> dict[str, str]:
    """The per-record visual clauses, loaded once. Missing or unreadable file means no clauses."""
    global _CLAUSES
    if _CLAUSES is None:
        path = Path(__file__).resolve().parent.parent / "data" / "creature_clauses.json"
        try:
            _CLAUSES = {str(k): str(v) for k, v in json.loads(path.read_text()).items()}
        except (OSError, ValueError):
            _CLAUSES = {}
    return _CLAUSES


def split_clause(clause: str) -> tuple[str, list[str]]:
    """(what the creature IS, what it must not be) from one record clause.

    Nine of every twenty clauses in the sweep were written with a ban inside them ("...many jointed
    legs, no horns, no fur"). A ban in the positive prompt is a mention - the rule proved three times
    on the item shelf and once on this one - so the bans are lifted out here and handed to the
    negative instead.
    """
    bans: list[str] = []
    for m in _CLAUSE_BAN.finditer(clause or ""):
        term = " ".join(m.group(1).split()).strip(" ,.")
        if term:
            bans += [t.strip() for t in re.split(r"\s+and\s+|,\s*", term) if t.strip()]
    positive = _CLAUSE_BAN.sub("", clause or "")
    positive = re.sub(r"\s*,\s*(?=[,.])", "", positive)
    # a dangling connector is what removing "no horns" leaves behind: "a wet heap with," reads as damage
    positive = re.sub(r"\s+\b(?:and|with|of|in|on|the|a|an)\b\s*$", "", positive.strip(" ,."))
    positive = re.sub(r"\s{2,}", " ", positive).strip(" ,.")
    if positive and not positive.endswith("."):
        positive += "."
    return positive, bans


def creature_clause(name: str) -> str:
    """The record's own visual clause, or '' when the sweep never wrote one."""
    return creature_clauses().get((name or "").strip(), "")


#: A clause that begins like prose is a description sentence, not a noun phrase: the sweep wrote both
#: kinds ("a floating orb of grey flesh with one red eye" / "Its ten long tentacles are made of hundreds
#: of ring-shaped muscles"). The noun phrase can lead the prompt; the sentence goes in the tail.
_CLAUSE_SENTENCE = re.compile(r"^(?:its|only|the|when|in|on|some|few|most|they|it|this|these)\b", re.I)


def looks_like_statline(text: str) -> bool:
    """"Medium, human, chaotic neutral" / "... AC 15." - a filing label, never a description of a body."""
    t = (text or "").strip()
    if not t:
        return False
    if _CREATURE_STATLINE.match(t) or re.search(r"\b(?:AC|HP|CR)\b\s*\d", t):
        return True
    return bool(re.search(r"(?:unaligned|lawful|neutral|chaotic|any alignment)\s*$", t, re.I))


def creature_kind(subtitle: str, noun: str = "") -> str:
    """The type word from a stat line ("Medium, humanoid (gith), neutral good") or from a noun field.

    Deliberately narrow: only the fixed '<size>, <type>' shape, because a wrong type is worse than an
    absent one - the same rule race_from_subtitle follows for NPC subtitles.
    """
    text = (subtitle or "").strip()
    m = _CREATURE_STATLINE.match(text)
    if m:
        return m.group(1).strip().lower()
    return (noun or "").strip().lower()


def creature_cue(subtitle: str, noun: str = "") -> tuple[str, str] | None:
    """(lead clause, 'single <thing>') from the record's own type, or None when the type is unusable."""
    kind = creature_kind(subtitle, noun)
    if not kind:
        return None
    # "humanoid (gith)" carries a subtype the model does know; a bare "humanoid" does not, which is why
    # species_cue refuses it. The subtype rides along rather than being thrown away with the stat line.
    m = re.match(r"humanoid \(([a-z' -]{2,20})\)", kind)
    sub = m.group(1).strip() if m else ""
    for pattern, (lead, single) in CREATURE_TYPE_CUES:
        if pattern.search(kind):
            if sub and single == "humanoid":
                lead = (f"a humanoid of the {sub} kind: two arms, two legs, a face, "
                        "ordinary proportions")
            return lead, single
    return None


#: A stat-block FIELD that arrived as a sentence rather than as a line: the ingest stored nested values as
#: text, so a riding horse's tail read "Speed {'walk': '60 ft.'}." - a mechanics fragment with a Python dict
#: repr in it, and exactly the kind of tail rule 3 exists to drop (mechanics text is not a description).
_MECHANICS_SENTENCE = re.compile(
    r"^\s*(?:speed|ac|hp|hit points?|cr|challenge|skills?|senses?|languages?|saving throws?|"
    r"damage|actions?|traits?)\b|[{}\[\]]", re.I)

#: A sentence about someone's family rather than about a body: a leaked bestiary tail read "Tall A estid is
#: Viglund's daughter, and betrothed to one of his important followers." - a plot fact, drawn as nothing,
#: and it survives every other filter because it starts with a capital and carries no rules tokens. A kin
#: relation is never visual, so it goes the same way as the book furniture.
_KIN_RELATION = re.compile(
    r"\b(?:daughter|son|wife|husband|sister|brother|father|mother|betrothed|cousin|nephew|niece|"
    r"widow|widower|orphan)\b", re.I)

#: Furniture that leaks in from the source books when a description is lifted out of a two-column page.
_CREATURE_FURNITURE = re.compile(
    r"\b(?:creature codex|monster manual|volo'?s|mordenkainen|appendix|chapter\s+\d|"
    r"presented below|this section|the following|see the\b)", re.I)


def creature_tail(snippet: str, tail: str) -> str:
    """The visual tail for a bestiary prompt: whole sentences only, no book furniture.

    Two measured leaks. A description lifted from a page can begin mid-sentence ("mission, the find
    familiar spell can summon an almiraj") and can carry the book's own headers into the prompt
    ("CREATURE CODEX A Lumbering across the sand, these massive monsters have the head..."). Both read
    as subject matter to the model. So: keep only sentences that start clean, drop any that name a book
    or a section, and stop after two.
    """
    if not tail:
        return ""
    sentences = re.split(r"(?<=[.!?])\s+", tail)
    keep = []
    for s in sentences:
        s = s.strip()
        if not s or not s[:1].isupper():
            continue
        if _CREATURE_FURNITURE.search(s):
            continue
        if looks_like_statline(s):
            # "Medium, human, chaotic neutral. AC 15." is the stat line again, in sentence form
            continue
        if _KIN_RELATION.search(s):
            continue
        if _MECHANICS_SENTENCE.search(s):
            # a stat-block field in sentence form, dict repr and all
            continue
        words = [w.strip(".,;:()!?\"'") for w in s.split()]
        words = [w for w in words if w]
        if words and sum(1 for w in words if _RULES_TOKEN.match(w)) / len(words) >= 0.34:
            continue  # rules prose: tells the reader what the creature does, not what it looks like
        keep.append(s)
        if len(keep) == 2:
            break
    return " ".join(keep)


def _fit_creature_prompt(prompt: str) -> str:
    """Hold every creature prompt inside the CLIP window by dropping its middle, not its ends.

    The lead sentence is the subject and the trailing sentences are the house style; the sentences in
    between are the record's own prose, which is the part SDXL would have truncated anyway (it cuts the
    END, so an over-long tail used to delete the style and leave a scene). Dropping the middle keeps the
    subject and the blank-background instruction, which are the two things the image depends on.

    A clause is free text per record, so this cannot be fixed by writing shorter clauses: 267 of the
    2,181 drafted ones produced an over-budget prompt, and the failure is silent. Guards the whole
    creature branch rather than each return: a rule applied in four places gets applied in three.
    """
    from services.portraits import FANTASY_STYLE
    if len(prompt.split()) <= PROMPT_WORD_BUDGET:
        return prompt
    parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", prompt) if s.strip()]
    if len(parts) < 3:
        # Fewer than three sentences: the construct cues put the whole description in ONE sentence, so
        # there is no middle to drop. Shrink that sentence by comma parts instead of clipping the last
        # word of the closing wrapper ("…in an empty grey." reads as damage, not as brevity).
        longest = max(range(len(parts)), key=lambda i: len(parts[i].split()))
        bits = [b.strip() for b in parts[longest].rstrip(".").split(",") if b.strip()]
        while len(bits) > 1:
            trial = parts[:longest] + [", ".join(bits) + "."] + parts[longest + 1:]
            if len(" ".join(trial).split()) <= PROMPT_WORD_BUDGET:
                return " ".join(trial)
            bits.pop()
        return " ".join(prompt.split()[:PROMPT_WORD_BUDGET])
    style = [s for s in parts if FANTASY_STYLE in s]
    body = [s for s in parts if s not in style]
    keep = body[:1]
    # The closing wrapper ("Full body, single creature, in an empty grey space.") is fixed house text,
    # and clipping its last word reads as damage rather than as shortness. When nothing else fits, the
    # descriptive tail of the LEAD gives way instead — one comma part at a time, so the limb layout
    # that services.limb_placement puts after an em dash inside the lead is never the thing cut.
    lead_parts = [p.strip() for p in keep[0].rstrip(".").split(",") if p.strip()]
    while len(lead_parts) > 1 and len(
            " ".join([", ".join(lead_parts) + "."] + body[1:] + style).split()) > PROMPT_WORD_BUDGET:
        lead_parts.pop()
    if len(lead_parts) > 1 or lead_parts:
        keep = [", ".join(lead_parts).rstrip(",;:-") + "."]
    for s in body[1:]:
        joined = " ".join(keep + [s] + style)
        if len(joined.split()) <= PROMPT_WORD_BUDGET:
            keep.append(s)
            continue
        # A trailing sentence that does not fit is not worthless: on some records it is the only
        # anatomy sentence in the prompt (the froghemoth's tentacles and eye-stalk live there). Take
        # as many of its leading words as the window allows rather than discarding it whole.
        room = PROMPT_WORD_BUDGET - len(" ".join(keep + style).split())
        words = s.split()
        if room >= 4:
            cut = words[:room]
            # Do not end on a connector: "…a prehensile tongue, and an." reads as damage to the
            # encoder, which is the same class of noise as an unclosed bracket.
            while cut and cut[-1].lower().strip(".,;:-") in _DANGLING_WORDS:
                cut.pop()
            if len(cut) >= 4:
                keep.append(" ".join(cut).rstrip(",;:-") + ".")
        break
    fitted = " ".join(keep + style)
    if len(fitted.split()) > PROMPT_WORD_BUDGET:
        fitted = " ".join(fitted.split()[:PROMPT_WORD_BUDGET])
    return fitted


def prompt_for(kind: str, name: str, subtitle: str = "", snippet: str = "") -> str:
    """Every reference prompt, forced into the house style (fantasy-coded, blank background).

    A thin wrapper rather than a clause on each return: there are four exits below, and a rule applied
    in four places is a rule that eventually gets applied in three. The import is local because
    services.portraits already imports this module's caller — see _base_prompt.
    """
    from services.portraits import house_style
    prompt = house_style(_base_prompt(kind, name, subtitle, snippet))
    return _fit_creature_prompt(prompt) if kind == "creature" else prompt


# --- who the record actually is ------------------------------------------------------------------
# Two failures this pair exists to prevent, both seen in real output:
#
#   1. "Khelkur the Gull" is a DWARF. The portrait came back as a white eagle in armour, because the
#      only concrete noun the model had was the nickname. The race is stated in the subtitle and was
#      simply never used.
#   2. "Insight Acuere" is a tiefling who is referred to as "She" in her own description. The
#      portrait came back male: the records carry no gender field, so nothing said otherwise.
#
# Both are fixed by reading what the record already says. Neither guesses: when the evidence is not
# there, the prompt stays silent, and the model picks something plausible rather than contradicting.

_SHE_PRONOUN = re.compile(r"\b(she|her|hers|herself)\b", re.I)
_HE_PRONOUN = re.compile(r"\b(he|him|his|himself)\b", re.I)

# Subtitles that are not races. "any race" is a placeholder on 17 records; the rest are filing labels.
_NOT_A_RACE = {"any race", "varies", "custom", "unknown", "n/a", "none"}
_RACE_MAX_WORDS = 3

# "Khelkur the Gull" is a dwarf. The portrait came back as a white eagle in armour — and repeating it
# produced a dwarf, so the prompt does not DETERMINISTICALLY mean "draw a bird": it merely permits
# that reading, and the model takes it some of the time. A one-in-N wrong portrait is still a wrong
# portrait, so the ambiguous noun is removed rather than out-voted.
#
# Deliberately only animals. Of 42 names shaped "X the <Word>", the rest are trapper, trader, crown,
# mountain, tempest, guildpact — those describe a person's trade or standing and hurt nothing, so they
# stay. Only these words can turn a humanoid into a beast.
_BEAST_EPITHET = {
    "gull", "crow", "raven", "hawk", "falcon", "eagle", "owl", "sparrow", "wren", "swan", "heron",
    "crane", "stork", "vulture", "kite", "magpie", "jackdaw", "starling", "finch", "lark", "robin",
    "wolf", "fox", "bear", "boar", "stag", "hart", "lion", "tiger", "panther", "lynx", "badger",
    "otter", "hare", "rabbit", "rat", "mouse", "weasel", "marten", "hound", "bull", "ram",
    "goat", "horse", "stallion", "mare", "snake", "serpent", "adder", "viper", "cobra", "spider",
    "scorpion", "crab", "shark", "eel", "pike", "trout", "salmon", "tuna", "ray", "whale", "seal",
    "moth", "beetle", "hornet", "wasp", "locust",
}

_EPITHET_RE = re.compile(r"\s+the\s+([A-Za-z'’-]+)\s*$", re.I)


def name_for_portrait(name: str) -> str:
    """Drop an animal nickname from a humanoid's name — 'Khelkur the Gull' -> 'Khelkur'.

    Only animal epithets, and only the trailing one. A pronoun of the trade ('the Trapper') or of
    standing ('the Crown') is kept, because its presence does not invite the model to draw the wrong
    species. See _BEAST_EPITHET for why this is a list and not a rule: a heuristic that turns every
    nickname into a deletion would quietly rename people.
    """
    text = (name or "").strip()
    m = _EPITHET_RE.search(text)
    if m and m.group(1).lower() in _BEAST_EPITHET:
        return text[:m.start()].strip() or text
    return text


def race_from_subtitle(subtitle: str) -> str:
    """The race from a 'Race · Class' subtitle, or '' when it cannot be read as one.

    The subtitle shape is what 788 of 799 NPC records use, and the race always leads. Deliberately
    strict about what counts: a title like 'Chapter 4 | The Jewel of Hope' must not be handed to the
    model as a species, because a wrong race is worse than an absent one — absent leaves the
    description to decide, wrong actively fights it.
    """
    first = (subtitle or "").split("·")[0].strip()
    if not first or first.startswith("(") or "|" in first or len(first) > 20:
        return ""
    if first.lower() in _NOT_A_RACE:
        return ""
    if len(first.split()) > _RACE_MAX_WORDS:
        return ""
    return first


def gender_from_text(text: str) -> str:
    """'female' / 'male' from the prose, '' when it is not clear.

    The descriptions do use pronouns — Insight Acuere's says "She has resistance to fire damage" — but
    there is no gender field anywhere in the records.

    Both pronoun sets, or neither, returns ''. This is the whole point: the model invents something
    plausible when nothing constrains it, but it will not contradict a stated gender, so a wrong
    guess is strictly worse than saying nothing. 293 of 799 records stay unspecified on purpose.
    """
    body = text or ""
    she = len(_SHE_PRONOUN.findall(body))
    he = len(_HE_PRONOUN.findall(body))
    if she and not he:
        return "female"
    if he and not she:
        return "male"
    return ""


def _creature_clause_prompt(clause_lead: str, short_name: str) -> str:
    """Bestiary prompt led by the record's anatomy clause, held inside the CLIP window.

    The clause is free text, drafted per record, so its length is not bounded by anything: the owlbear
    clause alone pushed this prompt to 50 words, and SDXL truncates at 77 tokens — the SUBJECT is what
    gets cut, so an over-long clause silently deletes the anatomy it was written to supply. Shortening
    is done here rather than in the clause file: the file is also read by the audit, where the full
    sentence is the evidence.

    Drops trailing comma-separated details first (the lead noun phrase is the load-bearing part, the
    "dark eyes, thick fur" tail of the list is not), then falls back to a hard word cut.
    """
    def build(text: str) -> str:
        return ("Fantasy bestiary: " + text.rstrip(".") + ", " + (short_name or "a monster")
                + ". Full body, single creature, in an empty grey space.")

    from services.portraits import house_style
    budget = PROMPT_WORD_BUDGET - len(house_style(build("")).split()) + len(build("").split())
    if len(build(clause_lead).split()) <= budget:
        return build(clause_lead)
    # A layout (services/limb_placement.py) is the load-bearing half of a limb clause, so when the
    # prompt has to shrink the descriptive words go first and the layout stays whole: cutting it would
    # put the count back in front of an encoder that cannot count.
    lay_at = clause_lead.find("\u2014")
    lay_end = clause_lead.find(",", lay_at) if lay_at >= 0 else -1
    head = clause_lead[:lay_at].strip(" ,") if lay_at >= 0 else clause_lead
    tail = clause_lead[lay_end + 1:].strip(" ,") if lay_end >= 0 else ""
    layout = clause_lead[lay_at + 1:lay_end].strip(" ,") if lay_at >= 0 else ""

    def join(parts: list) -> str:
        text = ", ".join(p for p in parts if p)
        if layout:
            text = text + " \u2014 " + layout + (", " + tail if tail else "")
        return text

    parts = [p.strip() for p in head.split(",") if p.strip()] or [head]
    # The comma part immediately before the em dash is the one the layout describes ("four arms — two
    # on each side…"). Popping it would leave the layout hanging off whatever noun came before it, so
    # that part is held and the parts in front of it are the ones that shrink.
    anchor = parts[-1:] if layout else []
    pool = parts[:-1] if layout else parts
    while len(pool) > 1 and len(build(join(pool + anchor)).split()) > budget:
        pool.pop()
    parts = pool + anchor
    if len(build(join(parts)).split()) <= budget:
        return build(join(parts))
    # Still over: keep the wrapper and the layout, cut the descriptive head to what is left. build("")
    # is the wrapper alone, so its word count is what the clause has to fit around.
    room = budget - len(build("").split()) - (len(layout.split()) + 1 if layout else 0)
    head_words = " ".join(parts).split()[:max(0, room)]
    trimmed = " ".join(head_words).rstrip(",;:-")
    return build(trimmed + (f" \u2014 {layout}" if layout else ""))


def _base_prompt(kind: str, name: str, subtitle: str = "", snippet: str = "") -> str:
    """Prompt per kind. Same shape as the character prompts (bust/3:4 language
    comes from services.portraits) so the library looks consistent."""
    # Caps are in words, not characters. The real limit is TOKENS (77, see
    # tests/test_prompt_token_budget.py) and the old 120/200-char caps let a verbatim book name and
    # snippet into the prompt, pushing the actual SUBJECT past the window where CLIP silently drops it.
    # A record called "Clockwork Oaken Bolter of the Nine Gilded Spires of Mechanus" alone ate 10 words.
    detail = " ".join((subtitle or "").split()[:7])
    tail = _trim_tail(snippet)
    short_name = " ".join((name or "").split()[:8])
    cue = construct_cue(name, detail)
    if kind == "creature":
        # A stat line is not a description of a body: "Medium, monstrosity, unaligned" pasted after the
        # name was read as part of the subject. The type it states is now the clause (CREATURE_TYPE_CUES).
        if looks_like_statline(detail):
            detail = ""
        if cue:
            return ("Fantasy construct: " + (short_name or "a construct")
                    + (f", {detail}." if detail else ".")
                    + f" {cue}."
                    + " Full body, single subject, in an empty grey space." + (f" {tail}" if tail else ""))
        # The stat block is dropped SENTENCE BY SENTENCE rather than as a whole tail. Dropping the whole
        # snippet threw away the one part of a bestiary record that describes a body: many of them read
        # "Medium, monstrosity, unaligned. AC 18. HP 39 (6d8 + 12). ... A kruthik's hide is chitinous
        # and its many legs carry it over stone." The first sentences are the filing label; the prose
        # that follows is the anatomy.
        tail = creature_tail(snippet, tail)
        # The record's own clause first: it was written from the record and names the anatomy the model
        # has no prior for. Then the species, then the type from the stat line.
        clause = creature_clause(name)
        clause_lead, _clause_bans = ("", [])
        if clause:
            clause_lead, _clause_bans = split_clause(clause)
            # services.limb_placement.py (limb LAYOUT instead of limb COUNT) was wired in here on
            # 2026-11-18 and reverted the same day: the extra words pushed the clause past the
            # 77-token budget, so trimming deleted the very facts that were working (Xorn lost its
            # three eyes and mouth-on-top, Sleipnir lost its name) and the rendered topology did not
            # improve — 2 legs / 2 arms on Xorn, unchanged. The module is kept as a recorded negative
            # result, not as live prompt logic.
            if _CLAUSE_SENTENCE.match(clause_lead or ""):
                tail = (clause_lead + (" " + tail if tail else "")).strip()
                clause_lead = ""
        if clause_lead:
            # No tail behind a clause. The tail is a bestiary record's own prose, and on this shelf
            # that is the stat block in sentence form ("Keen Sight and Smell The owlbear has advantage
            # on Wisdom (Perception) checks") — rules text that names no body part and, sitting behind
            # the clause, pulls the model back toward the generic reading the clause exists to stop.
            return _creature_clause_prompt(clause_lead, short_name)
        species = species_cue(" ".join((name or "", subtitle or "",
                                        " ".join((snippet or "").split()[:12]))))
        if species:
            lead, traits = species
            # The species leads the prompt, the same way npc_prompt fused "a female gnome" ahead of
            # the name and got 4/4 where a trailing "humanoid" got 0/4. It has to be here and not in
            # the tail: the tail is where the token window truncates.
            return ("Fantasy bestiary: " + lead + ", " + (short_name or "a figure")
                    + f". Full body, single {lead.split(' ', 1)[1]}, in an empty grey space." + f" {traits}"
                    + (f" {tail}" if tail else ""))
        typed = creature_cue(subtitle)
        if typed:
            # What the stat line says the creature IS, as a visual statement - the same lever as
            # ITEM_CUES, read from structured data instead of a name. The stat line itself never
            # appears in the prompt: "Medium, monstrosity, unaligned" is a filing label, and pasted
            # after the name it read as part of the subject on 233 flagged tiles.
            lead, single = typed
            return ("Fantasy bestiary: " + lead + ", " + (short_name or "a monster")
                    + f". Full body, single {single}, in an empty grey space." + (f" {tail}" if tail else ""))
        return ("Fantasy bestiary: " + (short_name or "a monster")
                + ". Full body, single creature, in an empty grey space." + (f" {tail}" if tail else ""))
    if kind == "item":
        # The item's own prompt name: aliases dropped, and the measured load-bearing names rewritten
        # (see _NAME_OVERRIDES). Only items do this — a bestiary name is not a filing label.
        item_name = " ".join(prompt_name(name).split()[:8]) or "an item"
        # Two more readings of the same failure, both measured on the batch-01..10 residues: a
        # category-and-rarity LINE ("Wondrous item, legendary This item first appears to be a Large
        # sealed iron barrel") and prose ADDRESSED TO A READER ("You can use an action…", "you must be
        # proficient with wind instruments"). Neither names a shape; both drag the model toward the
        # category (a live crab for the apparatus) or toward a person handling the thing (a knight for
        # barding, a crowd for a service). Items only: a bestiary note may legitimately tell a story.
        if snippet_is_type_line(snippet) or snippet_is_second_person(snippet):
            tail = ""
        # The item's OWN shape cue outranks a construct reading of its text. The record "Manual of
        # the Lesser Golem" was rendering as the golem it is named after, on every seed, because its
        # description mentions one and the construct branch is checked first — what the item IS (a
        # book, a lens, a ring) is the subject; the creature in its prose never is.
        shape = item_cue(prompt_name(name)) or item_cue(short_name)
        if shape:
            # The family cue is the visual statement. The snippet is left out on purpose: for these
            # records it is the rules line, and a rules line can only fight the cue (see ITEM_CUES).
            return ("Fantasy object: " + item_name + f". {shape}.")
        if cue:
            # The cue-bearing items are the vehicles and engines, and the old wording hurt them
            # twice: "RPG item illustration" leads a diffusion model toward a small hand-held object,
            # and interpolating the record's category produced "Carriage (Mounts and Vehicles)" — a
            # filing label, not a description. The object itself now leads.
            return ("Fantasy construct: " + item_name
                    + f". {cue}." + (f" {tail}" if tail else ""))
        if snippet_is_mechanics(snippet):
            # Rules text names dice and weights, never the shape, so the model free-fills from the
            # noun. Dropping it leaves the name and its category, which cannot mislead.
            tail = ""
        return ("Fantasy object: " + item_name
                + (f" ({detail})" if detail else "")
                + "." + (f" {tail}" if tail else ""))
    # npc / anything else -> the character prompt builder keeps the look consistent.
    # Gender is read from the FULL snippet, before the 15-word cap above: Insight Acuere's "She" sits
    # past the cut, which is exactly how that portrait ended up male.
    from services.portraits import npc_prompt
    return npc_prompt(name_for_portrait(name), notes=tail or snippet or "",
                      race=race_from_subtitle(subtitle),
                      gender=gender_from_text(snippet))


def save(kind: str, name: str, data_url: str) -> int:
    """Write the image atomically. Returns bytes written (0 = nothing stored)."""
    from services.images import decode_data_url, thumbnail_bytes
    decoded = decode_data_url(data_url)
    if not decoded:
        return 0
    blob, _media = decoded
    if not blob:
        return 0
    # Prove the payload IS an image before it is written as one. decode_data_url only splits on
    # ',' and base64-decodes, and thumbnail_bytes returns None when Pillow cannot open the bytes —
    # so the fallback below (`out = blob`) committed whatever arrived, verbatim, as `<slug>.webp`:
    # an HTML error page sent with an image content-type became permanent, `have()` said True
    # forever, nothing retried it, and the user saw a broken tile with no error anywhere.
    import io as _io

    from PIL import Image
    try:
        with Image.open(_io.BytesIO(blob)) as probe:
            probe.verify()
            width, height = probe.size
    except Exception as exc:
        print(f"[ref-art] refusing {kind}/{name}: not a usable image ({type(exc).__name__}: {exc})")
        return 0
    # verify() proves it decodes; these catch a payload that decodes to nothing useful. The byte
    # floor is deliberately small: a flat 64x64 PNG is legitimately ~150 bytes, so a large floor
    # would refuse real art to catch a case verify() already catches.
    if len(blob) < 64 or width < 32 or height < 32:
        print(f"[ref-art] refusing {kind}/{name}: implausible image "
              f"({len(blob)}B, {width}x{height})")
        return 0
    # same shrink rule as every portrait write: WebP, capped at 1024px
    thumb = thumbnail_bytes(blob, 1024)
    out = thumb[0] if thumb else blob
    dest = path_for(kind, name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".webp.tmp")
    tmp.write_bytes(out)
    tmp.replace(dest)          # atomic: a reader never sees a half-written file
    return len(out)


async def generate(kind: str, name: str, subtitle: str = "", snippet: str = "",
                   max_wait: float = 120, retries: int = 2,
                   force: bool = False) -> tuple[Path | None, str | None]:
    """Generate one image. Returns (path, error).

    `force` regenerates over an existing file. Without it an existing portrait is handed straight
    back, which is correct for the lazy path and for resuming a bulk run — but it silently defeats a
    redo: --force selected the rows and every one returned "in 0s" carrying the old picture, logged
    as success.
    """
    if kind not in KINDS:
        return None, f"unknown kind '{kind}'"
    if not force and have(kind, name):
        return path_for(kind, name), None

    key = f"{kind}/{name}"
    with _LOCK:
        if key in _INFLIGHT:
            return None, "already generating"
        _INFLIGHT.add(key)
    try:
        from services.portraits import (
            COMFY_NEGATIVE_LIVING,
            PORTRAIT_PROVIDER,
            generate_portrait_image,
        )
        width, height = KINDS[kind]
        prompt = prompt_for(kind, name, subtitle, snippet)
        # Creatures and NPCs are mostly humanoids, so the item negative prompt's "people, humans" ban
        # would delete the subject of the very record it is describing — that is what turned a fifth of
        # the flagged creature tiles into horned demons. Items keep the ban: it is what keeps riders,
        # drivers and crowds out of a picture of a rope — and gain the family bans on top of it, because
        # for a dozen object families the model reads the positive cue's "no plate"/"not a ring" clause
        # as a mention of plate and of a ring (see ITEM_NEGATIVES).
        if kind == "creature":
            # The creature negative carries the bans for the species and type this record states (see
            # creature_negative): the pilot proved that stating them in the prompt only mentions them.
            negative = creature_negative(name, subtitle, snippet)
        else:
            negative = COMFY_NEGATIVE_LIVING if kind == "npc" else item_negative(name)
        # Geometry control. The verifier proved text alone cannot hold a limb count (four Xorn rolls at
        # "three-legged, three-armed" all came back 2/2), so for a creature whose clause states anatomy
        # the text encoder fumbles we hand the sampler a drawn OpenPose skeleton instead of asking
        # again in words. Only the comfy provider has a ControlNet input; the rest ignore it.
        pose_png = None
        if kind == "creature" and PORTRAIT_PROVIDER == "comfy":
            try:
                from services.pose_skeleton import pose_png_for_clause
                # The anatomy lives in three places and only one of them always has it: the record's
                # audit clause (data/creature_clauses.json) names the limb count verbatim, while a
                # caller may pass neither subtitle nor snippet. Read all three so a bare
                # generate("creature", "Xorn") still gets its skeleton.
                pose_clause = " ".join(t for t in (creature_clause(name), subtitle, snippet) if t).strip()
                pose_png = pose_png_for_clause(pose_clause,
                                               width=832, height=1216)
            except Exception:
                pose_png = None          # authoring a skeleton must never cost the render itself
        last = "no attempt made"
        async with _SEM:
            for attempt in range(retries + 1):
                data, err = await generate_portrait_image(prompt, max_wait=max_wait,
                                                          width=width, height=height,
                                                          negative=negative,
                                                          pose_png=pose_png,
                                                          # Measured, not assumed: on SDXL the skeleton's
                                                          # limbs are copied but overlapping arms get read
                                                          # as 6-8 thin ones, and on qwen it only travels as
                                                          # an init latent, which one 3/3/3 Xorn roll did not
                                                          # reproduce (2/2/2 at sigma 0.954). Until a route
                                                          # wins on evidence, keep the graph that at least
                                                          # accepts the image natively.
                                                          cn_strength=COMFY_CN_STRENGTH_FORCED if pose_png else None,
                                                          model_family="sdxl" if pose_png else None)
                if data:
                    size = save(kind, name, data)
                    if size:
                        return path_for(kind, name), None
                    last = "generated image could not be stored"
                else:
                    last = err or "no image returned"
                if attempt < retries:
                    # Rate limits are the norm on the free tier: wait a minute,
                    # then longer, rather than skipping the entity and hoping a
                    # later re-run catches it.
                    rate_limited = "rate limit" in (last or "").lower()
                    await asyncio.sleep((60 if rate_limited else 15) * (attempt + 1))
        return None, last
    finally:
        with _LOCK:
            _INFLIGHT.discard(key)


#: Written by scripts/generate_portraits.py while a bulk run is in progress. A
#: browser page with thousands of tiles would otherwise kick thousands of lazy
#: generations that duplicate the bulk run and get both rate limited to death.
BULK_MARKER = ROOT / ".bulk-running"
BULK_MARKER_MAX_AGE = 12 * 3600


def bulk_running() -> bool:
    """True while a recent bulk run owns the provider (stale markers ignored)."""
    import time
    try:
        return BULK_MARKER.is_file() and (time.time() - BULK_MARKER.stat().st_mtime) < BULK_MARKER_MAX_AGE
    except OSError:
        return False


# ── interactive priority ─────────────────────────────────────────────────────
# The web app's portrait generation and the batch backfill draw on one shared
# free quota. A user clicking Generate must not lose that race to a backfill, so
# the app marks its in-flight generations and the batch stands down. The marker
# ages out (below), so a crashed request can never stall the batch forever.
INTERACTIVE_MARKER = ROOT / ".user-generating"
INTERACTIVE_MAX_AGE = 240
_interactive_lock = threading.Lock()
_interactive_depth = 0


def mark_interactive() -> None:
    global _interactive_depth
    with _interactive_lock:
        _interactive_depth += 1
        try:
            # Stamp the owner: clear_interactive() only removes a marker this
            # process wrote, so one release can never drop another process's
            # claim (multi-worker web app, or a manual script alongside it).
            INTERACTIVE_MARKER.write_text(f"pid:{os.getpid()}")
        except OSError:
            pass


def clear_interactive() -> None:
    """Release one claim; the marker only goes away when the last one ends."""
    global _interactive_depth
    with _interactive_lock:
        _interactive_depth = max(0, _interactive_depth - 1)
        if _interactive_depth == 0:
            # Ownership check: only a marker THIS process wrote may go away
            # here. A foreign stamp (another process still generating, or a
            # pre-upgrade marker) stays put -- a release must never drop
            # someone else's claim. Stale markers retire via MAX_AGE.
            try:
                owner = INTERACTIVE_MARKER.read_text().strip()
            except OSError:
                owner = ""
            if owner == f"pid:{os.getpid()}":
                try:
                    INTERACTIVE_MARKER.unlink()
                except OSError:
                    pass


def interactive_active(window: int = INTERACTIVE_MAX_AGE) -> bool:
    try:
        return (INTERACTIVE_MARKER.is_file()
                and (time.time() - INTERACTIVE_MARKER.stat().st_mtime) < window)
    except OSError:
        return False


class interactive:  # noqa: N801 - used as a context manager, reads as one
    """with interactive(): ... — hold the batch off while generating."""

    def __enter__(self):
        mark_interactive()
        return self

    def __exit__(self, *exc):
        clear_interactive()
        return False


def kick(kind: str, name: str, subtitle: str = "", snippet: str = "") -> bool:
    """Start a background generation if we can. True = one is now running.

    Used by the image route: the caller gets a 404 and its letter tile, and the
    picture is ready for the next request. Never raises.
    """
    if kind not in KINDS or have(kind, name):
        return False
    if bulk_running():
        return False                   # the bulk job is filling the library right now
    key = f"{kind}/{name}"
    with _LOCK:
        if key in _INFLIGHT:
            return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False                      # no loop (CLI) — the batch script is the caller
    loop.create_task(generate(kind, name, subtitle, snippet))
    return True


def stats(kinds: list[str] | None = None) -> dict:
    """How many images exist per kind. Cheap: directory listing, no indexing."""
    out = {}
    for kind in (kinds or list(KINDS)):
        d = ROOT / kind
        n = len([f for f in d.glob("*.webp")]) if d.is_dir() else 0
        try:
            mb = sum(f.stat().st_size for f in d.glob("*.webp")) / 1024 / 1024
        except OSError:
            mb = 0.0
        out[kind] = {"images": n, "mb": round(mb, 1)}
    return out
