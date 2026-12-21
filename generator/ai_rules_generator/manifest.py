"""The ownership manifest: ``.ai-rules-generated/manifest.json``.

Deterministic and path-free: format version, source version and digest,
normalized config digest, and one entry per owned file, managed region or link
sorted by relative path. It never lists itself and carries no timestamp,
source path or provenance, so identical inputs reproduce identical bytes in
any directory.

The manifest is never trusted to authorize a destination: ``load_manifest``
validates every path, and ``plan`` bounds destinations independently.
"""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import GENERATED_DIR, MANIFEST_NAME
from .errors import BlockedError
from .filemap import FileMap, render_block_text
from .safefile import read_regular

MANIFEST_FORMAT = 1
MANIFEST_REL = GENERATED_DIR + "/" + MANIFEST_NAME
JOURNAL_REL = GENERATED_DIR + "/.apply-journal.json"

# Destinations outside the generated tree that the generator may ever own.
FIXED_DESTINATIONS = frozenset([
    "AGENTS.md",
    "CLAUDE.md",
    ".github/copilot-instructions.md",
    ".cursor/rules/ai-rules.mdc",
    ".windsurf/rules/ai-rules.md",
    ".github/agents/implementer-cloud.agent.md",
])
SKILL_LINK_RE = re.compile(r"^\.(?:claude|windsurf|github)/skills/[^/]+$")
KINDS = ("file", "block", "symlink", "copy")
_ALLOWED_KEYS = {
    "file": {"path", "kind", "sha256"},
    "block": {"path", "kind", "block_id", "sha256", "created_file", "separator_before", "separator_after"},
    "symlink": {"path", "kind", "target"},
    "copy": {"path", "kind", "sha256", "copy_of"},
}


# The only block separators the planner can record (plan.py ``_block``). The text added before a block is the
# destination's new-file prefix (the frontmatter template of cursor and windsurf, empty elsewhere) or the line ending
# added after a frontmatter closer that lacks one; the text added after a block is the single newline that
# separates it from the user's text. Bytes are only ever taken back when they equal something this release writes:
# an unrecognised ``separator_after``, or ``separator_before`` on a destination without a prefix template, makes the
# manifest invalid. An unrecognised ``separator_before`` on a prefix-template destination (cursor, windsurf) may be
# the prefix an earlier release wrote, so it is dropped on load (treated as not recorded) and stays in the file.
_BLOCK_PREFIX_TEMPLATES = {
    ".cursor/rules/ai-rules.mdc": "cursor",
    ".windsurf/rules/ai-rules.md": "windsurf",
}
_LINE_ENDINGS = ("\n", "\r\n")
_SEPARATOR_AFTER = ("\n",)


def allowed_separators(path: str, package_root: Optional[Path] = None) -> Dict[str, frozenset]:
    """The generator-owned values of ``separator_before`` and ``separator_after`` for the block at ``path``."""
    before = set(_LINE_ENDINGS)
    template = _BLOCK_PREFIX_TEMPLATES.get(path)
    if template:
        root = Path(package_root) if package_root is not None else Path(__file__).resolve().parents[2]
        try:
            frontmatter = root / "generator" / "templates" / "blocks" / ("%s.frontmatter.md" % template)
            before.add(frontmatter.read_text(encoding="utf-8"))  # package-side read
        except OSError:
            pass  # without the template no prefix can be proven, so only the line endings are recognised
    return {"separator_before": frozenset(before), "separator_after": frozenset(_SEPARATOR_AFTER)}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def path_problem(path: Any) -> Optional[str]:
    """Why ``path`` is not a safe consumer-relative POSIX path, or ``None``."""
    if not isinstance(path, str) or not path:
        return "path must be a non-empty string"
    if "\x00" in path or "\\" in path:
        return "path contains a forbidden character"
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return "path must be relative, not absolute"
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return "path has an empty, '.' or '..' segment"
    if posixpath.normpath(path) != path:
        return "path is not normalized"
    return None


def allowed_destination(path: str, desired: Optional[Any] = None) -> bool:
    """Is ``path`` somewhere the generator may own? Independent of any manifest."""
    if path_problem(path) is not None:
        return False
    if path == MANIFEST_REL or path == JOURNAL_REL:
        return False
    if desired is not None and path in desired:
        return True
    if path.startswith(GENERATED_DIR + "/"):
        return True
    return path in FIXED_DESTINATIONS or bool(SKILL_LINK_RE.match(path))


AGENT_LINK = ".github/agents/implementer-cloud.agent.md"


def kind_allowed(path: str, kind: str) -> bool:
    """May the generator own ``path`` as ``kind``? A manifest cannot widen this."""
    if kind == "file":
        return path.startswith(GENERATED_DIR + "/")
    if kind == "block":
        return path in FIXED_DESTINATIONS and path != AGENT_LINK
    return bool(SKILL_LINK_RE.match(path)) or path == AGENT_LINK


