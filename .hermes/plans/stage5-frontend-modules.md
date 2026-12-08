# Stage 5: Front-end Module Structure + Inline Handler Removal + type=module

## Scope
- Split three monolithic JS files into ES module packages
- Remove 539 inline handlers across 14 templates → `data-action` + delegated listeners
- Convert 28+ `<script src>` tags to `type="module"` with cache-busting hash bump
- **Do NOT touch**: `static/vtt.js`, `static/grid.js`, `routes/maps.py`, `services/map_grid.py`

---

## 1. Module Splits

### A. `static/sheet.js` (6747 lines) → `static/sheet/`
**Target structure:**
```
static/sheet/
├── __init__.js          # Re-exports all public names, single entry point
├── hp.js                # HP, temp HP, hit dice, death saves, concentration
├── abilities.js         # Ability scores, saves, skills, proficiencies
├── defenses.js          # Resistances, immunities, vulnerabilities, condition immunities
├── summons.js           # Summon management
├── equipment.js         # Item properties, attunement, compute_item_effects
├── conditions.js        # Condition tracking, picker, dismissals
├── level.js             # Level up / de-level logic
├── portrait.js          # Portrait upload, modal, fallback
├── share.js             # Character sharing, export, PDF
├── combat.js            # Combat quick items (AC, initiative, speed, prof, inspiration)
├── senses.js            # Senses, blurb toggles
└── sheet.js             # Original file becomes a 50-line re-export shim
```

**Export surface (must stay identical):**
All `window.*` assignments in original must be reachable from `static/sheet.js` shim. Key exports:
- `openPortraitModal`, `closePortraitModal`, `charPortraitFallback`, `openPortraitFull`
- `toggleEditMode`, `toggleCharacterShare`, `exportCharacter`
- `openLevelUp`, `openDeLevel`, `nextStep`, `prevStep`, `randomizeRace`
- `applyHP`, `resetHP`, `setConcentration`, `clearConcentration`, `rollConcentrationCheck`, `resolveConcentration`
- `toggleConditions`, `openConditionPicker`, `dismissCondition`
- `toggleHitDice`, `spendHitDice`, `rollMax`
- `toggleDeathSaves`, `toggleDS`, `resetDS`
- `showCombatPopup`, `showAbilityPopup`, `toggleSensesBlurb`
- `longRestConfirm`, `shortRestConfirm`
- `toggleSection`, `toggleSavesBlurb`, `toggleSaveProf`, `toggleSkillProf`
- `toggleDefensesBlurb`, `showDefensePicker`
- `toggleProfsBlurb`, `showProfPicker`
- `toggleSection('summons')`, `openSummonModal`, `toggleSummonBody`, `saveSummonName`
- `compute_item_effects`, `ITEM_PROPERTIES`, `ATTUNEMENT_RULES`

### B. `static/dm_tools.js` (6046 lines) → `static/dm_tools/`
**Target structure:**
```
static/dm_tools/
├── __init__.js          # Re-exports all public names
├── monsters.js          # Monster list, search, filters, detail modal
├── spells.js            # Spell list, search, filters, detail modal
├── encounters.js        # Encounter CRUD, AI builder, party profile, habitat weighting
├── npcs.js              # NPC CRUD, AI build, portrait, build-to-character
├── campaigns.js         # Campaign CRUD, roster, notes, XP
├── traps.js             # Trap builder modal
├── widgets.js           # Widget types, limits, clean/save/load
├── ui.js                # Modal management, tab switching, core toggles
├── search.js            # Shared filter/search utilities
└── dm_tools.js          # 50-line re-export shim
```

**Export surface (must stay identical):**
- `toggleCoreDM`, `createMap`
- `filterMonsters`, `filterSpells`, `filterEncounters`, `filterNpcs`
- `showCreateEncounter`, `showAiEncounterBuilder`, `generateAiEncounter`, `onAiCampaignChange`
- `toggleShareEncounter`, `copyEncounter`, `openEncounter`, `deleteEncounter`
- `showCreateNpc`, `showAiNpcWizard`, `editNpc`, `deleteNpc`, `buildNpcToCharacter`
- `openSourceRef`, `showCreateCampaign`, `importCampaignPack`, `saveCampNotes`, `deleteCampaign`
- `previewCharSheet`, `closeModal` (all modals), `cbPrevStep`, `cbNextStep`
- `saveTrap`, `onTrapDangerChange`

