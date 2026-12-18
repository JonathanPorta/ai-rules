"""Conditional-content markers in canonical Markdown.

Canonical files stay readable by the legacy flow: every marker is an HTML
comment, invisible when rendered, and removing the markers leaves the legacy
text byte for byte. The renderer never search-and-replaces wording; it only
evaluates these stable identifiers.

Marker kinds (``<!-- ai-rules:KIND attr="value" -->``)::

    when key="K" ... end            content kept only when condition K holds
    region id="R" ... endregion     content replaced by computed text for R
    line key="K"                    the whole line it sits on is kept only
                                    when K holds (used for table rows and
                                    single-line list items)

``when``/``end`` and ``region``/``endregion`` markers sit on their own line
(block form) or inside one line (inline form). A ``line`` marker shares its
line with content. Nesting is limited: a ``when`` cannot contain another
``when`` or a region body marker, and a region cannot contain markers.
Condition keys may be negated with a leading ``!``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from .errors import GeneratorError

KINDS = ("when", "end", "region", "endregion", "line")

TOKEN_RE = re.compile(
    r"<!--[ \t]*ai-rules:(?P<kind>when|end|region|endregion|line)"
    r"(?P<attrs>(?:[ \t]+[a-z]+=\"[^\"\n]*\")*)[ \t]*-->"
)
LOOSE_RE = re.compile(r"<!--[ \t]*ai-rules:(?!generated:)[^>\n]*-->")
ATTR_RE = re.compile(r"([a-z]+)=\"([^\"\n]*)\"")


class MarkerError(GeneratorError):
    """A marker is malformed, unbalanced, unsupported or names an unknown key."""


@dataclass(frozen=True)
class Token:
    kind: str
    attrs: Dict[str, str]
    start: int
    end: int
    line: int
    line_start: int
    line_end: int  # index just past the newline (or end of text)
    own_line: bool

    @property
    def cut(self) -> Tuple[int, int]:
        if self.own_line:
            return (self.line_start, self.line_end)
        return (self.start, self.end)


def strip_markers(text: str) -> str:
    """The legacy-visible text: every marker removed, own-line markers whole."""
    out: List[str] = []
    for chunk in text.splitlines(True):
        body = chunk.rstrip("\r\n")
        if body.strip() and TOKEN_RE.sub("", body).strip() == "":
            continue
        out.append(TOKEN_RE.sub("", chunk))
    return "".join(out)


def parse_tokens(text: str, name: str) -> List[Token]:
    for match in LOOSE_RE.finditer(text):
        if not TOKEN_RE.fullmatch(match.group(0)):
            line = text.count("\n", 0, match.start()) + 1
            raise MarkerError("%s:%d: malformed ai-rules marker: %s" % (name, line, match.group(0)))
    tokens: List[Token] = []
    for match in TOKEN_RE.finditer(text):
        start, end = match.span()
        line_start = text.rfind("\n", 0, start) + 1
        nl = text.find("\n", end)
        line_end = len(text) if nl == -1 else nl + 1
        rest = text[end : nl if nl != -1 else len(text)]
        own = text[line_start:start].strip() == "" and rest.strip() == ""
        attrs = dict(ATTR_RE.findall(match.group("attrs") or ""))
        tokens.append(
            Token(
                kind=match.group("kind"),
                attrs=attrs,
                start=start,
                end=end,
                line=text.count("\n", 0, start) + 1,
                line_start=line_start,
                line_end=line_end,
                own_line=own,
            )
        )
    return tokens


def _need(token: Token, attr: str, name: str) -> str:
    value = token.attrs.get(attr)
    if not value:
        raise MarkerError("%s:%d: %s marker needs %s=\"...\"" % (name, token.line, token.kind, attr))
    extra = set(token.attrs) - {attr}
    if extra:
        raise MarkerError(
            "%s:%d: %s marker has unexpected attribute %s" % (name, token.line, token.kind, sorted(extra)[0])
        )
    return value


RegionFn = Callable[[str, bool], Optional[str]]


def apply_markers(
    text: str,
    name: str,
    condition: Callable[[str], bool],
    regions: Dict[str, RegionFn],
) -> str:
    """Evaluate every marker in ``text`` and return the output text.

    ``condition(key)`` returns the truth of a key without its ``!`` and must
    raise ``KeyError`` for an unknown key. A region function receives the
    canonical body and whether the region is inline; it returns replacement
    text, or ``None`` to keep the canonical body.
    """
    tokens = parse_tokens(text, name)
    if not tokens:
        return text

    def truth(token: Token) -> bool:
        key = _need(token, "key", name)
        negate = key.startswith("!")
        try:
            value = bool(condition(key[1:] if negate else key))
        except KeyError:
            raise MarkerError(
                "%s:%d: unknown condition key %r" % (name, token.line, key)
            ) from None
        return (not value) if negate else value

    edits: List[Tuple[int, int, str]] = []
    stack: List[Tuple[str, Token, bool, int]] = []  # kind, token, keep, body_start
    for token in tokens:
        top = stack[-1] if stack else None
        if token.kind == "line":
            if top is not None and top[0] == "region":
                raise MarkerError("%s:%d: line marker inside a region" % (name, token.line))
            if token.own_line:
                raise MarkerError(
                    "%s:%d: line marker must share its line with content" % (name, token.line)
                )
            keep = truth(token)
            edits.append((token.start, token.end, ""))
            if not keep:
                edits.append((token.line_start, token.line_end, ""))
            continue
        if top is not None and top[0] == "region" and token.kind != "endregion":
            raise MarkerError(
                "%s:%d: %s marker inside a region (line %d) is not supported"
                % (name, token.line, token.kind, top[1].line)
            )
        if token.kind == "when":
            if top is not None:
                raise MarkerError(
                    "%s:%d: nested when markers are not supported (outer on line %d)"
                    % (name, token.line, top[1].line)
                )
            stack.append(("when", token, truth(token), token.cut[1]))
            edits.append((token.cut[0], token.cut[1], ""))
        elif token.kind == "end":
            if top is None or top[0] != "when":
                raise MarkerError("%s:%d: end marker without a matching when" % (name, token.line))
            stack.pop()
            edits.append((token.cut[0], token.cut[1], ""))
            if not top[2]:
                edits.append((top[1].cut[0], token.cut[1], ""))
        elif token.kind == "region":
            if top is not None and top[0] == "region":
                raise MarkerError("%s:%d: nested region" % (name, token.line))
            _need(token, "id", name)
            stack.append(("region", token, True, token.cut[1]))
            edits.append((token.cut[0], token.cut[1], ""))
        elif token.kind == "endregion":
            if top is None or top[0] != "region":
                raise MarkerError(
                    "%s:%d: endregion marker without a matching region" % (name, token.line)
                )
            stack.pop()
            opener = top[1]
            if opener.own_line != token.own_line:
                raise MarkerError(
                    "%s:%d: region on line %d and its endregion must both be own-line or both inline"
                    % (name, token.line, opener.line)
                )
            region_id = opener.attrs["id"]
            fn = regions.get(region_id)
            if fn is None:
                raise MarkerError(
                    "%s:%d: unknown region id %r" % (name, opener.line, region_id)
                )
            body = text[top[3] : token.cut[0]]
            replacement = fn(body, not opener.own_line)
            edits.append((token.cut[0], token.cut[1], ""))
            if replacement is not None:
                edits.append((top[3], token.cut[0], replacement))
    if stack:
        top = stack[-1]
        raise MarkerError(
            "%s:%d: %s marker is never closed" % (name, top[1].line, top[0])
        )

    edits.sort(key=lambda e: (e[0], -e[1]))
    out: List[str] = []
    pos = 0
    for start, end, replacement in edits:
        if start < pos:
            continue
        out.append(text[pos:start])
        out.append(replacement)
        pos = end
    out.append(text[pos:])
    return "".join(out)
