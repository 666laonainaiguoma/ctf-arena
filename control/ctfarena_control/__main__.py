"""Allow ``python -m control.ctfarena_control`` from the ctf-arena directory."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())

