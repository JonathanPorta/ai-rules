"""Compatibility-baseline extractor and legacy-CLI capture (stdlib only).

This module reads the canonical shipping files of an ai-rules source tree
directly. It never imports or reads the generator catalog, so the baseline
stays independent of the new generator.

Two entry points:

* ``extract_all(root)`` returns ``{fixture file name: JSON-compatible facts}``
  for the static fixtures.
* ``capture_cli(root)`` runs the legacy ``install.sh`` and ``setup.sh`` from a
  private copy of ``root`` and returns normalized, machine-independent facts.

``dumps`` renders facts deterministically (sorted keys, trailing newline).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Optional, Tuple

# The commit the baseline fixtures are captured from.
PINNED_REVISION = "741aeafc7c2f5150fc8d11cc0b6d988e069bc68c"
# The release tag that resolves to PINNED_REVISION, or None while the pin is a
# commit that no release tag names yet (an approved visible change waiting for
# its release). Never a tag that resolves to another commit.
PINNED_TAG: Optional[str] = "v0.20.0"
# The version PINNED_REVISION's own `.version` carries; its CLI prints it.
PINNED_VERSION = "v0.20.0"

STATIC_FIXTURES = (
    "rules.json",
    "reviewer-entry.json",
    "roles.json",
    "skills.json",
    "platforms.json",
    "agents-md.json",
    "provenance.json",
)
CLI_FIXTURE = "cli.json"

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def dumps(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_MARKER = re.compile(
    r"<!--[ \t]*ai-rules:(?:when|end|region|endregion|line)(?:[ \t]+[a-z]+=\"[^\"\n]*\")*[ \t]*-->"
)


def strip_markers(text: str) -> str:
    """Remove generator markers: the legacy-visible text of a canonical file.

    Conditional markers (``<!-- ai-rules:when ... -->`` and friends) are
    invisible to the legacy flow. A marker alone on its line is dropped with
    its newline; an inline marker is removed in place. The baseline compares
    legacy-visible text only, so fixtures captured from a revision without
    markers stay byte-identical.
    """
    out: List[str] = []
    for chunk in text.splitlines(True):
        body = chunk.rstrip("\r\n")
        if body.strip() and _MARKER.sub("", body).strip() == "":
            continue
        out.append(_MARKER.sub("", chunk))
    return "".join(out)


def read_text(path: str) -> str:
    with open(path, "rb") as handle:
        return strip_markers(handle.read().decode("utf-8"))


def sha256_file(path: str) -> str:
    with open(path, "rb") as handle:
        data = handle.read()
    try:
        data = strip_markers(data.decode("utf-8")).encode("utf-8")
    except UnicodeDecodeError:
        pass
    return sha256_bytes(data)


def collapse(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def split_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """Return (flat key -> raw value, body) for a leading ``---`` block."""
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta: Dict[str, str] = {}
    for index in range(1, len(lines)):
        line = lines[index]
        if line.strip() == "---":
            return meta, "\n".join(lines[index + 1:])
        match = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if match:
            meta[match.group(1)] = match.group(2).strip()
    return meta, text


def sections(text: str) -> List[Tuple[str, str]]:
    """Split on level-2 headings (outside code fences): [(heading, body)]."""
    out: List[Tuple[str, List[str]]] = []
    fenced = False
    for line in text.split("\n"):
        if line.startswith("```"):
            fenced = not fenced
        match = None if fenced else re.match(r"^## (.+?)\s*$", line)
        if match:
            out.append((match.group(1), []))
        elif out:
            out[-1][1].append(line)
    return [(heading, "\n".join(body)) for heading, body in out]


def headings(text: str) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    fenced = False
    for line in text.split("\n"):
        if line.startswith("```"):
            fenced = not fenced
            continue
        match = None if fenced else re.match(r"^(#{1,6}) (.+?)\s*$", line)
        if match:
            found.append({"level": len(match.group(1)), "text": match.group(2)})
    return found


# --------------------------------------------------------------------- rules


def _agents_lists(agents_md: str) -> Dict[str, List[Dict[str, Any]]]:
    """Rule entries of AGENTS.md by list, in document order."""
    lists: Dict[str, List[Dict[str, Any]]] = {
        "required": [],
        "domain": [],
        "optional-available": [],
        "optional-enabled": [],
    }
    current: Optional[str] = None
    for line in agents_md.split("\n"):
        heading = re.match(r"^## (.+?)\s*$", line)
        if heading:
            name = heading.group(1)
            current = {
                "Required Rules": "required",
                "Domain Rule Sets": "domain",
            }.get(name)
            if name == "Optional Rules":
                current = "optional"
            continue
        if current in ("optional", "optional-available", "optional-enabled"):
            if line.strip() == "**Available:**":
                current = "optional-available"
                continue
            if line.strip() == "**Enabled:**":
                current = "optional-enabled"
                continue
            if current == "optional":
                continue
        if current is None:
            continue
        match = re.match(
            r"^(?:(\d+)\.|-)\s+\[(.+?)\]\((.+?)\)\s+\u2014\s+(.*)$", line
        )
        if match:
            lists[current].append(
                {"title": match.group(2), "path": match.group(3), "summary": match.group(4)}
            )
    return lists


def _rule_files(root: str) -> List[str]:
    found: List[str] = []
    base = os.path.join(root, "rules")
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames.sort()
        for name in sorted(filenames):
            if name.endswith(".md"):
                rel = os.path.relpath(os.path.join(dirpath, name), root)
                found.append(rel.replace(os.sep, "/"))
    return sorted(found)


def extract_rules(root: str) -> Dict[str, Any]:
    agents_md = read_text(os.path.join(root, "AGENTS.md"))
    lists = _agents_lists(agents_md)
    membership: Dict[str, str] = {}
    order: Dict[str, int] = {}
    position = 0
    for list_name in ("required", "domain", "optional-available", "optional-enabled"):
        for entry in lists[list_name]:
            membership[entry["path"]] = list_name
            order[entry["path"]] = position
            position += 1

    rules: List[Dict[str, Any]] = []
    for rel in _rule_files(root):
        filename = rel.rsplit("/", 1)[-1]
        match = re.match(r"^(\d+)-(.+)\.md$", filename)
        text = read_text(os.path.join(root, rel))
        title = ""
        fenced = False
        for line in text.split("\n"):
            if line.startswith("```"):
                fenced = not fenced
            if not fenced and line.startswith("# "):
                title = line[2:].strip()
                break
        rules.append(
            {
                "number": int(match.group(1)) if match else None,
                "id": match.group(2) if match else filename[:-3],
                "filename": filename,
                "path": rel,
                "title": title,
                "agents_md_list": membership.get(rel),
                "agents_md_position": order.get(rel),
                "sha256": sha256_file(os.path.join(root, rel)),
            }
        )
    rules.sort(key=lambda r: (r["number"] is None, r["number"], r["path"]))

    loading = read_text(os.path.join(root, "docs", "rule-loading-order.md"))
    loading_sections: List[Dict[str, Any]] = []
    parts = re.split(r"^## ", loading, flags=re.M)[1:]
    for part in parts:
        head, _, body = part.partition("\n")
        loading_sections.append(
            {
                "heading": head.strip(),
                "rule_paths": re.findall(r"`(rules/[^`\s]+?\.md)`", body),
            }
        )
    return {
        "agents_md_lists": {
            name: [entry["path"] for entry in entries] for name, entries in lists.items()
        },
        "agents_md_entries": lists,
        "loading_order": loading_sections,
        "rule_count": len(rules),
        "rules": rules,
    }


# ------------------------------------------------------------------ reviewer


def _bullets(block: str) -> List[str]:
    items: List[List[str]] = []
    for line in block.split("\n"):
        if re.match(r"^- ", line):
            items.append([line[2:]])
        elif items and line.startswith("  ") and line.strip():
            items[-1].append(line.strip())
        elif not line.strip():
            continue
        elif items:
            break
    return [collapse(" ".join(item)) for item in items]


def extract_reviewer_entry(root: str) -> Dict[str, Any]:
    agents_md = read_text(os.path.join(root, "AGENTS.md"))
    route = ""
    for heading, body in sections(agents_md):
        if heading == "Choose Your Route":
            route = body
    normalized = collapse(route)

    reviewer = read_text(os.path.join(root, "agents", "reviewer.md"))
    entry: List[str] = []
    triggers: List[Dict[str, str]] = []
    match = re.search(r"\*\*Load at entry[^\n]*\*\*\s*\n(.*?)(?=\n\*\*)", reviewer, re.S)
    if match:
        entry = _bullets(match.group(1))
    table = re.search(r"\*\*Load on demand[^\n]*\*\*\s*\n(.*?)(?:\n\n|\Z)", reviewer, re.S)
    if table:
        for line in table.group(1).split("\n"):
            cells = [collapse(c) for c in line.strip().strip("|").split(" | ")]
            if len(cells) != 3 or cells[0] in ("Rule",) or set(cells[0]) <= set("-"):
                continue
            triggers.append({"rule": cells[0], "trigger": cells[1], "where": cells[2]})
    inline = re.search(
        r"\*\*Minimum inline essentials:\*\*\s*\n(.*?)(?=\n\*\*)", reviewer, re.S
    )
    return {
        "choose_your_route": {
            "sha256": sha256_bytes(normalized.encode("utf-8")),
            "normalized_text": normalized,
        },
        "reviewer_entry_loads": entry,
        "reviewer_inline_essentials": _bullets(inline.group(1)) if inline else [],
        "reviewer_on_demand_triggers": triggers,
    }


# --------------------------------------------------------------------- roles


def _tree_entry(path: str, rel: str) -> Dict[str, Any]:
    if os.path.islink(path):
        return {"path": rel, "kind": "symlink", "target": os.readlink(path)}
    return {"path": rel, "kind": "file", "sha256": sha256_file(path)}


def extract_roles(root: str) -> Dict[str, Any]:
    roles: List[Dict[str, Any]] = []
    agents_dir = os.path.join(root, "agents")
    for name in sorted(os.listdir(agents_dir)):
        if not name.endswith(".md"):
            continue
        path = os.path.join(agents_dir, name)
        meta, _ = split_frontmatter(read_text(path))
        roles.append(
            {
                "file": "agents/" + name,
                "name": meta.get("name"),
                "description": meta.get("description"),
                "tools": meta.get("tools"),
                "frontmatter_keys": sorted(meta),
                "sha256": sha256_file(path),
            }
        )
    github: List[Dict[str, Any]] = []
    gh_dir = os.path.join(root, ".github", "agents")
    if os.path.isdir(gh_dir):
        for name in sorted(os.listdir(gh_dir)):
            entry = _tree_entry(os.path.join(gh_dir, name), ".github/agents/" + name)
            if entry["kind"] == "file":
                meta, _ = split_frontmatter(read_text(os.path.join(gh_dir, name)))
                entry["frontmatter"] = meta
            github.append(entry)
    return {"agents": roles, "github_agents": github}


# -------------------------------------------------------------------- skills


def extract_skills(root: str) -> Dict[str, Any]:
    skills: List[Dict[str, Any]] = []
    base = os.path.join(root, "skills")
    for name in sorted(os.listdir(base)):
        folder = os.path.join(base, name)
        if not os.path.isdir(folder):
            continue
        files: List[Dict[str, Any]] = []
        for dirpath, dirnames, filenames in os.walk(folder):
            dirnames.sort()
            for fname in sorted(filenames):
                full = os.path.join(dirpath, fname)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                files.append(_tree_entry(full, rel))
        meta: Dict[str, str] = {}
        skill_md = os.path.join(folder, "SKILL.md")
        if os.path.isfile(skill_md):
            meta, _ = split_frontmatter(read_text(skill_md))
        skills.append(
            {
                "folder": name,
                "frontmatter": meta,
                "frontmatter_keys": sorted(meta),
                "files": files,
            }
        )
    return {"skills": skills}


# ----------------------------------------------------------------- platforms


def _bash_array(text: str, name: str) -> List[str]:
    match = re.search(r"^%s=\(\n(.*?)^\)" % re.escape(name), text, re.S | re.M)
    if not match:
        return []
    return re.findall(r'^\s*"(.*)"\s*$', match.group(1), re.M)


def extract_platforms(root: str) -> Dict[str, Any]:
    setup = read_text(os.path.join(root, "setup.sh"))
    default = re.search(r'^DEFAULT_PLATFORMS="(.*)"', setup, re.M)
    stubs_dir = os.path.join(root, "templates", "platform-stubs")
    platforms: List[Dict[str, Any]] = []
    for row in _bash_array(setup, "PLATFORMS_TABLE"):
        name, dest, template, desc = row.split("|", 3)
        template_path = os.path.join(stubs_dir, template)
        text = read_text(template_path)
        platforms.append(
            {
                "name": name,
                "destination": dest,
                "template": template,
                "description": desc,
                "template_sha256": sha256_bytes(text.encode("utf-8")),
                "template_text": text,
            }
        )
    wiring = []
    for row in _bash_array(setup, "SKILLS_TABLE"):
        name, target, mode = row.split("|", 2)
        wiring.append({"platform": name, "skills_dir": target, "mode": mode})
    native = []
    for row in _bash_array(setup, "NATIVE_AGENTS_TABLE"):
        plat, source, target, link = row.split("|", 3)
        native.append(
            {"platform": plat, "source": source, "target": target, "link_target": link}
        )
    return {
        "default_platforms": default.group(1) if default else None,
        "platforms": platforms,
        "skills_wiring": wiring,
        "native_agents": native,
        "template_files": sorted(os.listdir(stubs_dir)),
    }


# ------------------------------------------------------------------ AGENTS.md


def extract_agents_md(root: str) -> Dict[str, Any]:
    path = os.path.join(root, "AGENTS.md")
    text = read_text(path)
    parts = dict(sections(text))
    principles = re.findall(r"^\d+\.\s+\*\*(.+?)\*\*", parts.get("Core Principles", ""), re.M)
    lists = _agents_lists(text)
    return {
        "sha256": sha256_file(path),
        "headings": headings(text),
        "core_principles": principles,
        "required_rules": lists["required"],
        "domain_rule_sets": lists["domain"],
        "optional_available": lists["optional-available"],
        "optional_enabled": lists["optional-enabled"],
    }


def provenance() -> Dict[str, Any]:
    return {"revision": PINNED_REVISION, "tag": PINNED_TAG}


def extract_all(root: str) -> Dict[str, Any]:
    return {
        "rules.json": extract_rules(root),
        "reviewer-entry.json": extract_reviewer_entry(root),
        "roles.json": extract_roles(root),
        "skills.json": extract_skills(root),
        "platforms.json": extract_platforms(root),
        "agents-md.json": extract_agents_md(root),
        "provenance.json": provenance(),
    }


# ---------------------------------------------------------------- legacy CLI


def _clean_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("AI_RULES_", "GIT_"))
    }
    env.update({"LC_ALL": "C", "NO_COLOR": "1", "TERM": "dumb", "HOME": env.get("HOME", "/")})
    if extra:
        env.update(extra)
    return env


def _normalizer(*paths: str):
    variants = set()
    for path in paths:
        variants.add(path)
        variants.add(os.path.realpath(path))
    ordered = sorted(variants, key=len, reverse=True)

    def normalize(text: str) -> str:
        text = _ANSI.sub("", text)
        for variant in ordered:
            text = text.replace(variant, "<TMP>")
        return text.replace("\r\n", "\n")

    return normalize


def _run(args: List[str], cwd: str, env: Dict[str, str], normalize) -> Dict[str, Any]:
    proc = subprocess.run(
        args,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=120,
    )
    return {
        "exit_code": proc.returncode,
        "stdout": normalize(proc.stdout.decode("utf-8", "replace")),
        "stderr": normalize(proc.stderr.decode("utf-8", "replace")),
    }


def _copy_tree(source: str, dest: str) -> None:
    shutil.copytree(
        source,
        dest,
        symlinks=True,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "_site", ".DS_Store"),
    )


def _git(args: List[str], cwd: str) -> None:
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main"] + args,
        cwd=cwd,
        env=_clean_env({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )


def _make_consumer(base: str, name: str, tree: str) -> str:
    consumer = os.path.join(base, name)
    os.makedirs(consumer)
    _git(["init", "-q"], consumer)
    _git(["config", "user.name", "Baseline"], consumer)
    _git(["config", "user.email", "baseline@example.invalid"], consumer)
    _copy_tree(tree, os.path.join(consumer, ".ai-rules"))
    return consumer


def _created(consumer: str) -> List[Dict[str, Any]]:
    listing: List[Dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(consumer):
        rel_dir = os.path.relpath(dirpath, consumer)
        if rel_dir == ".":
            dirnames[:] = [d for d in dirnames if d not in (".git", ".ai-rules")]
        dirnames.sort()
        kept = []
        for name in sorted(dirnames):
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                kept.append(name)
        for name in sorted(filenames) + kept:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, consumer).replace(os.sep, "/")
            if rel_dir == "." and name in (".git", ".ai-rules"):
                continue
            listing.append(_tree_entry(full, rel))
    listing.sort(key=lambda item: item["path"])
    # os.walk reports symlinked directories in dirnames; drop duplicates of
    # symlinks that were also followed into.
    seen = {item["path"] for item in listing if item["kind"] == "symlink"}
    return [
        item
        for item in listing
        if item["kind"] == "symlink" or not any(item["path"].startswith(s + "/") for s in seen)
    ]


def capture_cli(root: str) -> Dict[str, Any]:
    """Run the legacy scripts from a private copy of ``root``."""
    result: Dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="baseline-cli-") as base:
        tree = os.path.join(base, "tree")
        _copy_tree(root, tree)
        normalize = _normalizer(base)
        install = os.path.join(tree, "install.sh")
        setup = os.path.join(tree, "setup.sh")
        env = _clean_env({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull})

        scratch = os.path.join(base, "scratch")
        os.makedirs(scratch)
        result["install --help"] = _run(["bash", install, "--help"], scratch, env, normalize)
        result["install --bogus"] = _run(["bash", install, "--bogus"], scratch, env, normalize)
        result["install --check (no repo)"] = _run(
            ["bash", install, "--check"],
            scratch,
            dict(env, AI_RULES_LATEST_TAG="v9.9.9"),
            normalize,
        )
        result["setup --help"] = _run(["bash", setup, "--help"], scratch, env, normalize)
        result["setup --list"] = _run(["bash", setup, "--list"], scratch, env, normalize)
        result["setup --bogus"] = _run(["bash", setup, "--bogus"], scratch, env, normalize)

        runs = (
            ("defaults", "consumer-defaults", []),
            ("platforms all", "consumer-all", ["--platforms", "all"]),
            ("no skills", "consumer-no-skills", ["--no-skills"]),
        )
        for label, dirname, extra in runs:
            consumer = _make_consumer(base, dirname, tree)
            run = _run(
                ["bash", os.path.join(consumer, ".ai-rules", "setup.sh")] + extra,
                consumer,
                env,
                normalize,
            )
            run["created"] = _created(consumer)
            result["setup " + label] = run
            if label == "defaults":
                result["setup --check after defaults"] = _run(
                    ["bash", os.path.join(consumer, ".ai-rules", "setup.sh"), "--check"],
                    consumer,
                    env,
                    normalize,
                )
    return result
