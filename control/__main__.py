"""Allow ``python -m control`` from the ctf-arena directory."""

from .ctfarena_control.cli import main

if __name__ == "__main__":
    raise SystemExit(main())

