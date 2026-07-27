"""Materialize versioned pre-match tennis features and career Elo from Supabase."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone

from settings import load_settings
from tennis.features.builder import FeatureConfig, build_features
from tennis.features.ratings import (
    CAREER_MODEL_VERSION,
    SURFACE_MODEL_VERSION,
    WELO_MODEL_VERSION,
    EloConfig,
    build_rating_states,
)
from tennis.features.repository import TennisFeatureRepository
from tennis.features.validation import validate_feature_rows


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m tennis.features")
    parser.add_argument(
        "command",
        choices=("build",),
        help="Build all feature and rating rows from stored tennis matches",
    )
    parser.add_argument("--feature-version", default="tennis-prematch-v1")
    parser.add_argument("--rating-version", default="tennis-elo-career-v1")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Compute and validate rows without upserting to Supabase",
    )
    return parser


def _elo_config_for_version(version: str) -> EloConfig:
    if version == SURFACE_MODEL_VERSION:
        return EloConfig.surface()
    if version == WELO_MODEL_VERSION:
        return EloConfig.welo()
    if version == CAREER_MODEL_VERSION:
        return EloConfig.career()
    # Unknown label: career mechanics with the requested version string.
    return EloConfig(model_version=version)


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
        repository = TennisFeatureRepository(client)
        matches = repository.load_matches()
        rankings = repository.load_rankings()
        generated_at = datetime.now(timezone.utc)
        features = build_features(
            matches,
            rankings,
            config=FeatureConfig(version=args.feature_version),
            generated_at=generated_at,
        )
        ratings = build_rating_states(
            matches,
            config=_elo_config_for_version(args.rating_version),
        )
        validate_feature_rows(features, matches)
        if args.dry_run:
            summary = {
                "dry_run": True,
                "features_built": len(features),
                "ratings_built": len(ratings),
                "feature_set_version": args.feature_version,
                "rating_model_version": args.rating_version,
            }
        else:
            summary = {
                "dry_run": False,
                "features_upserted": repository.upsert_features(
                    features, matches=matches
                ),
                "ratings_upserted": repository.upsert_rating_states(ratings),
                "feature_set_version": args.feature_version,
                "rating_model_version": args.rating_version,
            }
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(
            f"Tennis feature build failed ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(summary, sort_keys=True))
    return 0