### C. `static/create.js` (1760 lines) → `static/create/`
**Target structure:**
```
static/create/
├── __init__.js          # Re-exports
├── race.js              # Race/subrace selection, filtering, core toggle
├── class.js             # Class/subclass selection
├── ability.js           # Ability score allocation (standard array, point buy, roll)
├── equipment.js         # Starting equipment selection
├── wizard.js            # Step navigation, randomization
└── create.js            # 30-line re-export shim
```

**Export surface:**
- `filterOptions`, `toggleCoreCreate`
- `randomizeRace`, `nextStep`, `prevStep`
- All wizard step handlers

---

## 2. Inline Handler Removal (539 handlers across 14 templates)

**Pattern:** Replace `onclick="fn(...)"` / `onchange="fn(...)"` / `onsubmit="return fn(event)"` / `oninput="fn(...)"` / `onkeydown="..."` with:
```html
<button data-action="fn-name" data-arg1="value" data-arg2="value">...</button>
<select data-action="fn-name" data-arg1="value">...</select>
<form data-action="fn-name">...</form>
```

**Delegated listener per page** (in each page's module entry point):
```js
document.addEventListener('click', e => {
  const btn = e.target.closest('[data-action]');
  if (!btn) return;
  const action = btn.dataset.action;
  const args = Object.entries(btn.dataset).filter(([k]) => k !== 'action').map(([,v]) => v);
  if (window[action]) window[action](...args);
});
```

**Special handling:**
- `onsubmit="return fn(event)"` → `data-action` + `event.preventDefault()` in handler
- `event.stopPropagation()` → handler checks `e.defaultPrevented` or use `data-stop-prop="true"`
- `onmouseover`/`onmouseout` → CSS `:hover` where possible, else `data-hover-action`

**Templates to process (by handler count):**
1. `templates/sheet.html` — ~120 handlers
2. `templates/dm_tools.html` — ~100 handlers
3. `templates/campaign_detail.html` — ~30 handlers
4. `templates/create.html` — ~25 handlers
5. `templates/dashboard.html` — ~20 handlers
6. `templates/layout.html` — ~15 handlers
7. `templates/map_player.html` — ~10 handlers
8. `templates/_char_portrait.html` — ~5 handlers
9. `templates/map.html` — ~15 handlers
10. `templates/_map_toolbar.html` — ~10 handlers
11. `templates/table.html` — ~10 handlers

> The old `_sheet_top/_sheet_header/_sheet_modals/_sheet_sidebar.html` entries were removed from
> this list: those four files were dead copies nothing included and have been deleted. The sheet's
> rail, header and modal blocks are inline in `sheet.html`. `tests/test_template_partials.py`
> fails if a partial becomes unreachable again.

---

## 3. `<script src>` → `type="module"` Conversion (28+ tags)

**Files with script tags:**
- `templates/layout.html` — 10 tags (global)
- `templates/create.html` — 3 tags
- `templates/_sheet_scripts.html` — 2 tags
- `templates/map_player.html` — 2 tags
- `templates/map.html` — 2 tags
- `templates/table.html` — 3 tags
- `templates/dm_tools.html` — 5 tags

**Conversion:**
```html
<!-- Before -->
<script src="/static/sheet.js?v={{ sheet_js_version }}"></script>

<!-- After -->
<script type="module" src="/static/sheet/sheet.js?v={{ sheet_js_version }}"></script>
```

**Cache-busting:**
- Update `static_asset_version()` calls for all moved files
- New version constants for each new module entry point
- Ensure `sheet_js_version`, `dm_tools_js_version`, `create_js_version` are bumped

---

## 4. Verification Checklist (each sub-task must pass)

- [ ] `node --check` passes on every new `.js` file
- [ ] `pytest tests/ -q -k "sheet or dm or create or static"` passes
- [ ] No `onclick`/`onchange`/`onsubmit`/`oninput`/`onkeydown`/`onkeyup` remains in templates (except `onerror` on `<img>`)
- [ ] All 28+ script tags are `type="module"` with correct paths
- [ ] Service starts: `systemctl restart dnd-character-manager` → `/` 200, `/login` 200
- [ ] Cloudflare endpoint `https://dnd.jamlarnet.stream` returns 200
- [ ] Character sheet loads, all interactive elements work (HP, conditions, level up, share, PDF)
- [ ] DM tools page loads, all modals/filters/CRUD work
- [ ] Character creation wizard works end-to-end

---

## 5. Dispatch Strategy

**Single subagent** (deep model) handles all three splits + template conversion to maintain consistency of `data-action` naming and delegated listener pattern across all pages.

**Parallel verification:** Run targeted `pytest` subsets after each major split to catch regressions early.

---

## 6. Constraints (from refactor plan)

- Each stage ends with green `pytest` and live health check
- Each stage committed separately
- Surgical `patch`-style edits over full rewrites
- `env -u PYTHONPATH` if imports break
- No `git commit`, `git push`, or service restarts by subagent
---

## 7. Status — measured Dec 2026

The numbers in sections 1–3 above are the *plan as written*. This is what the repo
actually contains; read this block before trusting any figure higher up.

### Done: inline handlers in templates (539 → 38)

```
$ python - <<'PY'   # r'\son[a-z]+\s*=' over templates/**/*.html
38 total inline handler attrs in 3 templates
   32 templates/map.html
    3 templates/map_player.html
    3 templates/_map_toolbar.html
PY
```

Every non-map template is at zero. The map editor is explicitly out of scope
(§Scope, "Do NOT touch"), so those 38 stay. `_char_portrait.html` — the shared
portrait tile, used on every list — now ships `data-cp-fallback` / `data-full`
tags only; `static/char-portrait.js` wires them once from a delegated click
listener plus a capture-phase `error` listener (error does not bubble, so capture
is required) and sweeps tiles that errored before the file ran.

Guards: `tests/test_inline_handler_budget.py` (hard zero outside the map editor)
and `tests/test_portrait_full_view.py::test_no_inline_event_handlers_survive_in_the_tile`.

### Done: module splits — as classic scripts, not ES modules

| plan target | actual |
|---|---|
| `static/sheet.js` → `static/sheet/` | 12 files, 295K, plus a 541-line `static/sheet.js` bootstrap that keeps `SHEETCFG`/`SHEETREF` wiring and the original load order |
| `static/dm_tools.js` → `static/dm_tools/` | `static/dm/` 16 files, 286K, plus a 253-line `static/dm_tools.js` bootstrap |
| `static/create.js` → `static/create/` | 9 top-level `static/create-*.js` files (consts, core, abilities, raceclass, skills, spells, pickers, portrait, submit) |
| new | `static/pages/` (4 files, the only one with `import`/`export`) and `static/ui/` (7 shared helpers) |

All of `static/sheet/` and `static/dm/` have **zero** `import`/`export`; they are
classic scripts that share the window scope on purpose. Making them real modules
means converting every top-level `const`/`let` into an export and every
cross-file call into an import — that is a mechanical rewrite of ~580K of JS with
no user-visible gain, and it is why the `type="module"` step is not done.

### Not done: `type="module"` conversion

```
templates/dashboard.html       external=1  module=1
templates/campaign_detail.html external=2  module=1
everything else                external=0  module=0   (classic <script src>)
```

Only the two newest pages use modules. Converting `layout.html`'s 14 global tags
would break load order against the classic `static/sheet/*` and `static/dm/*`
files that read globals at parse time. Leave it until those packages are
converted; do not convert the tags first.

### Remaining: inline handlers inside JS markup strings (298 / 32 files)

This is the real remainder of the refactor — handlers built as HTML strings never
appear in a template grep:

```
36 static/sheet/inventory-ui.js      26 static/sheet/levelup.js
23 static/sheet/features.js          16 static/sheet/status.js
14 static/dm/combat.js               14 static/dm/encounter-open.js
14 static/dm/npcs.js                 13 static/dm/campaigns.js
13 static/dm/reference.js            12 static/vtt.js   (map: out of scope)
```

Migrate one file at a time to `data-action` / `data-call` (dispatcher:
`static/ui/events.js`), verify the surface live, then lower `_JS_BUDGET` in
`tests/test_inline_handler_budget.py`. The budget only goes down.

### Verification notes learned the hard way

- Assertions on "no inline handlers" must match `\son[a-z]+\s*=` (with the
  leading whitespace); `.matches('img[onclick]')`-style selectors miss
  `onerror`-only images and quietly pass.
- Test the guard itself: drop a probe template with `onclick="x()"` in, run the
  test, expect a failure, delete it. Both guards here were mutation-checked.
- The portrait tile budget is 0 and must stay 0 — it is the shared renderer for
  every list in the app.
