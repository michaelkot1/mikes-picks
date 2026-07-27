"""Allow ``python -m tennis.ingestion`` to run the tennis ingestion CLI."""

from tennis.ingestion.cli import main

raise SystemExit(main())
