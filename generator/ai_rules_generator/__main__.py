"""``python -m ai_rules_generator <init|generate> [options]``."""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
