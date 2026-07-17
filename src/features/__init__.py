"""Leakage-safe, versioned pre-game feature and rating builders."""

from features.builder import FeatureConfig, FeatureRow, MatchRecord, build_features
from features.ratings import EloConfig, RatingState, build_rating_states
from features.validation import FeatureLeakageError, validate_feature_rows

__all__ = [
    "EloConfig",
    "FeatureConfig",
    "FeatureLeakageError",
    "FeatureRow",
    "MatchRecord",
    "RatingState",
    "build_features",
    "build_rating_states",
    "validate_feature_rows",
]
"""Leakage-safe pre-game feature builds."""
