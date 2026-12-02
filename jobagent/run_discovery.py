"""Kept for compatibility: same as `python -m jobagent discovery`."""
import sys

from .__main__ import main

if __name__ == "__main__":
    sys.exit(main(["jobagent", "discovery"]))
