"""Headless Chrome driver for the docs-site copy-button tests (standard library only).

One browser launch runs every scenario. Each scenario is an ``<iframe>`` of an explicit CSS width that loads a copy of
a built docs page with a stub ``<script>`` injected first in ``<head>`` (so it runs before ``search.js``) and a driver
script injected last in ``<body>`` that clicks the first Copy button and reports back with ``postMessage``. The parent
page gathers the reports into ``<script type="application/json" id="result">``, which ``--dump-dom`` prints.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional

BROWSER_ENV = "AI_RULES_TEST_BROWSER"
BROWSER_NAMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
MAC_BROWSERS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)
TIMEOUT_SECONDS = 240
VIRTUAL_MS = 10000

STUB = """<script>(function () {
  var cfg = %(cfg)s;
  var log = { written: null, execSel: null, execCalls: 0 };
  window.__cfg = cfg; window.__log = log;
  if (cfg.clip === "none") {
    Object.defineProperty(navigator, "clipboard", { value: undefined, configurable: true });
  } else {
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: function (t) {
      log.written = t;
      if (window.__cfg.clip === "ok") { return Promise.resolve(); }
      return Promise.reject(new DOMException("denied", "NotAllowedError"));
    } } });
  }
  document.execCommand = function (c) {
    if (c !== "copy") { return false; }
    log.execCalls += 1;
    log.execSel = String(window.getSelection());
    if (window.__cfg.exec === "throw") { throw new Error("blocked"); }
    return window.__cfg.exec === "true";
  };
})();</script>"""

DRIVER = """<script>(function () {
  var name = %(name)s, retry = %(retry)s, wait = %(wait)s;
  function pause(ms) { return new Promise(function (r) { window.setTimeout(r, ms); }); }
  function overflow() {
    var de = document.documentElement, w = window.innerWidth, bad = [];
    Array.prototype.forEach.call(document.querySelectorAll("body *"), function (el) {
      if (el.closest("pre, table")) { return; }
      var r = el.getBoundingClientRect();
      if (r.width && r.right > w + 0.5) { bad.push(el.tagName + "." + el.className); }
    });
    return { doc: de.scrollWidth > de.clientWidth, elements: bad, width: w };
  }
  function region(btn, note) {
    var style = window.getComputedStyle(note), hiddenBy = null, el = note;
    while (el && el.nodeType === 1 && !hiddenBy) {
      var cs = window.getComputedStyle(el);
      if (cs.display === "none" || el.hidden || el.getAttribute("aria-hidden") === "true") { hiddenBy = el.tagName; }
      el = el.parentNode;
    }
    return {
      display: style.display, visibility: style.visibility, connected: note.isConnected,
      rects: note.getClientRects().length, hiddenBy: hiddenBy,
      count: btn.parentNode.querySelectorAll("[role=status]").length,
      same: btn.parentNode.querySelector("[role=status]") === window.__note
    };
  }
  function snap(btn, note, pre) {
    return {
      region: region(btn, note),
      label: btn.textContent, aria: btn.getAttribute("aria-label"), note: note.textContent,
      selection: String(window.getSelection()), written: window.__log.written, execSel: window.__log.execSel,
      overflow: overflow(), preText: pre.textContent
    };
  }
  window.addEventListener("load", function () {
    var btn = document.querySelector(".copy-btn"), pre = document.querySelector("pre[data-copy]");
    var note = btn && btn.parentNode.querySelector("[role=status]");
    var out = { name: name, hasButton: !!btn, hasNote: !!note };
    if (!btn || !note) { parent.postMessage(out, "*"); return; }
    window.__note = note;
    out.regionBefore = region(btn, note);
    out.noteRole = note.getAttribute("role");
    out.noteInPre = pre.contains(note);
    out.noteInWrap = btn.parentNode.contains(note);
    out.beforeText = note.textContent;
    btn.click();
    pause(100).then(function () {
      out.first = snap(btn, note, pre);
      return pause(wait);
    }).then(function () {
      out.later = snap(btn, note, pre);
      if (!retry) { return null; }
      window.__cfg.exec = "true";
      btn.click();
      return pause(100).then(function () { out.retried = snap(btn, note, pre); });
    }).then(function () { parent.postMessage(out, "*"); });
  });
})();</script>"""

HARNESS = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>harness</title></head><body>
%(frames)s
<script>
var expected = %(count)d, results = {};
window.addEventListener("message", function (e) {
  if (!e.data || !e.data.name) { return; }
  results[e.data.name] = e.data;
  if (Object.keys(results).length === expected) {
    var s = document.createElement("script");
    s.type = "application/json"; s.id = "result";
    s.textContent = JSON.stringify(results);
    document.body.appendChild(s);
  }
});
</script></body></html>"""


