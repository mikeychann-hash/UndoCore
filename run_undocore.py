"""Entry point for a source checkout without installation."""
import sys

if sys.version_info < (3, 10):
    sys.exit("UndoCore requires Python 3.10 or newer.")

from undocore.__main__ import entry

raise SystemExit(entry())
