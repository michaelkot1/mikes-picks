"""Model registry keyed by ``model_version`` for board / display (T9-3).

Resolves in-repo ``BinaryMatchModel`` implementations. Board and Streamlit
display call ``create_model`` / ``fit_registered_model`` instead of hardcoding
``CareerEloModel``. Default remains ``tennis-elo-career-v1``.
"""

from __future__ import annotations

from typing import Callable, Mapping, Sequence

from tennis.features.builder import RankingRecord, TennisMatchRecord
from tennis.models.base import BinaryMatchModel
from tennis.models.constant import ConstantProbabilityModel
from tennis.models.elo import CareerEloModel, SurfaceEloModel, WEloModel
from tennis.models.logistic import LogisticFeatureModel
from tennis.models.market import MarketImpliedModel
from tennis.models.rank import RankBaselineModel

# Keep in sync with tennis.signals.predict.DEFAULT_PAPER_MODEL_VERSION
# (avoid importing signals here — circular with models ↔ backtest ↔ signals).
_DEFAULT_MODEL_VERSION = "tennis-elo-career-v1"

ModelFactory = Callable[..., BinaryMatchModel]

# Versions that need ranking rows at construction time.
_RANKING_DEPENDENT = frozenset(
    {
        "tennis-rank-baseline-v1",
        "tennis-logistic-v1",
    }
)

# Market-implied needs a match_id → p_a map (may be empty → all skips).
_MARKET_DEPENDENT = frozenset({"tennis-market-implied-v1"})


class UnknownModelVersionError(KeyError):
    """Raised when ``model_version`` is not registered."""


def list_model_versions() -> list[str]:
    """Stable, sorted list of registered ``model_version`` strings."""
    return sorted(_FACTORIES)


def is_registered(model_version: str) -> bool:
    return model_version in _FACTORIES


def create_model(
    model_version: str,
    *,
    rankings: Sequence[RankingRecord] | None = None,
    implied_by_match: Mapping[str, float] | None = None,
) -> BinaryMatchModel:
    """Instantiate a registered model (unfitted).

    Raises ``UnknownModelVersionError`` for unknown versions.
    """
    factory = _FACTORIES.get(model_version)
    if factory is None:
        known = ", ".join(list_model_versions())
        raise UnknownModelVersionError(
            f"unknown model_version {model_version!r}; known: {known}"
        )
    kwargs: dict = {}
    if model_version in _RANKING_DEPENDENT:
        kwargs["rankings"] = list(rankings or ())
    if model_version in _MARKET_DEPENDENT:
        kwargs["implied_by_match"] = dict(implied_by_match or {})
    model = factory(**kwargs)
    if model.model_version != model_version:
        raise RuntimeError(
            f"factory for {model_version!r} produced "
            f"model_version={model.model_version!r}"
        )
    return model


def fit_registered_model(
    model_version: str,
    train: Sequence[TennisMatchRecord],
    *,
    rankings: Sequence[RankingRecord] | None = None,
    implied_by_match: Mapping[str, float] | None = None,
) -> BinaryMatchModel:
    """Create + fit a registered model on ``train`` (typically finished matches)."""
    model = create_model(
        model_version,
        rankings=rankings,
        implied_by_match=implied_by_match,
    )
    model.fit(train)
    return model


def needs_rankings(model_version: str) -> bool:
    return model_version in _RANKING_DEPENDENT


def needs_market_implied(model_version: str) -> bool:
    return model_version in _MARKET_DEPENDENT


def default_model_version() -> str:
    return _DEFAULT_MODEL_VERSION


def _career(**_kwargs: object) -> BinaryMatchModel:
    return CareerEloModel()


def _surface(**_kwargs: object) -> BinaryMatchModel:
    return SurfaceEloModel()


def _welo(**_kwargs: object) -> BinaryMatchModel:
    return WEloModel()


def _rank(*, rankings: Sequence[RankingRecord] = (), **_kwargs: object) -> BinaryMatchModel:
    return RankBaselineModel(rankings)


def _logistic(
    *, rankings: Sequence[RankingRecord] = (), **_kwargs: object
) -> BinaryMatchModel:
    return LogisticFeatureModel(rankings)


def _market(
    *, implied_by_match: Mapping[str, float] | None = None, **_kwargs: object
) -> BinaryMatchModel:
    return MarketImpliedModel(implied_by_match)


def _constant(**_kwargs: object) -> BinaryMatchModel:
    return ConstantProbabilityModel(prob_a=0.5)


_FACTORIES: dict[str, ModelFactory] = {
    "tennis-elo-career-v1": _career,
    "tennis-elo-surface-v1": _surface,
    "tennis-welo-v1": _welo,
    "tennis-rank-baseline-v1": _rank,
    "tennis-logistic-v1": _logistic,
    "tennis-market-implied-v1": _market,
    "tennis-constant-v1": _constant,
}

__all__ = [
    "UnknownModelVersionError",
    "create_model",
    "default_model_version",
    "fit_registered_model",
    "is_registered",
    "list_model_versions",
    "needs_market_implied",
    "needs_rankings",
]
