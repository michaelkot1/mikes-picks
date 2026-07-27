"""Allow ``python -m tennis.markets`` to run the tennis markets CLI."""

from tennis.markets.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
