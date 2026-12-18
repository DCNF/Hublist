#!/usr/bin/env python3
"""Entry point kept for compatibility: ``python3 hublist.py [options]``.

The implementation lives in the ``hublist`` package (see ``hublist/cli.py``).
"""

from hublist.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
