"""Allow running as `python3 -m dstctl`."""

import sys

from .main import main

if __name__ == "__main__":
    sys.exit(main())