def find_browser() -> Optional[str]:
    override = os.environ.get(BROWSER_ENV)
    if override:
        return override if os.path.isfile(override) else shutil.which(override)
    for name in BROWSER_NAMES:
        found = shutil.which(name)
        if found:
            return found
    for path in MAC_BROWSERS:
        if os.path.isfile(path):
            return path
    return None


def run_scenarios(browser: str, site: Path, page_rel: str, scenarios: List[Dict], work: Path) -> Dict[str, Dict]:
    """Run every scenario in one headless launch. Raises AssertionError with captured stderr on failure or hang."""
    page = site / page_rel
    source = page.read_text(encoding="utf-8")
    frames = []
    for sc in scenarios:
        name = "%s-%d" % (sc["name"], sc["width"])
        text = source.replace("<head>", "<head>" + STUB % {"cfg": json.dumps({"clip": sc["clip"], "exec": sc["exec"]})}, 1)
        driver = DRIVER % {"name": json.dumps(name), "retry": json.dumps(bool(sc.get("retry"))),
                           "wait": int(sc.get("wait", 0))}
        text = text.replace("</body>", driver + "</body>", 1)
        if STUB[:20] not in text or driver not in text:
            raise AssertionError("could not inject the stub and driver into %s" % page_rel)
        copy = page.parent / ("scenario-%s.html" % name)
        copy.write_text(text, encoding="utf-8")
        frames.append('<iframe src="%s/%s" style="width:%dpx;height:900px;border:0;display:block"></iframe>'
                      % (page.parent.relative_to(site).as_posix(), copy.name, sc["width"]))
    harness = site / "harness.html"
    harness.write_text(HARNESS % {"frames": "\n".join(frames), "count": len(scenarios)}, encoding="utf-8")
    profile = tempfile.mkdtemp(prefix="profile-", dir=str(work))
    cmd = [browser, "--headless=new", "--no-sandbox", "--disable-gpu", "--no-first-run",
           "--allow-file-access-from-files", "--user-data-dir=" + profile, "--window-size=1400,1000",
           "--dump-dom", "--virtual-time-budget=%d" % VIRTUAL_MS, harness.as_uri()]
    out_path, err_path = work / "browser.out", work / "browser.err"
    pattern = re.compile(r'<script type="application/json" id="result">(.*?)</script>', re.S)
    with open(str(out_path), "wb") as out_f, open(str(err_path), "wb") as err_f:
        proc = subprocess.Popen(cmd, stdout=out_f, stderr=err_f, start_new_session=True)
        found = None
        try:
            # Chrome prints the DOM and then can stall for a long while in teardown, so stop at the result, not at exit.
            deadline = time.monotonic() + TIMEOUT_SECONDS
            while time.monotonic() < deadline and not found and proc.poll() is None:
                time.sleep(0.5)
                found = pattern.search(out_path.read_text(encoding="utf-8", errors="replace"))
            found = found or pattern.search(out_path.read_text(encoding="utf-8", errors="replace"))
        finally:
            _kill(proc)
            proc.wait()
            _kill_strays(profile)
            shutil.rmtree(profile, ignore_errors=True)
    if not found:
        err = err_path.read_text(encoding="utf-8", errors="replace")
        raise AssertionError("no result from the browser within %ds (exit %s); stderr:\n%s"
                             % (TIMEOUT_SECONDS, proc.returncode, err[-2000:]))
    return json.loads(found.group(1))


def _kill(proc: "subprocess.Popen[str]") -> None:
    """Kill the browser's own process group (it was started in a new session), never anything else."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _kill_strays(profile: str) -> None:
    """Chrome helpers that left the process group are found by this run's unique profile directory and killed by PID."""
    try:
        listing = subprocess.run(["ps", "-axo", "pid=,args="], stdout=subprocess.PIPE, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return
    for line in listing.splitlines():
        pid, _, args = line.strip().partition(" ")
        if pid.isdigit() and int(pid) != os.getpid() and profile in args:
            try:
                os.kill(int(pid), signal.SIGKILL)
            except OSError:
                pass
