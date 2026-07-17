from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from features.builder import MatchRecord
from models.naive import MarketImpliedModel, NaiveFrequencyModel

UTC = timezone.utc


def match(index: int, score: tuple[int, int] | None) -> MatchRecord:
    return MatchRecord(
        id=f"m{index}",
        season=2025,
        kickoff_at=datetime(2025, 3, 1, 20, tzinfo=UTC) + timedelta(days=index),
        home_team_id="A",
        away_team_id="B",
        status="FT" if score else "NS",
        home_score=score[0] if score else None,
        away_score=score[1] if score else None,
    )


def test_frequencies_come_from_train_fold_with_laplace_smoothing() -> None:
    # 3 home wins, 1 draw, 0 away wins; alpha=1 -> (4/7, 2/7, 1/7).
    train = [
        match(0, (1, 0)),
        match(1, (2, 1)),
        match(2, (3, 0)),
        match(3, (1, 1)),
    ]
    model = NaiveFrequencyModel()

    model.fit(train)
    probs = model.predict_1x2(match(10, None))

    assert probs == pytest.approx((4 / 7, 2 / 7, 1 / 7))
    assert sum(probs) == pytest.approx(1.0)


def test_unfinished_train_matches_are_ignored() -> None:
    model = NaiveFrequencyModel()

    model.fit([match(0, (1, 0)), match(1, None)])

    assert model.predict_1x2(match(9, None)) == pytest.approx(
        (2 / 4, 1 / 4, 1 / 4)
    )


def test_every_outcome_keeps_positive_probability_on_empty_train() -> None:
    model = NaiveFrequencyModel()

    model.fit([])

    assert model.predict_1x2(match(9, None)) == pytest.approx((1 / 3, 1 / 3, 1 / 3))


def test_predict_before_fit_is_an_error() -> None:
    with pytest.raises(RuntimeError, match="fit"):
        NaiveFrequencyModel().predict_1x2(match(0, None))


def test_market_implied_baseline_skips_without_quote_map() -> None:
    model = MarketImpliedModel()

    model.fit([match(0, (1, 0))])

    assert model.predict_1x2(match(1, None)) is None
    assert "fee-adjusted" in MarketImpliedModel.skip_reason


def test_market_implied_baseline_returns_mapped_vector() -> None:
    model = MarketImpliedModel({"m1": (0.5, 0.3, 0.2)})
    model.fit([])
    assert model.predict_1x2(match(1, None)) == pytest.approx((0.5, 0.3, 0.2))
