"""Every template partial has to be reachable from a page Jinja actually renders.

Four ``_sheet_*.html`` files once shadowed the live sheet: they held <div>s and ids
identical to ``sheet.html`` while no template included them, so edits landed in files
the browser never saw. This test is the tripwire — a new partial that nothing includes
fails here instead of silently rotting.
"""

import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates"

# Partials referenced from a page that is itself only a fragment still count as live;
# these are the roots Jinja renders directly (routed pages + mail/snippet fragments).
_REF_RE = re.compile(r'{%-?\s*(?:include|from|import)\s+"([^"]+)"')


def _partials() -> list[pathlib.Path]:
    return sorted(TEMPLATES.glob("_*.html"))


def _referenced_by_other_files() -> dict[str, set[str]]:
    used: dict[str, set[str]] = {}
    for path in TEMPLATES.glob("*.html"):
        text = path.read_text(encoding="utf-8")
        for target in _REF_RE.findall(text):
            if target != path.name:
                used.setdefault(target, set()).add(path.name)
    return used


def test_every_partial_is_reachable():
    used = _referenced_by_other_files()
    orphans = [p.name for p in _partials() if p.name not in used]
    assert not orphans, (
        "partials nothing includes — UI added there is invisible: "
        f"{orphans}. Delete them or wire them into a rendered page."
    )


@pytest.mark.parametrize("partial", [p.name for p in _partials()])
def test_partial_does_not_duplicate_the_page_it_mirrors(partial):
    """A partial whose ids all exist in a rendered page is a stale copy, not a fragment."""
    text = (TEMPLATES / partial).read_text(encoding="utf-8")
    ids = set(re.findall(r'\bid="([^"]+)"', text))
    if not ids:
        pytest.skip(f"{partial} carries no ids")
    pages = [p for p in TEMPLATES.glob("*.html") if not p.name.startswith("_")]
    rendered = "\n".join(p.read_text(encoding="utf-8") for p in pages)
    overlap = {i for i in ids if f'id="{i}"' in rendered}
    assert len(overlap) < len(ids), (
        f"{partial} duplicates every id in a rendered page ({sorted(overlap)[:5]}...) — "
        "it is a dead copy of live markup"
    )
