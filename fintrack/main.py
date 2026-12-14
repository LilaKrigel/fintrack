"""Entry point for the FinTrack Local desktop application.

Unlocks the database, then opens the main window. Both of those arrive with
work packages S42 and S41 respectively; until then this reports what is built.
"""

from __future__ import annotations

import sys

from fintrack import __version__


def main() -> int:
    """Start the application. Returns the process exit code."""
    print(f"FinTrack Local {__version__}")
    print("The window is not built yet - see docs/BUILD_PLAN.md (S41, S42).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
