"""T9-3 model registry tests."""

from __future__ import annotations

import pytest

from tennis.features.builder import TennisMatchRecord
from tennis.models.registry import (
    UnknownModelVersionError,
    create_model,
    default_model_version,
    fit_registered_model,
    is_registered,
    list_model_versions,
    needs_rankings,
)
from datetime import datetime, timezone


def test_registry_lists_at_least_two_versions() -> None:
    versions = list_model_versions()
    assert len(versions) >= 2
    assert "tennis-elo-career-v1" in versions
    assert "tennis-constant-v1" in versions


def test_default_is_career_elo() -> None:
    assert default_model_version() == "tennis-elo-career-v1"
    assert is_registered(default_model_version())


def test_unknown_version_fails_clearly() -> None:
    with pytest.raises(UnknownModelVersionError, match="unknown model_version"):
        create_model("tennis-not-a-real-model")


def test_create_and_fit_constant() -> None:
    model = fit_registered_model("tennis-constant-v1", train=[])
    assert model.model_version == "tennis-constant-v1"
    match = TennisMatchRecord(
        id="m1",
        season=2026,
        scheduled_start_at=datetime(2026, 7, 19, 18, 0, tzinfo=timezone.utc),
        player_a_id="a",
        player_b_id="b",
        status="scheduled",
    )
    assert model.predict_proba(match) == pytest.approx(0.5)


def test_rank_and_logistic_need_rankings() -> None:
    assert needs_rankings("tennis-rank-baseline-v1")
    assert needs_rankings("tennis-logistic-v1")
    assert not needs_rankings("tennis-elo-career-v1")
