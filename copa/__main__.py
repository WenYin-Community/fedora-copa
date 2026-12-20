"""Allow running via python -m copa"""

import sys

from copa.cli import main

if __name__ == "__main__":
    sys.exit(main())
