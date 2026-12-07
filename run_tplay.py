"""Entry point used to build the packaged app (see .github/workflows/build.yml)."""

import sys

from tplay.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
