"""Command line: ``python -m ai_rules_generator <init|generate> [options]``.

Exit codes: 0 success or clean check, 1 drift under ``--check``, 2 invalid
input or usage (including an explicit cancel or end of input during ``init``),
3 blocked writes, a missing terminal without ``--yes``, missing runtime or
I/O failures.

Everything that can be validated happens before the single call to
``run_engine`` (see ``engine.py``), so invalid input exits 2 before any write.
This module never writes to the consumer.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, TextIO

from .catalog import Catalog, load_catalog
from .configio import (
    CONFIG_SUFFIXES, DEFAULT_NEW_CONFIG, config_format, discover_config, display_path, find_consumer_root, parse_config,
    resolve_config_path,
)
from .engine import ConfigInput, ConfigSave, run_engine
from .errors import EXIT_BLOCKED, EXIT_OK, EXIT_USAGE, BlockedError, GeneratorError, UsageError
from .resolve import dump_config, flatten, minimal_config, parse_set_args, resolve
from .safefile import read_regular
from .wizard import Cancelled, run_wizard

PROG = "install.sh"
VAULT_EXAMPLES = """\
  {prog} generate --config ai-rules.yaml
  {prog} generate --no-config --set version=1 \\
    --set workflows.shared-local=edit-only \\
    --set workflows.remote-github=pull-request \\
    --set domains.design=false \\
    --set rules.human-copyable-outputs=false
