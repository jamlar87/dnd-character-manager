"""Structural guard for the split classic-script modules.

The Stage 5 split carved `static/sheet.js` and friends into per-area files that
still share window scope. A bad carve can leave a function declaration stranded
*inside* an `if` block — syntactically legal (block-level function declaration),
so `node --check` passes and nothing looks broken, but the function only exists
when that branch runs. That is exactly what happened to `toggleCharacterShare`:

    if (... localStorage.getItem('edit-mode-...') === '1') {
      document.body.classList.add('edit-mode');

    async function toggleCharacterShare() { ... }   /* swallowed by the if */
      const toggleBtn = ...
    }

The share button silently threw ReferenceError for anyone who had not already
enabled edit mode. No JS linter catches it; this test does.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"

FUNC = re.compile(r"^\s*(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(")
BLOCKING_KINDS = ("if", "for", "while", "else", "switch", "try")


def _strip_strings_and_comments(line: str) -> str:
    """Blank out string bodies and drop `//` comments so braces inside them
    do not confuse the depth counter."""
    out = []
    i = 0
    quote = None
    while i < len(line):
        ch = line[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
            out.append(" ")
        else:
            if ch in "\"'`":
                quote = ch
                out.append(" ")
            elif ch == "/" and line[i:i + 2] == "//":
                break
            else:
                out.append(ch)
        i += 1
    return "".join(out)


def _block_kind(head: str) -> str:
    """Classify the statement that opened a brace."""
    h = re.sub(r"^\}\s*", "", head.strip())
    if h.startswith("(") or h.endswith("=>") or "function" in h:
        return "function"
    for kind in ("function", "if", "else", "for", "while", "switch", "try"):
        if re.match(r"^(async\s+)?" + kind + r"\b", h):
            return kind
    return "other"


def _stranded_declarations(path: Path):
    stranded = []
    stack = []
    for lineno, raw in enumerate(path.read_text(errors="replace").split("\n"), 1):
        line = _strip_strings_and_comments(raw)
        match = FUNC.match(line)
        if match and stack:
            blockers = [k for k in stack if k in BLOCKING_KINDS]
            if blockers:
                stranded.append((lineno, match.group(1), blockers[-1]))
        for ch in line:
            if ch == "{":
                stack.append(_block_kind(line.split("{")[0]))
            elif ch == "}":
                if stack:
                    stack.pop()
    return stranded


def test_no_function_declaration_is_stranded_inside_a_control_block():
    offenders = []
    for path in sorted(STATIC.rglob("*.js")):
        for lineno, name, kind in _stranded_declarations(path):
            offenders.append(f"{path.relative_to(ROOT)}:{lineno} {name}() inside {kind}")
    assert not offenders, (
        "function declared inside a control block; it only exists when that "
        "branch runs — dedent it to top level: " + "; ".join(offenders)
    )


def test_share_handler_is_top_level():
    """The specific regression this guard was written for."""
    src = (STATIC / "sheet" / "edit.js").read_text()
    assert re.search(r"^async function toggleCharacterShare\(", src, re.M), (
        "toggleCharacterShare must stay a top-level declaration, not nested "
        "inside the edit-mode restore block"
    )
