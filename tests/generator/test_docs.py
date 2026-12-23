"""Documentation build and check: detection classes (a) to (h), vault page, page structure."""

from __future__ import annotations

import copy
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Dict, List

from ai_rules_generator.catalog import Catalog, load_catalog
from ai_rules_generator.configio import parse_config_text
from ai_rules_generator.docs import (
    GENERATED_DIR,
    SCHEMA_SITE_PATH,
    build_site,
    check_site,
    entry_text,
    outbound_links,
    read_site,
    site_files,
)
from ai_rules_generator.render import render
from ai_rules_generator.resolve import resolve

ROOT = Path(__file__).resolve().parents[2]

SETTINGS = "settings/index.html"


def edit(files: Dict[str, bytes], rel: str, fn: Callable[[str], str]) -> Dict[str, bytes]:
    out = dict(files)
    before = out[rel].decode("utf-8")
    after = fn(before)
    assert after != before, "mutation changed nothing in %s" % rel
    out[rel] = after.encode("utf-8")
    return out


def section_edit(key_anchor: str, fn: Callable[[str], str]) -> Callable[[str], str]:
    pattern = re.compile(r'<section class="setting" id="%s".*?</section>' % re.escape(key_anchor), re.S)

    def apply(text: str) -> str:
        m = pattern.search(text)
        assert m, key_anchor
        return text[:m.start()] + fn(m.group(0)) + text[m.end():]

    return apply