"""


class _Exit(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args: Any, streams: Any = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._streams = streams

    def _print_message(self, message: str, file: Any = None) -> None:
        if not message:
            return
        target = self._streams.err if file is sys.stderr else self._streams.out
        target.write(message)

    def error(self, message: str) -> Any:  # type: ignore[override]
        self._print_message(self.format_usage() + "%s: error: %s\n" % (self.prog, message), sys.stderr)
        raise _Exit(EXIT_USAGE)

    def exit(self, status: int = 0, message: Optional[str] = None) -> Any:  # type: ignore[override]
        if message:
            self._print_message(message, sys.stderr if status else sys.stdout)
        raise _Exit(status)


class _Streams:
    def __init__(self, out: TextIO, err: TextIO) -> None:
        self.out = out
        self.err = err


# ---------------------------------------------------------------------------
# Help generated from the catalog
# ---------------------------------------------------------------------------


def _default_text(catalog: Catalog, key: str) -> str:
    info = catalog.key_info(key)
    value = catalog.effective_default(key)
    text = json.dumps(value)
    if isinstance(info.default, dict) and "inherit" in info.default:
        return "%s (same as %s unless set)" % (text, info.default["inherit"])
    if isinstance(info.default, dict) and "contains" in info.default:
        c = info.default["contains"]
        return "%s (true when %s contains %s, unless set)" % (text, c["key"], c["value"])
    return text


def settings_reference(catalog: Catalog) -> str:
    lines = [
        "settings (every key works in the config file and as --set KEY=VALUE):",
        "",
    ]
    for key in catalog.config_keys():
        info = catalog.key_info(key)
        if info.type == "list":
            values = "a JSON array of: " + ", ".join(str(v) for v in info.values)
        elif info.type == "boolean":
            values = "true or false"
        elif info.type == "integer":
            values = "integer: " + ", ".join(str(v) for v in info.values) if info.values else "integer"
        else:
            values = "one of: " + ", ".join(str(v) for v in info.values)
        lines.append("  %s  [%s]" % (key, info.type))
        lines.append("      %s" % info.help)
        lines.append("      values:  %s" % values)
        lines.append("      default: %s" % _default_text(catalog, key))
        lines.append("      spell:   %s" % info.cli)
    return "\n".join(lines)


def _epilog(catalog: Catalog, command: str) -> str:
    discover = (
        "discovering settings:\n"
        "  The list above is generated from generator/catalog.json. '%(prog)s generate --print-config'\n"
        "  prints the effective value and the source of every key. The JSON Schema is\n"
        "  schemas/ai-rules.v1.schema.json.\n\n"
        "config discovery:\n"
        "  Without --config, the consumer root is searched for at most one of ai-rules.yaml,\n"
        "  ai-rules.yml, ai-rules.json, or a regular .ai-rules file (a .ai-rules directory is\n"
        "  the installed package and is never read as config). With none, the defaults apply.\n"
        "  Precedence: defaults, then file, then interactive answers, then --set.\n\n"
        "exit codes: 0 ok or clean check, 1 drift (--check), 2 invalid input or usage,\n"
        "  3 blocked write, missing terminal without --yes, missing runtime or I/O failure.\n"
    ) % {"prog": PROG}
    if command == "generate":
        examples = "examples:\n" + VAULT_EXAMPLES.format(prog=PROG) + (
            "  {p} generate --print-config\n  {p} generate --dry-run\n  {p} generate --check\n"
        ).format(p=PROG)
    else:
        examples = "examples:\n" + (
            "  {p} init\n  {p} init --yes\n  {p} init --config ai-rules.json\n"
            "  {p} init --dry-run --set workflows.shared-local=edit-only\n"
        ).format(p=PROG)
    return examples + "\n" + settings_reference(catalog) + "\n\n" + discover


def _build_parser(catalog: Catalog, streams: _Streams) -> _Parser:
    fmt = argparse.RawDescriptionHelpFormatter
    parser = _Parser(prog=PROG, streams=streams, formatter_class=fmt, allow_abbrev=False,
                     description="Generate per-repository AI rule instructions from a small config.")
    sub = parser.add_subparsers(dest="command", metavar="{init,generate}", parser_class=_Parser)
    sub.required = True

    def common(p: _Parser) -> None:
        p.add_argument("--project-root", metavar="DIR", help="consumer repository root (default: the Git top level of the current directory)")
        p.add_argument("--config", metavar="PATH", help="config file (relative paths resolve against the consumer root)")
        p.add_argument("--no-config", action="store_true", help="skip config discovery and use defaults plus --set (conflicts with --config)")
        p.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                       help="override one setting; repeatable; bare enum names, true/false, integers or JSON arrays")
        p.add_argument("--dry-run", action="store_true", help="show relative paths and unified diffs; write nothing")

    g = sub.add_parser("generate", streams=streams, formatter_class=fmt, allow_abbrev=False,
                       help="render the generated instructions from the config",
                       description="Render offline from the local package. No prompts, network or Git changes.",
                       epilog=_epilog(catalog, "generate"))
    common(g)
    g.add_argument("--check", action="store_true", help="report drift against disk and exit 1 when found; never repairs")
    g.add_argument("--print-config", action="store_true", help="print the normalized config and the source of every key as JSON; change nothing")
    i = sub.add_parser("init", streams=streams, formatter_class=fmt, allow_abbrev=False,
                       help="choose settings with prompts, save the config and generate",
                       description="Ask a few questions, preview the diff, then save the config and the generated files.",
                       epilog=_epilog(catalog, "init"))
    common(i)
    i.add_argument("--yes", action="store_true",
                   help="skip prompts: use defaults, existing values and flags; only creates a new config or reuses one unchanged")
    return parser


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def _same_selection(old: Any, new: Any) -> bool:
    """True when two config objects select the same thing.

    Key order and the order of list items (such as ``platforms``) are
    serialization details, not selections.
    """
    def norm(obj: Any) -> Dict[str, Any]:
        return {k: (sorted(v, key=repr) if isinstance(v, list) else v) for k, v in flatten(obj).items()}
    return norm(old) == norm(new)


def _unified(old: str, new: str, name: str, existed: bool) -> str:
    diff = difflib.unified_diff(
        old.splitlines(True), new.splitlines(True),
        fromfile=("a/" + name) if existed else "/dev/null", tofile="b/" + name,
    )
    text = "".join(line if line.endswith("\n") else line + "\n" for line in diff)
    return text


def _make_input(stdin: TextIO, stdout: TextIO):
    def input_fn(prompt: str) -> str:
        stdout.write(prompt)
        stdout.flush()
        line = stdin.readline()
        if line == "":
            raise EOFError
        return line.rstrip("\n")
    return input_fn


def _print_config(resolved: Any, stdout: TextIO) -> None:
    payload = {"config": resolved.config, "sources": {k: resolved.sources[k] for k in sorted(resolved.sources)}}
    stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


def _check_flags(args: argparse.Namespace) -> None:
    if args.no_config and args.config:
        raise UsageError("--no-config conflicts with --config; use one or the other")
    modes = [flag for flag, on in (("--check", getattr(args, "check", False)),
                                   ("--dry-run", args.dry_run),
                                   ("--print-config", getattr(args, "print_config", False))) if on]
    if len(modes) > 1:
        raise UsageError("%s are mutually exclusive; choose one" % " and ".join(modes))


def _text(data: bytes) -> str:
    """UTF-8 text with universal newlines, as ``Path.read_text`` returned it."""
    return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _repair_options(args: argparse.Namespace, root: Path) -> List[str]:
    """The input and root options this run used, in a stable order, for the printed repair command."""
    options: List[str] = []
    if args.project_root:
        options += ["--project-root", str(root)]  # resolved: the repair may run from another directory
    if args.config:
        options += ["--config", args.config]
    if args.no_config:
        options.append("--no-config")
    for item in args.set:
        options += ["--set", item]
    return options


def _run(args: argparse.Namespace, catalog: Catalog, *, stdin: TextIO, stdout: TextIO, stderr: TextIO,
         cwd: Path, package_root: Path, is_tty: Optional[bool]) -> int:
    _check_flags(args)
    root = find_consumer_root(args.project_root, cwd, package_root)
    is_init = args.command == "init"

    path: Optional[Path] = None
    if not args.no_config:
        if args.config:
            path = resolve_config_path(root, args.config, must_exist=not is_init)
        else:
            path = discover_config(root)
    file_config: Optional[Dict[str, Any]] = None
    label: Optional[str] = None
    old_text = ""
    read_config: Optional[ConfigInput] = None
    if path is not None and path.is_file():
        label = display_path(root, path)
        try:
            link = os.readlink(str(path)) if path.is_symlink() else None
            read_config = ConfigInput(path=path, content=read_regular(str(path), label=label), link=link)  # before parsing: a later change is seen
        except OSError:
            read_config = None  # parse_config reports the unreadable file with its own message
        file_config = parse_config(path, label)
        old_text = _text(read_config.content if read_config is not None else read_regular(str(path), label=label))
    cli_sets = parse_set_args(catalog, args.set)
    base = resolve(catalog, file_config=file_config, file_label=label, cli_sets=cli_sets)

    if not is_init:
        if args.print_config:
            _print_config(base, stdout)
            return EXIT_OK
        mode = "check" if args.check else "dry-run" if args.dry_run else "apply"
        return run_engine(mode, catalog=catalog, resolved=base, consumer_root=root, package_root=package_root,
                          stdout=stdout, stderr=stderr, config_input=read_config,
                          repair_options=_repair_options(args, root))

    # ---- init -----------------------------------------------------------
    interactive = not args.yes
    if interactive:
        tty = is_tty if is_tty is not None else bool(getattr(stdin, "isatty", lambda: False)())
        if not tty:
            raise BlockedError("init needs a terminal for its questions: run it from a terminal, "
                               "or pass --yes to use defaults, existing values and flags")
    if path is not None:
        target = path
    elif args.config:
        target = resolve_config_path(root, args.config, must_exist=False)
    else:
        target = Path(root) / DEFAULT_NEW_CONFIG
    existed = target.is_file()
    target_link = os.readlink(str(target)) if existed and target.is_symlink() else None
    preimage = read_regular(str(target), label=display_path(root, target)) if existed else None  # the exact bytes this run read and will diff against
    if not existed and target.exists():
        raise UsageError("%s exists and is not a regular file" % display_path(root, target))
    if existed and file_config is None:  # --no-config over an existing file: it would be rewritten
        old_text = _text(preimage)
    if existed:
        fmt = config_format(target, old_text)
    else:
        suffix = target.suffix.lower()
        if suffix not in CONFIG_SUFFIXES:
            raise UsageError("cannot create %s: a new config must end in .yaml, .yml or .json" % display_path(root, target))
        fmt = config_format(target)

    edits: Dict[str, Any] = {}
    if interactive:
        try:
            edits = run_wizard(catalog, file_flat=flatten(file_config) if file_config else {},
                               cli_flat=cli_sets, input_fn=_make_input(stdin, stdout), output=stdout)
        except Cancelled:
            stderr.write("cancelled; nothing was written\n")
            return EXIT_USAGE
    final = resolve(catalog, file_config=file_config, file_label=label, interactive=edits, cli_sets=cli_sets)
    keep = set(flatten(file_config) if file_config else {}) | set(edits) | set(cli_sets)
    schema_url = file_config.get("$schema") if isinstance(file_config, dict) and isinstance(file_config.get("$schema"), str) else None
    new_obj = minimal_config(catalog, final, keep, schema_url)
    content = dump_config(new_obj, fmt)
    name = display_path(root, target)

    config_save: Optional[ConfigSave] = None
    if existed and file_config is not None and _same_selection(file_config, new_obj):
        # Semantically unchanged: keep the file's own bytes and ordering.
        stdout.write("config %s is unchanged\n" % name)
    elif existed and old_text == content:
        stdout.write("config %s is unchanged\n" % name)
    else:
        diff = _unified(old_text if existed else "", content, name, existed)
        stdout.write(("config %s:\n" % ("changes to " + name if existed else "to create " + name)) + diff)
        if existed and args.yes:
            raise BlockedError(
                "init --yes only creates a new config or reuses one unchanged; saving these changes would "
                "rewrite %s. Review the diff above and run 'init' without --yes from a terminal" % name)
        config_save = ConfigSave(path=target, content=content, existed=existed, preimage=preimage)

    def engine(mode: str, warn: bool = True) -> int:
        return run_engine(mode, warn_ignored_paths=warn, catalog=catalog, resolved=final, consumer_root=root, package_root=package_root,
                          config_save=config_save, stdout=stdout, stderr=stderr,
                          config_input=ConfigInput(path=target, content=preimage, link=target_link))

    if args.dry_run:
        return engine("dry-run")
    if interactive:
        code = engine("dry-run")
        if code != EXIT_OK:
            return code
        answer = _make_input(stdin, stdout)
        try:
            reply = answer("Write the config and the generated files? [y/N] ").strip().lower()
        except EOFError:
            reply = ""
        if reply not in ("y", "yes"):
            stderr.write("cancelled; nothing was written\n")
            return EXIT_USAGE
    # The interactive preview already printed the ignored-path warning; do not repeat it after confirmation.
    return engine("apply", warn=not interactive)


def main(argv: Optional[List[str]] = None, *, stdin: Optional[TextIO] = None, stdout: Optional[TextIO] = None,
         stderr: Optional[TextIO] = None, cwd: Optional[Path] = None, package_root: Optional[Path] = None,
         is_tty: Optional[bool] = None) -> int:
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    inp = stdin if stdin is not None else sys.stdin
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if package_root is None:
            from .dev import package_root as default_root
            package_root = default_root()
        package_root = Path(package_root)
        catalog = load_catalog(package_root)
        parser = _build_parser(catalog, _Streams(out, err))
        try:
            args = parser.parse_args(argv)
        except _Exit as done:
            return done.status
        return _run(args, catalog, stdin=inp, stdout=out, stderr=err,
                    cwd=Path(cwd) if cwd is not None else Path.cwd(), package_root=package_root, is_tty=is_tty)
    except GeneratorError as exc:
        text = exc.render()
        err.write((text if text else type(exc).__name__) + "\n")
        return exc.exit_code
    except BrokenPipeError:  # e.g. `generate --dry-run | head`; keep the interpreter quiet at exit
        try:
            import os
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except (OSError, ValueError, AttributeError):
            pass
        return EXIT_BLOCKED
    except KeyboardInterrupt:
        err.write("cancelled; nothing was written\n")
        return EXIT_USAGE
    except OSError as exc:  # last resort: an I/O problem is a blocked run (3), never a traceback or drift (1)
        where = getattr(exc, "filename", None)
        err.write("blocked: %s%s; nothing was changed by this step. Fix the permissions or move the path aside, "
                  "then rerun\n" % (exc.strerror or exc, " (%s)" % where if where else ""))
        return EXIT_BLOCKED
    except ImportError as exc:
        err.write("the generator environment is missing a dependency (%s); run: generator/run.sh --setup\n" % exc)
        return EXIT_BLOCKED
