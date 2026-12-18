"""Production entry point: ``python -I generator/launch.py <init|generate> [options]``.

``generator/run.sh`` runs this file with the interpreter's isolated mode, so
the consumer directory (the current directory), ``PYTHONPATH``,
``PYTHONSTARTUP``, ``PYTHONHOME`` and the user site never shadow the standard
library or the generator package. The package directory is inserted here, after
the standard library and the environment's site-packages, so it never
outranks them either.
"""

import os
import sys

sys.dont_write_bytecode = True  # -I ignores PYTHONDONTWRITEBYTECODE.
sys.path.append(os.path.dirname(os.path.realpath(__file__)))

from ai_rules_generator.cli import main  # noqa: E402

sys.exit(main())
