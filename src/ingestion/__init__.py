"""Soccer history ingestion: fetch → normalize → upsert into Supabase."""

from ingestion.models import IngestSummary, NormalizedMatch, NormalizedTeam
from ingestion.pipeline import DEFAULT_BACKFILL_SEASONS, parse_season_spec, run_ingest

__all__ = [
    "DEFAULT_BACKFILL_SEASONS",
    "IngestSummary",
    "NormalizedMatch",
    "NormalizedTeam",
    "parse_season_spec",
    "run_ingest",
]
