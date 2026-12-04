"""The server's entry: one setup, check or removal, then one JSON answer."""

import sys

from _setup import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
