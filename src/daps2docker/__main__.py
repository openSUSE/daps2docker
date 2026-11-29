"""Executable module entry point for python -m daps2docker."""

import sys

from daps2docker.cli import main

if __name__ == "__main__":
    sys.exit(main())
