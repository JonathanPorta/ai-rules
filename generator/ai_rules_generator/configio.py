"""Locate the consumer, discover its config and parse it strictly.

Public API::

    find_consumer_root(project_root, cwd, package_root) -> Path
    discover_config(consumer_root) -> Optional[Path]
    resolve_config_path(consumer_root, explicit, must_exist=True) -> Path
    config_format(path, text=None) -> "yaml" | "json"
    parse_config(path, label=None) -> dict
    parse_config_text(text, fmt, label) -> dict
    display_path(consumer_root, path) -> str

Every function raises ``UsageError`` (exit 2) for bad input and never writes.
A config that exists but cannot be read raises ``BlockedError`` (exit 3).
Both YAML and JSON parse into the same JSON-compatible object: only dict,
list, str, int, bool and None survive, floats and timestamps are rejected,
and so are duplicate keys, anchors, aliases, merge keys, tags, multiple
documents and non-string keys.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, List, Optional, Tuple

from .errors import BlockedError, Diagnostic, UsageError
from .safefile import read_regular, special_kind

CONFIG_NAMES = ("ai-rules.yaml", "ai-rules.yml", "ai-rules.json")
DOTFILE_NAME = ".ai-rules"
CONFIG_SUFFIXES = (".yaml", ".yml", ".json")  # what a new or explicitly named config may end in


def is_config_destination(rel_path: str) -> bool:
    """May ``init`` save a config at this consumer-relative POSIX path? Used by recovery, which must agree with init:
    a supported suffix, the discovered names, or the extensionless ``.ai-rules`` file."""
    name = rel_path.rsplit("/", 1)[-1]
    return name == DOTFILE_NAME or name in CONFIG_NAMES or os.path.splitext(name)[1].lower() in CONFIG_SUFFIXES
DEFAULT_NEW_CONFIG = "ai-rules.yaml"


# ---------------------------------------------------------------------------
# Consumer root and config discovery
# ---------------------------------------------------------------------------


def _same(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve()
    except OSError:
        return False


def find_consumer_root(project_root: Optional[str], cwd: Path, package_root: Path) -> Path:
    """Return the consumer root or raise ``UsageError`` before anything is written."""
    cwd = Path(cwd)
    if project_root:
        candidate = Path(project_root)
        if not candidate.is_absolute():
            candidate = cwd / candidate
        if not candidate.exists():
            raise UsageError(
                "invalid consumer: --project-root %s does not exist" % project_root,
                [Diagnostic("directory not found", source="--project-root", value=str(project_root),
                            hint="pass the root directory of the repository to generate for")],
            )
        if not candidate.is_dir():
            raise UsageError(
                "invalid consumer: --project-root %s is not a directory" % project_root,
                [Diagnostic("not a directory", source="--project-root", value=str(project_root),
                            hint="pass the root directory of the repository to generate for")],
            )
        root = candidate.resolve()
    else:
        try:
            proc = subprocess.run(
                ["git", "-C", str(cwd), "rev-parse", "--show-toplevel"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
            )
        except OSError as exc:
            raise UsageError("cannot find the consumer root: git is not usable (%s); pass --project-root DIR" % exc)
        top = proc.stdout.strip()
        if proc.returncode != 0 or not top:
            raise UsageError(
                "no consumer found: %s is not inside a Git repository; run from the consumer "
                "repository or pass --project-root DIR" % cwd
            )
        root = Path(top).resolve()
    package = Path(package_root)
    if _same(root, package) or _inside(root, package):
        # The package root and everything below it are upstream sources. A
        # consumer that contains the installed package (.ai-rules/) is fine.
        raise UsageError(
            "refusing to write into the generator's own source checkout (%s); "
            "pass --project-root DIR for the consumer repository" % root
        )
    return root


def _inside(path: Path, parent: Path) -> bool:
    """True when ``path`` is a strict descendant of ``parent`` (both resolved)."""
    try:
        resolved, base = Path(path).resolve(), Path(parent).resolve()
    except OSError:
        return False
    return base in resolved.parents


def _refuse_special(path: Path, label: str) -> None:
    """A FIFO, socket or device where a config may live is refused (exit 3), never silently skipped or opened."""
    kind = special_kind(str(path))
    if kind:
        raise BlockedError("cannot read %s: it is a %s, not a regular file; nothing was changed. "
                           "Move it aside, then rerun" % (label, kind))


def _refuse_dangling(path: Path, label: str) -> None:
    """A config candidate that is a symlink whose target is missing is refused (exit 3), never skipped.

    Skipping it would regenerate the repository from the catalog defaults as if no config had been written.
    """
    if os.path.islink(str(path)) and not os.path.exists(str(path)):
        try:
            target = " (-> %s)" % os.readlink(str(path))
        except OSError:
            target = ""
        raise BlockedError("cannot read %s: it is a symbolic link whose target is missing%s; nothing was changed. "
                           "Restore the target or remove the link, then rerun" % (label, target))


def discover_config(consumer_root: Path) -> Optional[Path]:
    """At most one of ai-rules.yaml/.yml/.json, or a regular ``.ai-rules`` file."""
    root = Path(consumer_root)
    found: List[Path] = []
    for name in CONFIG_NAMES:
        p = root / name
        _refuse_special(p, name)
        _refuse_dangling(p, name)
        if p.is_file():
            found.append(p)
    dot = root / DOTFILE_NAME
    _refuse_special(dot, DOTFILE_NAME)
    _refuse_dangling(dot, DOTFILE_NAME)
    if dot.is_file() and not dot.is_dir():
        found.append(dot)
    if len(found) > 1:
        names = ", ".join(p.name for p in found)
        raise UsageError(
            "multiple config files found: %s; choose one with --config PATH" % names,
            [Diagnostic("ambiguous config", source=p.name, hint="pass --config %s" % p.name) for p in found],
        )
    return found[0] if found else None


def resolve_config_path(consumer_root: Path, explicit: str, must_exist: bool = True) -> Path:
    p = Path(explicit)
    if not p.is_absolute():
        p = Path(consumer_root) / p
    if p.is_dir():
        hint = "a .ai-rules directory is the installed package, never a config" if p.name == DOTFILE_NAME else None
        raise UsageError(
            "--config %s is a directory, not a config file" % explicit,
            [Diagnostic("not a file", source="--config", value=explicit, hint=hint or "name a YAML or JSON file")],
        )
    _refuse_special(p, explicit)
    if must_exist and not p.is_file():
        raise UsageError(
            "--config %s does not exist" % explicit,
            [Diagnostic("config file not found", source="--config", value=explicit,
                        hint="check the path (relative paths resolve against the consumer root) or run 'init'")],
        )
    return p


def display_path(consumer_root: Path, path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(Path(consumer_root).resolve()).as_posix()
    except ValueError:
        return str(path)


def config_format(path: Path, text: Optional[str] = None) -> str:
    suffix = Path(path).suffix.lower()
    if suffix == ".json":
        return "json"
    if suffix in (".yaml", ".yml"):
        return "yaml"
    if text is not None and text.lstrip().startswith("{"):
        return "json"
    return "yaml"


# ---------------------------------------------------------------------------
# Strict parsing
# ---------------------------------------------------------------------------


def _fail(label: str, message: str, path: Optional[str] = None, value: Optional[str] = None,
          hint: Optional[str] = None) -> UsageError:
    return UsageError(
        "invalid configuration in %s" % label,
        [Diagnostic(message, source=label, path=path, value=value, hint=hint)],
    )


def _dup_hook(label: str):
    def hook(pairs: List[Tuple[str, Any]]) -> dict:
        out: dict = {}
        for k, v in pairs:
            if k in out:
                raise _fail(label, "duplicate key", path=k, value=k, hint="remove the repeated key %r" % k)
            out[k] = v
        return out
    return hook


def _walk_plain(label: str, obj: Any, path: str) -> Any:
    """Verify the loaded YAML contains only JSON types; return a clean copy."""
    if obj is None or isinstance(obj, (bool, str)):
        return obj
    if isinstance(obj, int):
        return int(obj)
    if isinstance(obj, float):
        raise _fail(label, "floating-point numbers are not allowed", path=path or None, value=repr(obj),
                    hint="use an integer, a string or a boolean")
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if not isinstance(k, str):
                raise _fail(label, "keys must be strings", path=(path + "." if path else "") + str(k),
                            value=repr(k), hint="quote the key, for example \"%s\"" % k)
            out[k] = _walk_plain(label, v, (path + "." if path else "") + k)
        return out
    if isinstance(obj, (list, tuple)):
        return [_walk_plain(label, v, "%s[%d]" % (path, i)) for i, v in enumerate(obj)]
    raise _fail(label, "unsupported YAML value of type %s" % type(obj).__name__, path=path or None,
                value=repr(obj), hint="use only mappings, lists, strings, integers and booleans")


def _yaml_parse(text: str, label: str) -> Any:
    from ruamel.yaml import YAML
    from ruamel.yaml import events as ev
    from ruamel.yaml.error import YAMLError

    yaml = YAML(typ="safe", pure=True)
    yaml.allow_duplicate_keys = False
    try:
        docs = 0
        for e in yaml.parse(text):
            line = getattr(getattr(e, "start_mark", None), "line", None)
            where = "line %d" % (line + 1) if line is not None else None
            if isinstance(e, ev.DocumentStartEvent):
                docs += 1
                if docs > 1:
                    raise _fail(label, "multiple YAML documents are not allowed", path=where,
                                hint="keep a single document and remove the '---' separators after the first")
            elif isinstance(e, ev.AliasEvent):
                raise _fail(label, "YAML aliases are not allowed", path=where, value="*" + str(e.anchor),
                            hint="write the value out instead of using an alias")
            elif isinstance(e, (ev.ScalarEvent, ev.MappingStartEvent, ev.SequenceStartEvent)):
                if getattr(e, "anchor", None):
                    raise _fail(label, "YAML anchors are not allowed", path=where, value="&" + str(e.anchor),
                                hint="remove the anchor and write the value out where it is used")
                if getattr(e, "tag", None):
                    raise _fail(label, "unsupported YAML tag", path=where, value=str(e.tag),
                                hint="remove the tag; only plain mappings, lists, strings, integers and booleans are allowed")
                if (isinstance(e, ev.ScalarEvent) and e.value == "<<"
                        and e.style in (None, "") and e.implicit[0]):
                    raise _fail(label, "YAML merge keys are not allowed", path=where, value="<<",
                                hint="write the merged keys out explicitly")
        data = yaml.load(text)
    except UsageError:
        raise
    except YAMLError as exc:
        mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
        line = "line %d" % (mark.line + 1) if mark is not None else None
        problem = getattr(exc, "problem", None) or str(exc).strip().splitlines()[0]
        name = type(exc).__name__
        if name == "DuplicateKeyError":
            raise _fail(label, "duplicate key", path=line, value=str(problem),
                        hint="remove the repeated key")
        raise _fail(label, "malformed YAML: %s" % problem, path=line,
                    hint="fix the syntax near that line")
    return data


def parse_config_text(text: str, fmt: str, label: str) -> dict:
    if text.startswith("\ufeff"):
        text = text[1:]
    if not text.strip():
        raise _fail(label, "the file is empty", hint="write 'version: 1' for the defaults")
    if fmt == "json":
        def bad_float(s: str) -> Any:
            raise _fail(label, "floating-point numbers are not allowed", value=s,
                        hint="use an integer, a string or a boolean")

        def bad_const(s: str) -> Any:
            raise _fail(label, "%s is not allowed" % s, value=s)

        try:
            data = json.loads(text, object_pairs_hook=_dup_hook(label), parse_float=bad_float,
                              parse_constant=bad_const)
        except UsageError:
            raise
        except ValueError as exc:
            raise _fail(label, "malformed JSON: %s" % exc, hint="fix the syntax or validate it with a JSON linter")
    else:
        data = _walk_plain(label, _yaml_parse(text, label), "")
        if data is None:
            raise _fail(label, "the file is empty (only comments)", hint="write 'version: 1' for the defaults")
    if not isinstance(data, dict):
        raise _fail(label, "the top level must be a mapping of settings", value=type(data).__name__ if data is not None else "null",
                    hint="start with 'version: 1' followed by the settings you want to change")
    return data


def parse_config(path: Path, label: Optional[str] = None) -> dict:
    p = Path(path)
    label = label or p.name
    try:
        raw = read_regular(str(p), label=label)
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError) as exc:
        # The path itself is wrong: invalid input.
        raise UsageError("cannot read %s: %s" % (label, exc.strerror or exc))
    except OSError as exc:
        # The file is there but cannot be read: an I/O failure, not bad input.
        raise BlockedError("cannot read %s: %s" % (label, exc.strerror or exc))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _fail(label, "the file is not valid UTF-8", hint="save the file as UTF-8")
    return parse_config_text(text, config_format(p, text), label)
