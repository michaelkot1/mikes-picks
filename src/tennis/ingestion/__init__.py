"""LiveTennisAPI → Supabase ingestion (provider-abstracted; Matchstat fallback later)."""

from tennis.ingestion.pipeline import run_backfill_from_settings, run_ingest

__all__ = ["run_backfill_from_settings", "run_ingest"]