class _Structure(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.h1 = 0
        self.lang = None
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "html":
            self.lang = dict(attrs).get("lang")
        if tag == "h1":
            self.h1 += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


class DocsTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = load_catalog(ROOT)
        cls.files = site_files(cls.catalog, ROOT)

    def problems(self, files: Dict[str, bytes], **kw) -> List[str]:
        return check_site(files, package_root=ROOT, catalog=kw.pop("catalog", self.catalog), **kw)

    def assertDetects(self, files: Dict[str, bytes], needle: str, **kw) -> None:
        found = self.problems(files, **kw)
        self.assertTrue(any(needle in p for p in found), "no problem mentions %r in:\n%s" % (needle, "\n".join(found)))

class _Prose(HTMLParser):
    """Words and ``<pre>`` blocks inside ``<main>``."""

    def __init__(self) -> None:
        super().__init__()
        self.words = 0
        self.pres: List[str] = []
        self._main = False
        self._pre = 0

    def handle_starttag(self, tag, attrs):
        if tag == "main":
            self._main = True
        if tag == "pre":
            self._pre += 1
            self.pres.append("")

    def handle_endtag(self, tag):
        if tag == "main":
            self._main = False
        if tag == "pre":
            self._pre -= 1

    def handle_data(self, data):
        if not self._main:
            return
        if self._pre:
            self.pres[-1] += data
        else:
            self.words += len(data.split())


QUICKSTART = "quickstart/index.html"
QUICKSTART_COMMANDS = [
    "curl -fsSL https://raw.githubusercontent.com/JonathanPorta/ai-rules/main/install.sh | bash",
    "make -C .ai-rules setup",
    ".ai-rules/install.sh init --yes",
    ".ai-rules/install.sh generate --check",
]
FORBIDDEN_IN_QUICKSTART = ("--set", "--config", "--no-config", "--dry-run", "setup.sh")
QUICKSTART_LINE_LIMIT = 76  # wider lines end under the Copy button at the reading width


def unwrap(block: str) -> str:
    """A command block with its backslash continuations joined."""
    return re.sub(r"\s*\\\n\s*", " ", block).strip()


class QuickstartTest(DocsTestBase):
    def prose(self, rel: str) -> _Prose:
        parser = _Prose()
        parser.feed(self.files[rel].decode("utf-8"))
        return parser

    def test_the_site_has_a_quick_start_that_every_page_links_to_in_the_nav(self) -> None:
        self.assertIn(QUICKSTART, self.files)
        for rel in (r for r in self.files if r.endswith(".html")):
            root = "../" * rel.count("/")
            self.assertIn('href="%s%s"' % (root, QUICKSTART), self.files[rel].decode("utf-8"), rel)

    def test_the_quick_start_is_second_in_the_nav(self) -> None:
        pages = json.loads((ROOT / "generator" / "templates" / "docs" / "pages.json").read_text(encoding="utf-8"))
        self.assertEqual([p["path"] for p in pages["pages"]][:2], ["index.html", QUICKSTART])

    def test_the_overview_points_to_the_quick_start_before_any_command(self) -> None:
        # Only the page body counts: the shared header navigation links to the quick start on every page.
        page = self.files["index.html"].decode("utf-8")
        body = page[page.index("<main"):page.index("</main>")]
        link = body.find('href="quickstart/index.html"')
        self.assertNotEqual(link, -1)
        self.assertLess(link, body.index("<pre"))
        self.assertLess(link, body.index("<h2"))

    def test_the_quick_start_runs_its_commands_in_order_with_no_alternatives(self) -> None:
        blocks = [unwrap(b) for b in self.prose(QUICKSTART).pres]
        self.assertEqual(blocks[:4], QUICKSTART_COMMANDS)
        add, commit = blocks[4].split("\n")
        self.assertTrue(add.startswith("git add "), blocks[4])
        self.assertEqual(commit, 'git commit -m "Add AI rules"')
        text = self.files[QUICKSTART].decode("utf-8")
        for bad in FORBIDDEN_IN_QUICKSTART:
            if bad == "setup.sh":
                self.assertNotIn("setup.sh ", text)
            else:
                self.assertNotIn(bad, text)

    def test_no_quick_start_command_line_runs_under_the_copy_button(self) -> None:
        for block in self.prose(QUICKSTART).pres:
            for line in block.splitlines():
                self.assertLessEqual(len(line), QUICKSTART_LINE_LIMIT, line)

    def test_the_quick_start_prose_stays_short(self) -> None:
        self.assertLessEqual(self.prose(QUICKSTART).words, 300)

    def test_the_quick_start_has_no_em_dash(self) -> None:
        self.assertNotIn("\u2014", self.files[QUICKSTART].decode("utf-8"))

    def test_git_add_covers_every_top_level_path_the_default_render_writes(self) -> None:
        block = next(b for b in map(unwrap, self.prose(QUICKSTART).pres) if b.startswith("git add "))
        added = block.split("\n")[0].split()[2:]
        for path in render(self.catalog, ROOT, self.catalog.default_config()):
            self.assertTrue(any(path == a or path.startswith(a + "/") for a in added), path)
        for extra in (".gitignore", "ai-rules.yaml"):
            self.assertIn(extra, added)

    def test_git_add_names_only_the_generated_part_of_a_shared_directory(self) -> None:
        # .claude/ also holds a user's local files; staging all of it would commit them.
        block = next(b for b in map(unwrap, self.prose(QUICKSTART).pres) if b.startswith("git add "))
        added = block.split("\n")[0].split()[2:]
        self.assertIn(".claude/skills", added)
        self.assertNotIn(".claude", added)

    def test_the_site_check_still_passes(self) -> None:
        self.assertEqual(self.problems(self.files), [])


class IgnoredPathTest(DocsTestBase):
    TROUBLESHOOTING = "troubleshooting/index.html"

    def section(self) -> str:
        page = self.files[self.TROUBLESHOOTING].decode("utf-8")
        start = page.index('<h3 id="ignored-path">Git ignores a generated path</h3>')
        end = page.index("<h2>Missing runtime</h2>")
        self.assertLess(start, end)
        self.assertGreater(start, page.index("<h2>Drift and unsafe overwrite</h2>"))
        return page[start:end]

    def test_troubleshooting_explains_an_ignored_generated_path(self) -> None:
        section = self.section()
        self.assertEqual(section.count("<pre "), 2)
        self.assertEqual(section.count('data-kind="shell"'), 2)
        self.assertIn("git check-ignore -v .claude/skills", section)
        code = html.unescape("".join(re.findall(r"<pre[^>]*><code>(.*?)</code></pre>", section, re.S)))
        self.assertIn("printf '\\n!/.claude/\\n/.claude/*\\n!/.claude/skills\\n' >> .gitignore\n", code)
        self.assertIn("git add .gitignore .claude/skills\n", code)
        self.assertNotIn("git add .gitignore .claude\n", code)
        for line in code.splitlines():
            self.assertLessEqual(len(line), QUICKSTART_LINE_LIMIT, line)
        self.assertIn("generate --check", section)
        self.assertNotIn("\u2014", section)

    def test_troubleshooting_says_the_generator_warns_without_changing_the_exit_code(self) -> None:
        text = html.unescape(re.sub(r"<[^>]+>", "", self.section()))
        self.assertIn("print a warning on stderr when Git ignores a path they manage", text)
        self.assertIn("never changes the exit code", text)

    def fix_line(self) -> str:
        code = html.unescape("".join(re.findall(r"<pre[^>]*><code>(.*?)</code></pre>", self.section(), re.S)))
        return next(line for line in code.splitlines() if line.startswith("printf "))

    def ignored(self, repo: Path, env: Dict[str, str], path: str) -> bool:
        result = subprocess.run(["git", "check-ignore", "-q", path], cwd=str(repo), env=env)
        self.assertIn(result.returncode, (0, 1), path)
        return result.returncode == 0

    def test_the_documented_lines_unignore_only_the_root_skills_directory(self) -> None:
        # Runs the page's own printf line in a repository whose global ignore covers .claude/
        # and whose .gitignore has no final newline.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "globalignore").write_text(".claude/\n", encoding="utf-8")
            (base / "gitconfig").write_text("[core]\n\texcludesFile = %s\n" % (base / "globalignore"),
                                            encoding="utf-8")
            env = dict(os.environ, GIT_CONFIG_GLOBAL=str(base / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
            repo = base / "repo"
            for name in (".claude/skills/example", ".claude/settings.local.json",
                         "packages/app/.claude/settings.local.json", "foo.log"):
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text("x\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=str(repo), env=env, check=True)
            (repo / ".gitignore").write_text("*.log", encoding="utf-8")
            self.assertTrue(self.ignored(repo, env, ".claude/skills/example"), "the reproduction")
            subprocess.run(["sh", "-c", self.fix_line()], cwd=str(repo), env=env, check=True)
            self.assertFalse(self.ignored(repo, env, ".claude/skills/example"))
            self.assertTrue(self.ignored(repo, env, ".claude/settings.local.json"))
            self.assertTrue(self.ignored(repo, env, "packages/app/.claude/settings.local.json"))
            self.assertTrue(self.ignored(repo, env, "foo.log"), "the previous last rule still applies")

    def test_the_quick_start_links_to_the_ignored_path_section(self) -> None:
        text = self.files[QUICKSTART].decode("utf-8")
        self.assertIn('href="../troubleshooting/index.html#ignored-path"', text)
        parser = _Prose()
        parser.feed(text)
        self.assertLessEqual(parser.words, 300)

    def test_the_site_check_accepts_the_new_link_and_anchor(self) -> None:
        self.assertEqual(self.problems(self.files), [])


class BuildTest(DocsTestBase):
    def test_make_docs_equivalent_writes_the_whole_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            written = build_site(self.catalog, ROOT, Path(tmp) / "_site")
            self.assertEqual(written, sorted(self.files))
            on_disk = read_site(Path(tmp) / "_site")
            self.assertEqual(sorted(on_disk), sorted(self.files))
            self.assertEqual(on_disk[SCHEMA_SITE_PATH], (ROOT / "schemas" / "ai-rules.v1.schema.json").read_bytes())
            self.assertEqual(self.problems(on_disk), [])
        self.assertIn(".nojekyll", self.files)

    def test_pages_are_well_formed_without_javascript(self) -> None:
        pages = [rel for rel in self.files if rel.endswith(".html")]
        self.assertEqual(len(pages), 8)
        for rel in pages:
            parser = _Structure()
            parser.feed(self.files[rel].decode("utf-8"))
            self.assertEqual(parser.h1, 1, rel)
            self.assertEqual(parser.lang, "en", rel)
            self.assertTrue(parser.title.strip(), rel)

    def test_vault_page_shows_the_renderer_output(self) -> None:
        text = (ROOT / "examples" / "generator" / "vault" / "ai-rules.yaml").read_text(encoding="utf-8")
        obj = parse_config_text(text, "yaml", "ai-rules.yaml")
        config = resolve(self.catalog, file_config=obj, file_label="ai-rules.yaml", cli_sets=None).config
        fm = render(self.catalog, ROOT, config)
        page = self.files["vault/index.html"].decode("utf-8")
        for rel in ("routes/shared-local-edit-only.md", "routes/remote-github-pull-request.md", "AGENTS.md"):
            path = GENERATED_DIR + rel
            m = re.search(r'<pre [^>]*data-file="%s"[^>]*><code>(.*?)</code></pre>' % re.escape(path), page, re.S)
            self.assertIsNotNone(m, path)
            self.assertEqual(html.unescape(m.group(1)), entry_text(fm[path]), path)

    def test_settings_json_is_machine_readable_and_ordered(self) -> None:
        data = json.loads(self.files["data/settings.json"].decode("utf-8"))
        keys = [r["key"] for r in data["settings"]]
        self.assertEqual(keys, ["$schema"] + self.catalog.config_keys())
        record = {r["key"]: r for r in data["settings"]}["workflows.shared-local"]
        self.assertEqual(record["before_after"]["added"], [GENERATED_DIR + "routes/shared-local-edit-only.md"])
        self.assertEqual(record["default"], "standard")

    def test_before_after_uses_the_real_renderer(self) -> None:
        data = json.loads(self.files["data/settings.json"].decode("utf-8"))
        rec = {r["key"]: r for r in data["settings"]}
        self.assertIn(".cursor/rules/ai-rules.mdc", rec["platforms"]["before_after"]["added"])
        self.assertTrue(rec["domains.design"]["before_after"]["removed"])
        self.assertIsNone(rec["version"]["before_after"])
        self.assertEqual(rec["agents.implementer-cloud"]["default_rule"],
                         "On when platforms contains copilot, otherwise off. With the defaults: true.")


class DetectionTest(DocsTestBase):
    """Each detection class from AC8 fails when the site is damaged in that way."""

    def test_clean_site_passes(self) -> None:
        self.assertEqual(self.problems(self.files), [])

    # (a) missing and stale entries
    def test_a_missing_section_and_record(self) -> None:
        files = edit(self.files, SETTINGS, lambda t: re.sub(
            r'<section class="setting" id="skills".*?</section>', "", t, flags=re.S))
        self.assertDetects(files, "missing settings section for skills")

        def drop(text: str) -> str:
            data = json.loads(text)
            data["settings"] = [r for r in data["settings"] if r["key"] != "skills"]
            return json.dumps(data)
        files = edit(self.files, "data/settings.json", drop)
        self.assertDetects(files, "missing data/settings.json record for skills")

    def test_a_section_for_a_removed_key_is_stale(self) -> None:
        files = edit(self.files, SETTINGS, lambda t: t.replace('data-setting="skills"', 'data-setting="gone.key"', 1))
        self.assertDetects(files, "gone.key does not match any catalog key")

    # (b) required parts
    def test_b_missing_required_part(self) -> None:
        for part in ("effect", "default", "applicability", "values", "cli", "key"):
            files = edit(self.files, SETTINGS, section_edit("skills", lambda s, p=part: re.sub(
                r'(<dd data-part="%s">).*?(</dd>)' % p, r"\1\2", s, count=1, flags=re.S)
))
            self.assertDetects(files, "settings section for skills is missing its %s" % part)

    def test_b_synthetic_catalog_with_a_setting_that_lacks_effect_text(self) -> None:
        raw = copy.deepcopy(self.catalog.raw)
        extra = copy.deepcopy(next(s for s in raw["settings"] if s["key"] == "skills"))
        extra.update({"key": "extras.example", "effect": {}, "example": "extras:\n  example: false",
                      "cli": "--set extras.example=false", "help": "A synthetic setting."})
        raw["settings"].append(extra)
        raw["config_order"] = list(raw["config_order"]) + ["extras"]
        synthetic = Catalog.from_dict(raw)
        files = site_files(synthetic, ROOT)
        found = check_site(files, package_root=ROOT, catalog=synthetic, run_commands=False)
        self.assertTrue(any("extras.example is missing its effect" in p for p in found), found)
        # The shipped catalog still passes, and the check against it flags the unknown section as stale.
        self.assertDetects(files, "extras.example does not match any catalog key", run_commands=False,
                           catalog=self.catalog)

    # (c) examples parse and validate
    def test_c_example_that_violates_the_schema(self) -> None:
        files = edit(self.files, SETTINGS, section_edit("workflows-shared-local", lambda s: s.replace(
            "shared-local: edit-only", "shared-local: edit_only", 1)))
        self.assertDetects(files, "fails the schema")

    def test_c_duplicate_key_in_an_example(self) -> None:
        files = edit(self.files, SETTINGS, section_edit("skills", lambda s: s.replace(
            "skills: false", "skills: false\nskills: true", 1)))
        self.assertDetects(files, "does not parse")

    # (d) parity
    def test_d_yaml_and_cli_disagree(self) -> None:
        files = edit(self.files, SETTINGS, section_edit("skills", lambda s: s.replace(
            "skills: false", "skills: true", 1)))
        self.assertDetects(files, "resolve to different configs")

    def test_d_vault_json_disagrees_with_yaml(self) -> None:
        files = edit(self.files, "vault/index.html", lambda t: t.replace('&quot;design&quot;: false', '&quot;design&quot;: true'))
        self.assertDetects(files, "resolve to different configs")

    # (e) commands
    def test_e_documented_exit_code_is_wrong(self) -> None:
        files = edit(self.files, "troubleshooting/index.html", lambda t: t.replace(
            'data-exit="2"', 'data-exit="0"', 1))
        self.assertDetects(files, "exited 2, documented 0")

    def test_e_documented_output_is_stale(self) -> None:
        files = edit(self.files, "troubleshooting/index.html", lambda t: t.replace(
            "did you mean edit-only?", "did you mean something else?", 1))
        self.assertDetects(files, "documented output is stale")

    def test_e_command_that_cannot_run(self) -> None:
        files = edit(self.files, SETTINGS, section_edit("skills", lambda s: s.replace(
            "--set skills=false", "--set skills=maybe")))
        self.assertDetects(files, "does not resolve")

    # (f) links
    def test_f_broken_relative_link(self) -> None:
        files = edit(self.files, "index.html", lambda t: t.replace("</main>", '<a href="nope/index.html">x</a></main>'))
        self.assertDetects(files, "does not resolve to a file in the site")

    def test_f_missing_anchor(self) -> None:
        files = edit(self.files, "index.html", lambda t: t.replace(
            "</main>", '<a href="settings/index.html#no-such-setting">x</a></main>'))
        self.assertDetects(files, "points to a missing anchor")

    def test_f_leading_slash_link(self) -> None:
        files = edit(self.files, "index.html", lambda t: t.replace(
            "</main>", '<a href="/ai-rules/settings/index.html">x</a></main>'))
        self.assertDetects(files, "starts with '/'")

    def test_f_absolute_link_to_the_pages_host_and_directory_links(self) -> None:
        files = edit(self.files, "index.html", lambda t: t.replace(
            "</main>", '<a href="https://jonathanporta.github.io/ai-rules/settings/index.html">x</a></main>'))
        self.assertDetects(files, "absolute link to this site")
        files = edit(self.files, "index.html", lambda t: t.replace("</main>", '<a href="settings/">x</a></main>'))
        self.assertDetects(files, "ends with '/'")

    def test_f_link_that_escapes_the_project_subpath(self) -> None:
        files = edit(self.files, "index.html", lambda t: t.replace("</main>", '<a href="../../x.html">x</a></main>'))
        self.assertDetects(files, "leaves the site")

    # (g) schema
    def test_g_schema_copy_differs(self) -> None:
        files = dict(self.files)
        files[SCHEMA_SITE_PATH] = files[SCHEMA_SITE_PATH] + b" "
        self.assertDetects(files, "differs from the committed")

    # (h) external resources
    def test_h_external_script_style_and_image(self) -> None:
        for snippet in ('<script src="https://cdn.example.com/x.js"></script>',
                        '<link rel="stylesheet" href="https://fonts.example.com/f.css">',
                        '<img src="http://example.com/i.png" alt="">'):
            files = edit(self.files, "index.html", lambda t, s=snippet: t.replace("</main>", s + "</main>"))
            self.assertDetects(files, "loads an external resource")
        files = edit(self.files, "assets/site.css", lambda t: t + '\n@import url("https://x.example/a.css");\n')
        self.assertDetects(files, "references an external resource")

    def test_outbound_links_are_listed_not_flagged(self) -> None:
        links = outbound_links(self.files)
        self.assertTrue(links)
        self.assertTrue(all("github.com" in link for link in links), links)

    # page structure
    def test_page_structure_is_enforced(self) -> None:
        files = edit(self.files, "index.html", lambda t: t.replace("</main>", "<h1>second</h1></main>"))
        self.assertDetects(files, "expected exactly one <h1>")
        files = edit(self.files, "index.html", lambda t: t.replace('<html lang="en">', "<html>"))
        self.assertDetects(files, "no lang attribute")


class CopyButtonFallbackTest(unittest.TestCase):
    """Structural check of the shipped file, read as text; ``CopyButtonBrowserTest`` runs the behaviour.

    A rejected ``navigator.clipboard.writeText()`` must take the same select-and-``execCommand`` path as a browser
    without the Clipboard API, and the failure message must not be a timed label.
    """

    def setUp(self) -> None:
        self.js = (ROOT / "generator" / "templates" / "docs" / "search.js").read_text(encoding="utf-8")

    def test_a_rejected_clipboard_write_runs_the_selection_fallback(self) -> None:
        fallback = re.search(r"var (copyBySelection) = function \(\) \{(.*?)\n        \};", self.js, re.S)
        self.assertIsNotNone(fallback, "the selection fallback is not a single named local function")
        name, body = fallback.group(1), fallback.group(2)
        self.assertIn("selectContents()", body)
        self.assertIn('execCommand("copy")', body)
        self.assertEqual(self.js.count('execCommand("copy")'), 1, "the copy fallback must exist exactly once")
        write = re.search(r"pending\.then\((.*?)\);", self.js, re.S)
        self.assertIsNotNone(write)
        self.assertEqual(write.group(1).replace(" ", ""), "succeed,%s" % name, "rejection must run the fallback")
        self.assertEqual(self.js.count("%s()" % name), 2, "called for a throw/rejection and for a missing Clipboard API")

    def test_the_failure_message_is_not_keyboard_only_or_timed(self) -> None:
        self.assertNotIn("Ctrl", self.js)
        self.assertEqual(self.js.count("setTimeout"), 1, "only the Copied label may be timed")
        self.assertIn('setAttribute("role", "status")', self.js)
        self.assertTrue(self.js.isascii())


def _scenarios() -> List[Dict]:
    base = [
        {"name": "api-ok", "clip": "ok", "exec": "false"},
        {"name": "no-api-exec-ok", "clip": "none", "exec": "true"},
        {"name": "rejected-exec-ok", "clip": "reject", "exec": "true"},
        {"name": "no-api-exec-false", "clip": "none", "exec": "false", "wait": 2600},
        {"name": "rejected-exec-throws", "clip": "reject", "exec": "throw", "wait": 2600},
        {"name": "retry", "clip": "none", "exec": "false", "wait": 2600, "retry": True},
    ]
    return [dict(sc, width=w) for w in (375, 1280) for sc in base]


class CopyButtonBrowserTest(unittest.TestCase):
    """Runs the built quick start page's Copy button in headless Chrome or Chromium, one launch for all scenarios.

    What is real: the built page, its ``search.js`` and ``site.css``, DOM selection and layout. What is emulated: the
    Clipboard API (``navigator.clipboard``) and ``document.execCommand`` are stubbed per scenario; the viewport is an
    ``<iframe>`` of 375 px or 1280 px in a headless desktop browser. No real device, touch input, user-agent
    emulation or permission prompt is involved. Set ``AI_RULES_TEST_BROWSER`` to choose the binary. Without a
    browser the tests skip locally and fail when ``CI`` is set.
    """

    results: Dict[str, Dict] = {}
    example = ""
    selected = ""  # Chrome drops a trailing newline when it stringifies a selection

    @classmethod
    def setUpClass(cls) -> None:
        from tests.generator import browser_support as bs

        browser = bs.find_browser()
        if not browser:
            if os.environ.get("CI"):
                raise AssertionError("no Chrome or Chromium found and CI is set; set %s" % bs.BROWSER_ENV)
            raise unittest.SkipTest("no Chrome or Chromium found; set %s to run the browser tests" % bs.BROWSER_ENV)
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp) / "site"
            build_site(load_catalog(ROOT), ROOT, site)
            page = (site / QUICKSTART).read_text(encoding="utf-8")
            first = re.search(r"<pre[^>]*data-copy[^>]*>(.*?)</pre>", page, re.S)
            cls.example = html.unescape(re.sub(r"<[^>]+>", "", first.group(1)))
            cls.selected = cls.example.rstrip("\n")
            cls.results = bs.run_scenarios(browser, site, QUICKSTART, _scenarios(), Path(tmp))

    def each(self):
        for sc in _scenarios():
            name = "%s-%d" % (sc["name"], sc["width"])
            self.assertIn(name, self.results)
            yield name, self.results[name]

    def test_the_driver_saw_the_built_example(self) -> None:
        for name, r in self.each():
            self.assertTrue(r["hasButton"] and r["hasNote"], name)
            self.assertEqual(r["first"]["preText"], self.example, name)
            self.assertEqual(r["first"]["overflow"]["width"], int(name.rsplit("-", 1)[1]), "%s: viewport width" % name)

    def test_the_clipboard_api_success_path(self) -> None:
        for name, r in self.each():
            if not name.startswith("api-ok"):
                continue
            self.assertEqual(r["first"]["written"], self.example, name)
            self.assertEqual(r["first"]["label"], "Copied", name)
            self.assertEqual(r["first"]["note"], "", name)

    def test_a_missing_or_rejected_clipboard_api_copies_the_selected_example(self) -> None:
        for name, r in self.each():
            if not name.startswith(("no-api-exec-ok", "rejected-exec-ok")):
                continue
            self.assertEqual(r["first"]["execSel"], self.selected, name)
            self.assertEqual(r["first"]["label"], "Copied", name)
            self.assertEqual(r["first"]["note"], "", name)

    def test_when_copying_fails_the_example_stays_selected_with_a_lasting_message(self) -> None:
        failing = ("no-api-exec-false", "rejected-exec-throws", "retry")
        seen = 0
        for name, r in self.each():
            if not name.startswith(failing):
                continue
            seen += 1
            self.assertEqual(r["noteRole"], "status", name)
            self.assertTrue(r["noteInWrap"] and not r["noteInPre"], name)
            self.assertEqual(r["beforeText"], "", name)
            for when in ("first", "later"):
                snap = r[when]
                self.assertTrue(snap["note"].strip(), "%s %s: no message" % (name, when))
                self.assertNotIn("Ctrl", snap["note"], name)
                self.assertNotIn("Copied", snap["note"] + snap["label"], name)
                self.assertNotEqual(snap["label"], snap["note"], name)
                self.assertEqual(snap["label"], "Copy", name)
                self.assertEqual(snap["aria"], r["first"]["aria"], name)
                self.assertEqual(snap["selection"], self.selected, "%s %s: selection lost" % (name, when))
        self.assertEqual(seen, 6)

    def test_the_status_region_is_rendered_while_empty_and_is_one_node_throughout(self) -> None:
        # An empty live region hidden with ``display: none`` leaves the accessibility tree, so its first message can
        # go unannounced. Headless Chrome shows only that the node is connected, displayed and visible; no screen
        # reader is involved.
        checked = 0
        for name, r in self.each():
            states = [("before the click", r["regionBefore"])]
            states += [(when, r[when]["region"]) for when in ("first", "later", "retried") if when in r]
            for when, region in states:
                where = "%s %s" % (name, when)
                self.assertNotEqual(region["display"], "none", where)
                self.assertEqual(region["visibility"], "visible", where)
                self.assertIsNone(region["hiddenBy"], where)
                self.assertTrue(region["connected"], where)
                self.assertGreaterEqual(region["rects"], 1, "%s: the status region has no box" % where)
                self.assertEqual(region["count"], 1, where)
                self.assertTrue(region["same"], "%s: the status node was replaced" % where)
                checked += 1
            self.assertEqual(r["beforeText"], "", name)
            if name.startswith("retry"):
                self.assertEqual(r["retried"]["note"], "", name)
        self.assertEqual(checked, 12 * 3 + 2)

    def test_a_retry_that_succeeds_clears_the_failure_message(self) -> None:
        for name, r in self.each():
            if name.startswith("retry"):
                self.assertEqual(r["retried"]["label"], "Copied", name)
                self.assertEqual(r["retried"]["note"], "", name)

    def test_no_horizontal_overflow_after_the_click(self) -> None:
        for name, r in self.each():
            for when in ("first", "later", "retried"):
                if when in r:
                    o = r[when]["overflow"]
                    self.assertFalse(o["doc"], "%s %s: document scrolls sideways at %s px" % (name, when, o["width"]))
                    self.assertEqual(o["elements"], [], "%s %s" % (name, when))


class LiveCopyTest(unittest.TestCase):
    """A real package copy whose catalog gained a setting without effect text fails `docs --check`."""

    def test_check_against_a_modified_package_copy(self) -> None:
        import io
        import os
        from contextlib import redirect_stderr, redirect_stdout

        from ai_rules_generator import dev
        from tests.generator.render_support import copy_package

        with tempfile.TemporaryDirectory() as tmp:
            pkg = copy_package(Path(tmp) / "pkg")
            for extra in ("schemas", "examples"):
                shutil.copytree(str(ROOT / extra), str(pkg / extra), ignore=shutil.ignore_patterns("__pycache__"))
            path = pkg / "generator" / "catalog.json"
            raw = json.loads(path.read_text(encoding="utf-8"))
            extra = copy.deepcopy(next(s for s in raw["settings"] if s["key"] == "skills"))
            extra.update({"key": "extras.example", "effect": {}, "example": "extras:\n  example: false",
                          "cli": "--set extras.example=false"})
            raw["settings"].append(extra)
            raw["config_order"] = list(raw["config_order"]) + ["extras"]
            path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
            old = os.environ.get("AI_RULES_PACKAGE_ROOT")
            os.environ["AI_RULES_PACKAGE_ROOT"] = str(pkg)
            out, err = io.StringIO(), io.StringIO()
            try:
                with redirect_stdout(out), redirect_stderr(err):
                    code = dev.main(["docs", "--check"])
            finally:
                if old is None:
                    del os.environ["AI_RULES_PACKAGE_ROOT"]
                else:
                    os.environ["AI_RULES_PACKAGE_ROOT"] = old
        self.assertEqual(code, 1)
        self.assertIn("extras.example", err.getvalue())


if __name__ == "__main__":
    unittest.main()
