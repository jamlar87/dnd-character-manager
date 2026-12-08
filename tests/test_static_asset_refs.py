"""Every static asset a template points at must exist on disk.

Two rounds of dead-partial cleanup removed files that templates still
referenced, and a rename under ``static/`` silently 404s every page that
loads it (the browser just runs without behaviour). Neither failure shows up
in a Python test unless something reads the template and the file together.

These tests do exactly that: parse the templates for ``/static/...`` refs and
check the target exists. Per-file asset lists kept in Python
(``SHEET_JS_PARTS``, ``DM_TOOLS_JS_PARTS``, the create wizard's part loop) are
checked the same way, because their names never appear literally in HTML.
"""
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
TEMPLATES = REPO / "templates"
STATIC = REPO / "static"

STATIC_REF = re.compile(r'(?:src|href)="(/static/[^"?#]+)')
# {{ part }} style refs are resolved from the Python lists checked below.
TEMPLATED = re.compile(r"\{")


def _template_files():
    return sorted(TEMPLATES.rglob("*.html"))


def _literal_refs():
    """(template name, asset path) for every non-templated /static/ reference."""
    refs = []
    for path in _template_files():
        text = path.read_text(errors="replace")
        for match in STATIC_REF.finditer(text):
            ref = match.group(1)
            if TEMPLATED.search(ref):
                continue
            refs.append((path.relative_to(REPO).as_posix(), ref))
    return refs


def _asset_exists(ref):
    return (REPO / ref.lstrip("/")).is_file()


def test_every_literal_static_reference_resolves():
    missing = [
        f"{tpl} -> {ref}"
        for tpl, ref in _literal_refs()
        if not _asset_exists(ref)
    ]
    assert not missing, "templates point at static assets that do not exist: %s" % missing


def test_the_scan_finds_the_pages_it_is_meant_to_cover():
    """A regex that matches nothing would pass the check above for free."""
    refs = {ref for _, ref in _literal_refs()}
    assert len(refs) >= 20, "only %d literal static refs found — the scan broke" % len(refs)
    assert "/static/sheet.js" in refs or "/static/layout.js" in refs


def test_the_sheet_bundle_parts_all_exist():
    from core.http import SHEET_JS_PARTS

    assert SHEET_JS_PARTS, "the sheet bundle must declare its parts"
    missing = [p for p in SHEET_JS_PARTS if not (STATIC / p).is_file()]
    assert not missing, "sheet_js_parts names files missing from static/: %s" % missing


def test_the_dm_tools_bundle_parts_all_exist():
    from core.http import DM_TOOLS_JS_PARTS

    assert DM_TOOLS_JS_PARTS, "the dm tools bundle must declare its parts"
    missing = [p for p in DM_TOOLS_JS_PARTS if not (STATIC / p).is_file()]
    assert not missing, "dm_tools_js_parts names files missing from static/: %s" % missing


def test_the_create_wizard_parts_all_exist():
    """create.html loops over an inline list; nothing else validates it."""
    text = (TEMPLATES / "create.html").read_text()
    match = re.search(r"\{% for _create_part in \[(.*?)\] %\}", text, re.S)
    assert match, "create.html no longer loops over a literal part list"
    parts = re.findall(r"'([^']+)'", match.group(1))
    assert len(parts) >= 5, "create wizard part list shrank to %d entries" % len(parts)
    missing = [p for p in parts if not (STATIC / p).is_file()]
    assert not missing, "create.html names files missing from static/: %s" % missing


def test_static_javascript_is_syntactically_valid():
    """A renamed file is caught above; a half-written one is caught here."""
    node = pytest.importorskip("shutil").which("node")
    if not node:
        pytest.skip("node not installed")
    import subprocess

    broken = []
    for path in sorted(STATIC.rglob("*.js")):
        res = subprocess.run(
            [node, "--check", str(path)], capture_output=True, text=True
        )
        if res.returncode != 0:
            broken.append(f"{path.relative_to(REPO)}: {res.stderr.strip().splitlines()[-1:]}")
    assert not broken, "static JavaScript fails a syntax check: %s" % broken
