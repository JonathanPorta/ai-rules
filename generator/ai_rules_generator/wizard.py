"""The ``init`` questions, driven by injected ``input_fn`` and ``output``.

Public API::

    class Cancelled(Exception)
    run_wizard(catalog, *, file_flat, cli_flat, input_fn, output) -> dict

Order: checkout workflow, remote workflow, groups, individual exceptions (a
"change individual rules? [y/N]" gate, then one prompt per selectable rule),
platforms, skills and native agents (only asked while copilot is selected).
Every prompt shows the key, the current value and the consequence of each
choice, all taken from the catalog. Enter keeps the current value; ``b`` or
``back`` returns to the previous question; ``q`` or ``cancel`` cancels; ``?``
shows the help again. An accept-all shortcut is offered first. Keys already
given with ``--set`` are skipped because the command line wins.

Cancel and end-of-input raise ``Cancelled``. The CLI maps that to exit code 2
("cancelled; nothing was written"), while a missing terminal without ``--yes``
is exit code 3 (blocked, "run with --yes or from a terminal"). Both leave the
tree unchanged because the wizard writes nothing.

The return value is a flat ``{"dotted.key": value}`` dict of interactive edits
only: an answer equal to the value it would have had without that answer is
not an edit.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Set

from .catalog import Catalog
from .resolve import evaluate_layers

GATE = "@individual-rules"
_CANCEL = {"q", "quit", "cancel"}
_BACK = {"b", "back"}
_YES = {"y", "yes", "true", "on"}
_NO = {"n", "no", "false", "off"}


class Cancelled(Exception):
    """The user cancelled or input ended. Nothing has been written."""


def _label(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return "[" + ", ".join(value) + "]" if value else "[] (portable instructions only)"
    return str(value)


class _Session:
    def __init__(self, catalog: Catalog, file_flat: Dict[str, Any], cli_flat: Dict[str, Any],
                 input_fn: Callable[[str], str], output: Any) -> None:
        self.catalog = catalog
        self.file_flat = file_flat
        self.cli_flat = cli_flat
        self.input_fn = input_fn
        self.out = output
        self.answers: Dict[str, Any] = {}
        self.gate_open = False
        self.notified: Set[str] = set()

    # -- state ---------------------------------------------------------

    def values(self, answers: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        layers = [(self.file_flat, "file"), (self.answers if answers is None else answers, "interactive"),
                  (self.cli_flat, "cli")]
        return evaluate_layers(self.catalog, layers)[0]

    def current(self, key: str) -> Any:
        return self.values()[key]

    def say(self, text: str = "") -> None:
        self.out.write(text + "\n")

    def ask(self, prompt: str) -> str:
        try:
            line = self.input_fn(prompt)
        except EOFError:
            raise Cancelled("input ended before the questions were answered")
        if line is None:
            raise Cancelled("input ended before the questions were answered")
        return line.strip()

    # -- steps ---------------------------------------------------------

    def steps(self) -> List[str]:
        keys = self.catalog.config_keys()
        settings = [k for k in keys if k != "version" and not k.startswith("rules.")]
        rules = [k for k in keys if k.startswith("rules.")]
        head = [k for k in ("workflows.shared-local", "workflows.remote-github", "domains.design") if k in settings]
        rest = [k for k in settings if k not in head]
        return head + [GATE] + rules + rest

    def skipped(self, step: str) -> bool:
        if step == GATE:
            return False
        if step in self.cli_flat:
            return True
        if step.startswith("rules.") and not self.gate_open:
            return True
        if step == "agents.implementer-cloud":
            return "copilot" not in self.current("platforms")
        return False

    # -- presentation --------------------------------------------------

    def describe(self, key: str) -> None:
        info = self.catalog.key_info(key)
        cur = self.current(key)
        self.say("")
        self.say("%s   (current: %s)" % (key, _label(cur)))
        self.say("  " + info.help)
        if info.applicability:
            self.say("  Applies: " + info.applicability)
        if info.type == "enum":
            for i, v in enumerate(info.values, 1):
                mark = "*" if v == cur else " "
                self.say("  %s %d) %s: %s" % (mark, i, v, info.effect.get(str(v), "")))
        elif info.type == "boolean":
            for v in (True, False):
                mark = "*" if v == cur else " "
                self.say("  %s %s: %s" % (mark, "yes" if v else "no", info.effect.get("true" if v else "false", "")))
        elif info.type == "list":
            for v in info.values:
                mark = "*" if v in cur else " "
                self.say("  %s %s: %s" % (mark, v, info.effect.get(str(v), "")))
            self.say("  Enter names separated by commas, or none for an empty list.")
        self.say("  Enter keeps %s. b back, q cancel, ? help." % _label(cur))

    # -- parsing -------------------------------------------------------

    def parse(self, key: str, text: str) -> Any:
        """Return the typed value or raise ValueError with a user message."""
        info = self.catalog.key_info(key)
        low = text.lower()
        if info.type == "boolean":
            if low in _YES:
                return True
            if low in _NO:
                return False
            raise ValueError("answer yes or no")
        if info.type == "enum":
            names = [str(v) for v in info.values]
            if low.isdigit() and 1 <= int(low) <= len(names):
                return names[int(low) - 1]
            if text in names:
                return text
            raise ValueError("choose one of: " + ", ".join(names))
        if info.type == "list":
            if low in ("none", "[]", "-"):
                return []
            if text.startswith("["):
                try:
                    items = json.loads(text)
                except ValueError:
                    raise ValueError("write names separated by commas")
                if not isinstance(items, list) or any(not isinstance(i, str) for i in items):
                    raise ValueError("write names separated by commas")
            else:
                items = [t for t in text.replace(",", " ").split() if t]
            allowed = [str(v) for v in info.values]
            bad = [i for i in items if i not in allowed]
            if bad:
                raise ValueError("%s is not one of: %s" % (bad[0], ", ".join(allowed)))
            if len(set(items)) != len(items):
                raise ValueError("list each platform once")
            return sorted(items, key=allowed.index)
        raise ValueError("unsupported setting type")  # pragma: no cover

    def record(self, key: str, value: Any) -> None:
        rest = {k: v for k, v in self.answers.items() if k != key}
        base = self.values(rest)[key]
        if value == base:
            self.answers.pop(key, None)
        else:
            self.answers[key] = value

    # -- interaction ---------------------------------------------------

    def ask_key(self, key: str) -> str:
        """Returns 'ok' or 'back'."""
        self.describe(key)
        while True:
            text = self.ask("> ")
            low = text.lower()
            if low in _CANCEL:
                raise Cancelled("cancelled")
            if low in _BACK:
                return "back"
            if text == "?":
                self.describe(key)
                continue
            if text == "":
                return "ok"
            try:
                value = self.parse(key, text)
            except ValueError as exc:
                self.say("  Not understood: %s." % exc)
                continue
            self.record(key, value)
            return "ok"

    def ask_gate(self) -> str:
        rules = [k for k in self.catalog.config_keys() if k.startswith("rules.")]
        vals = self.values()
        on = sum(1 for k in rules if vals[k])
        self.say("")
        self.say("Individual rules   (%d of %d selectable rules are on)" % (on, len(rules)))
        self.say("  Override a single rule, for example to keep one design rule while the design group is off.")
        default = "y" if self.gate_open else "n"
        while True:
            text = self.ask("Change individual rules? [%s] " % ("Y/n" if self.gate_open else "y/N"))
            low = text.lower()
            if low in _CANCEL:
                raise Cancelled("cancelled")
            if low in _BACK:
                return "back"
            if text == "?":
                self.say("  Answer y to be asked about each selectable rule, n or Enter to keep them as they are.")
                continue
            if text == "":
                low = default
            if low in _YES:
                self.gate_open = True
                return "ok"
            if low in _NO:
                self.gate_open = False
                return "ok"
            self.say("  Not understood: answer yes or no.")

    def run(self) -> Dict[str, Any]:
        while True:
            self.say("Configure ai-rules. Every question shows the current value and what each choice does.")
            text = self.ask("Accept all current values? [Y/n] ").lower()
            if text in _CANCEL:
                raise Cancelled("cancelled")
            if text in _BACK:
                self.say("  This is the first question.")
                continue
            if text == "?":
                self.say("  Y keeps every current value and asks nothing more. n walks through each setting.")
                continue
            if text in ("", "y", "yes"):
                return {}
            if text in ("n", "no"):
                break
            self.say("  Not understood: answer yes or no.")
        steps = self.steps()
        i = 0
        direction = 1
        while i < len(steps):
            step = steps[i]
            if self.skipped(step):
                if step in self.cli_flat and step not in self.notified and direction == 1:
                    self.notified.add(step)
                    self.say("")
                    self.say("%s is set with --set; the command line wins, so it is not asked." % step)
                i += direction
                if i < 0:
                    i, direction = 0, 1
                continue
            result = self.ask_gate() if step == GATE else self.ask_key(step)
            if result == "back":
                if not any(not self.skipped(s) for s in steps[:i]):
                    self.say("  This is the first question.")
                    continue
                direction = -1
                i -= 1
            else:
                direction = 1
                i += 1
            if i < 0:
                i, direction = 0, 1
        self._settle_agents()
        return dict(self.answers)

    def _settle_agents(self) -> None:
        key = "agents.implementer-cloud"
        if key in self.cli_flat:
            return
        vals = self.values()
        if vals[key] is True and "copilot" not in vals["platforms"]:
            self.say("")
            self.say("copilot is not selected, so %s is set to false." % key)
            self.record(key, False)


def run_wizard(catalog: Catalog, *, file_flat: Dict[str, Any], cli_flat: Dict[str, Any],
               input_fn: Callable[[str], str], output: Any) -> Dict[str, Any]:
    return _Session(catalog, file_flat, cli_flat, input_fn, output).run()
