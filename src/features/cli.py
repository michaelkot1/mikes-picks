"""Materialize versioned pre-game features and ratings from Supabase matches."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone

from features.builder import FeatureConfig, build_features
from features.ratings import EloConfig, build_rating_states
from features.repository import FeatureRepository
from settings import load_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m features")
    parser.add_argument(
        "command",
        choices=("build",),
        help="Build all feature and rating rows from stored matches",
    )
    parser.add_argument("--feature-version", default="pregame-v1")
    parser.add_argument("--rating-version", default="elo-state-v1")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command != "build":
        return 2
    try:
        from supabase import create_client

        settings = load_settings()
        client = create_client(
            settings.supabase_url,
            settings.supabase_secret_key.get_secret_value(),
        )
        repository = FeatureRepository(client)
        matches = repository.load_matches()
        generated_at = datetime.now(timezone.utc)
        features = build_features(
            matches,
            config=FeatureConfig(version=args.feature_version),
            generated_at=generated_at,
        )
        ratings = build_rating_states(
            matches,
            config=EloConfig(model_version=args.rating_version),
        )
        summary = {
            "features_upserted": repository.upsert_features(
                features, matches=matches
            ),
            "ratings_upserted": repository.upsert_rating_states(ratings),
            "feature_set_version": args.feature_version,
            "rating_model_version": args.rating_version,
        }
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"Feature build failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print(json.dumps(summary, sort_keys=True))
    return 0
