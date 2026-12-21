"""Generator tests.

Every test runs with the developer's Git configuration neutralised: a global ignore file (for example one
covering ``.claude/``) would otherwise make the generator print its ignored-path warning inside the
throwaway repositories the tests create. Tests that need a specific Git configuration set their own.
"""

import atexit
import os
import shutil
import tempfile

_ISOLATED_XDG = tempfile.mkdtemp(prefix="ai-rules-test-xdg-")
atexit.register(shutil.rmtree, _ISOLATED_XDG, True)
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
os.environ["XDG_CONFIG_HOME"] = _ISOLATED_XDG