def config_digest(config: Dict[str, Any]) -> str:
    text = json.dumps(config, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + sha256_bytes(text.encode("utf-8"))


def source_digest(desired: FileMap) -> str:
    items: List[Any] = []
    for path in sorted(desired):
        entry = desired[path]
        if entry.kind == "file":
            items.append([path, "file", sha256_bytes(entry.content), oct(entry.mode)])
        elif entry.kind == "block":
            items.append([path, "block", entry.block_id, sha256_bytes(render_block_text(entry).encode("utf-8")),
                          sha256_bytes(entry.new_file_prefix.encode("utf-8"))])
        else:
            items.append([path, "symlink", entry.target, entry.fallback_copy_of])
    text = json.dumps(items, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + sha256_bytes(text.encode("utf-8"))


def source_version(package_root: Path) -> Optional[str]:
    try:
        text = (Path(package_root) / ".version").read_text(encoding="utf-8")  # package-side read
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        if line.startswith("tag="):
            return line[4:].strip() or None
    return None


_RELEASE_TAG_RE = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")


def is_release_tag(value: Any) -> bool:
    """True for a release tag as the release workflow writes it: ``v<major>.<minor>.<patch>``."""
    return isinstance(value, str) and _RELEASE_TAG_RE.fullmatch(value) is not None


def build_manifest(desired: FileMap, config: Dict[str, Any], package_root: Path,
                   entries: List[Dict[str, Any]], version: Optional[str] = None) -> bytes:
    """The manifest bytes; ``version`` replaces the package's own release tag (used to compare manifests)."""
    document = {
        "format": MANIFEST_FORMAT,
        "source": {"version": version or source_version(package_root), "digest": source_digest(desired)},
        "config_digest": config_digest(config),
        "entries": sorted(entries, key=lambda e: e["path"]),
    }
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


class Manifest:
    def __init__(self, entries: Dict[str, Dict[str, Any]], raw: bytes) -> None:
        self.entries = entries
        self.raw = raw


def load_manifest(consumer_root: Path, package_root: Optional[Path] = None) -> Optional[Manifest]:
    """The recorded manifest, ``None`` when absent. Strict: anything odd is ``BlockedError``."""
    path = Path(consumer_root) / MANIFEST_REL
    try:
        raw = read_regular(str(path), label=MANIFEST_REL)
    except FileNotFoundError:
        return None
    except (OSError, NotADirectoryError) as exc:
        raise BlockedError("cannot read %s: %s" % (MANIFEST_REL, exc))

    def bad(message: str) -> BlockedError:
        return BlockedError("invalid manifest %s: %s. Inspect it, then delete it (it is regenerated) "
                            "and rerun generate; nothing was changed" % (MANIFEST_REL, message))

    try:
        document = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise bad("not valid JSON (%s)" % exc)
    if not isinstance(document, dict):
        raise bad("top level is not an object")
    if document.get("format") != MANIFEST_FORMAT:
        raise bad("unknown format %r (expected %d)" % (document.get("format"), MANIFEST_FORMAT))
    listed = document.get("entries")
    if not isinstance(listed, list):
        raise bad("'entries' is not a list")
    entries: Dict[str, Dict[str, Any]] = {}
    for position, item in enumerate(listed):
        if not isinstance(item, dict):
            raise bad("invalid manifest paths: entry %d is not an object" % position)
        item_path = item.get("path")
        problem = path_problem(item_path)
        if problem:
            raise bad("invalid manifest paths: entry %d (%r): %s" % (position, item_path, problem))
        if not allowed_destination(item_path):
            raise bad("invalid manifest paths: entry %r is outside the allowed generator destinations" % item_path)
        if item_path in entries:
            raise bad("invalid manifest paths: duplicate entry %r" % item_path)
        kind = item.get("kind")
        if kind not in KINDS:
            raise bad("entry %r has unknown kind %r" % (item_path, kind))
        if not kind_allowed(item_path, kind):
            raise bad("invalid manifest paths: entry %r cannot be owned as a %s" % (item_path, kind))
        extra = set(item) - _ALLOWED_KEYS[kind]
        if extra:
            raise bad("entry %r has unexpected field %s" % (item_path, sorted(extra)[0]))
        for key in _ALLOWED_KEYS[kind] - {"created_file", "separator_before", "separator_after"}:
            if not isinstance(item.get(key), str) or not item.get(key):
                raise bad("entry %r: %s must be a non-empty string" % (item_path, key))
        if kind == "block" and not isinstance(item.get("created_file"), bool):
            raise bad("entry %r: created_file must be true or false" % item_path)
        for key in ("separator_before", "separator_after"):  # optional: the bytes this tool added around a block
            if key in item and (not isinstance(item[key], str) or not item[key]):
                raise bad("entry %r: %s must be a non-empty string when present" % (item_path, key))
            if key in item and item[key] not in allowed_separators(item_path, package_root)[key]:
                if key == "separator_before" and item_path in _BLOCK_PREFIX_TEMPLATES:
                    del item[key]  # possibly an earlier release's prefix: not recorded, so never taken back
                    continue
                raise bad("entry %r: %s %r is not a separator this tool writes (it could cover your text)"
                          % (item_path, key, item[key]))
        if kind == "copy" and not allowed_destination(item["copy_of"]):
            raise bad("invalid manifest paths: entry %r has a bad copy_of" % item_path)
        entries[item_path] = item
    return Manifest(entries, raw)
