"""Allow ``python -m ingestion`` to invoke the backfill CLI."""

from ingestion.cli import main

raise SystemExit(main())
