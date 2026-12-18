"""Static checks over the whole expected file map.

``check_references`` proves that every link, import, literal path and symlink
target resolves inside the map. ``check_route_boundaries`` proves that each
route's loaded text keeps its boundary: the shared-checkout route is
self-contained and mandates no workflow step, and the pull-request route
mandates no default-branch write, merge or workflow artifact.
"""

from __future__ import annotations

import json
import posixpath
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import GENERATED_DIR
from .filemap import BlockEntry, FileEntry, FileMap, LinkEntry

# Consumer files a generated document may point at without being in the map.
CONSUMER_ALLOWLIST = (
    "ai-rules.yaml",
    "ai-rules.yml",
    "ai-rules.json",
    "Makefile",
    "tasks/",
    "tasks",
    ".ai-local/",
)
# Packaged scripts the consumer's installed package provides.
INSTALLER_PATHS = (".ai-rules/install.sh", ".ai-rules/setup.sh")

LINK_RE = re.compile(r"!?\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
IMPORT_RE = re.compile(r"^@(\S+)\s*$", re.M)
GENERATED_PATH_RE = re.compile(re.escape(GENERATED_DIR) + r"/[A-Za-z0-9_./-]*")
BARE_PATH_RE = re.compile(
    r"(?:(?<![\w/.\-$}])|(?<=\}/))((?:rules|agents|skills|templates|routes|scripts)/[A-Za-z0-9_./-]*)"
)
LEGACY_ROOT_RE = re.compile(r"(?<![\w.-])\.ai-rules/[A-Za-z0-9_./-]*")
FENCE_RE = re.compile(r"^(```|~~~)")
URL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")


def _strip_fences(text: str) -> str:
    out: List[str] = []
    fenced = False
    for line in text.split("\n"):
        if FENCE_RE.match(line.strip()):
            fenced = not fenced
            out.append("")
            continue
        out.append("" if fenced else line)
    return "\n".join(out)


def _exists(path: str, filemap: FileMap) -> bool:
    path = path.rstrip("/")
    if path in filemap:
        return True
    prefix = path + "/"
    return any(key.startswith(prefix) for key in filemap)


def _normalize(base_dir: str, target: str) -> str:
    joined = posixpath.normpath(posixpath.join(base_dir, target)) if base_dir else posixpath.normpath(target)
    return joined


def _allowed_consumer(path: str) -> bool:
    for allowed in CONSUMER_ALLOWLIST:
        if allowed.endswith("/"):
            if path == allowed.rstrip("/") or path.startswith(allowed):
                return True
        elif path == allowed:
            return True
    return False


def _texts(filemap: FileMap) -> Iterable[Tuple[str, str]]:
    """(path, text) for every entry whose text can hold references."""
    for path, entry in filemap.items():
        if isinstance(entry, FileEntry):
            try:
                text = entry.content.decode("utf-8")
            except UnicodeDecodeError:
                continue
            yield path, text
        elif isinstance(entry, BlockEntry):
            yield path, entry.new_file_prefix + entry.content


def check_references(filemap: FileMap) -> List[str]:
    problems: List[str] = []

    def resolve_link(source: str, target: str, label: str) -> None:
        if not target or target.startswith("#") or URL_RE.match(target):
            return
        target = target.split("#", 1)[0].split("?", 1)[0]
        if not target:
            return
        resolved = _normalize(posixpath.dirname(source), target)
        if resolved.startswith("../") or resolved == "..":
            problems.append("%s: %s %r leaves the consumer repository" % (source, label, target))
        elif _exists(resolved, filemap):
            return
        elif _allowed_consumer(resolved):
            return
        else:
            problems.append("%s: %s %r does not resolve (%s)" % (source, label, target, resolved))

    for path, text in _texts(filemap):
        entry = filemap[path]
        is_markdown = path.endswith((".md", ".mdc"))
        visible = _strip_fences(text) if is_markdown else text
        if is_markdown:
            in_templates = path.startswith(GENERATED_DIR + "/templates/")
            for match in LINK_RE.finditer(visible):
                target = match.group(1)
                if in_templates and not target.startswith("../"):
                    continue  # a template's own example links are placeholders
                resolve_link(path, target, "link")
        if isinstance(entry, BlockEntry):
            for match in IMPORT_RE.finditer(entry.content):
                resolve_link("", match.group(1), "import")
        for match in GENERATED_PATH_RE.finditer(text):
            token = match.group(0).rstrip(".,;:)")
            if not _exists(token, filemap):
                problems.append("%s: literal path %r does not resolve" % (path, token))
        for match in LEGACY_ROOT_RE.finditer(text):
            token = match.group(0).rstrip(".,;:)`")
            if token in INSTALLER_PATHS:
                continue
            problems.append("%s: stale installed-root path %r" % (path, token))
        if is_markdown and path.startswith(GENERATED_DIR + "/"):
            for match in BARE_PATH_RE.finditer(visible):
                token = match.group(1).rstrip(".,;:)`")
                if "..." in token or token.endswith("/..."):
                    continue
                if not token.endswith("/") and not re.search(r"\.[A-Za-z0-9]+$", token):
                    continue  # shorthand such as the link label "rules/12"
                resolved = GENERATED_DIR + "/" + token
                if not _exists(resolved, filemap):
                    problems.append("%s: path %r does not resolve" % (path, token))

    for path, entry in filemap.items():
        if isinstance(entry, LinkEntry):
            resolved = _normalize(posixpath.dirname(path), entry.target)
            if resolved.startswith("../") or not _exists(resolved, filemap):
                problems.append("%s: symlink target %r does not resolve" % (path, entry.target))
            if entry.fallback_copy_of is not None:
                copy = filemap.get(entry.fallback_copy_of)
                if not isinstance(copy, FileEntry):
                    problems.append(
                        "%s: fallback copy source %r is not a generated file" % (path, entry.fallback_copy_of)
                    )
    return sorted(set(problems))


# ------------------------------------------------------------ route boundaries


def load_mandate_patterns(templates_dir: Path) -> Dict[str, Any]:
    with open(templates_dir / "mandate-patterns.json", encoding="utf-8") as handle:
        return json.load(handle)


def _fragments(text: str, prohibition_heading: "re.Pattern[str]") -> Iterable[str]:
    skipping = False
    fenced = False
    for line in text.split("\n"):
        stripped = line.strip()
        if FENCE_RE.match(stripped):
            fenced = not fenced
            continue
        if fenced:
            continue
        heading = re.match(r"^#{1,6}\s+(.*)$", stripped)
        if heading:
            skipping = bool(prohibition_heading.search(heading.group(1)))
            continue
        if skipping or not stripped:
            continue
        stripped = re.sub(r"^(?:[-*+]|\d+\.)\s+", "", stripped)
        stripped = stripped.strip("|").strip()
        for sentence in re.split(r"(?<=[.!?;:])\s+", stripped):
            if sentence:
                yield sentence


def find_mandates(text: str, patterns: List[str], config: Dict[str, Any]) -> List[Tuple[str, str]]:
    negation_prefix = re.compile(config["negation_prefix"], re.I)
    negation_words = re.compile(config["negation_words"], re.I)
    heading = re.compile(config["prohibition_heading"], re.I)
    compiled = [(p, re.compile(p, re.I)) for p in patterns]
    found: List[Tuple[str, str]] = []
    for sentence in _fragments(text, heading):
        if negation_prefix.match(sentence.strip()):
            continue
        for source, pattern in compiled:
            match = pattern.search(sentence)
            if match and not negation_words.search(sentence[: match.start()]):
                found.append((sentence, source))
    return found


def check_route_boundaries(
    filemap: FileMap,
    routes: Dict[str, Any],
    patterns: Optional[Dict[str, Any]] = None,
    templates_dir: Optional[Path] = None,
) -> List[str]:
    """``routes`` is the ``routes`` object of ``routes.json`` (or Route objects)."""
    if patterns is None:
        base = templates_dir or Path(__file__).resolve().parents[1] / "templates"
        patterns = load_mandate_patterns(base)
    problems: List[str] = []
    for route_id, route in routes.items():
        data = route if isinstance(route, dict) else route.to_json()
        loaded = list(data["loaded_files"])
        workflow = data.get("workflow")
        texts: List[Tuple[str, str]] = []
        for rel in loaded:
            entry = filemap.get(GENERATED_DIR + "/" + rel)
            if not isinstance(entry, FileEntry):
                problems.append("route %s: loaded file %s is not generated" % (route_id, rel))
                continue
            texts.append((rel, entry.content.decode("utf-8")))
        if workflow == "edit-only":
            if loaded != [data["file"]]:
                problems.append(
                    "route %s: must load only its own file, loads %s" % (route_id, ", ".join(loaded))
                )
            for rel, text in texts:
                for match in LINK_RE.finditer(text):
                    target = match.group(1).split("#", 1)[0]
                    if target not in ("../AGENTS.md", "") and not URL_RE.match(target):
                        problems.append("route %s: %s links to %s" % (route_id, rel, target))
                for match in re.finditer(r"(?<![\w.-])(?:rules|agents|skills|templates)/[\w./-]+", text):
                    problems.append("route %s: %s names path %s" % (route_id, rel, match.group(0)))
                if ".ai-rules" in text:
                    problems.append("route %s: %s names an ai-rules path" % (route_id, rel))
        keyset = "edit-only" if workflow == "edit-only" else "pull-request" if workflow == "pull-request" else None
        if keyset:
            for rel, text in texts:
                if rel.startswith("rules/"):
                    continue  # canonical rule text, governed by its own review
                for sentence, pattern in find_mandates(text, patterns[keyset], patterns):
                    problems.append(
                        "route %s: %s mandates a prohibited step: %r (matches %s)"
                        % (route_id, rel, sentence, pattern)
                    )
    return problems
