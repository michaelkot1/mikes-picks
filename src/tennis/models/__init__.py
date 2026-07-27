"""Binary match-winner models (rank / Elo / surface Elo / WElo / logistic)."""

from tennis.models.constant import ConstantProbabilityModel
from tennis.models.elo import CareerEloModel, SurfaceEloModel, WEloModel
from tennis.models.logistic import CalibratedLogisticModel, LogisticFeatureModel
from tennis.models.market import MarketImpliedModel
from tennis.models.rank import RankBaselineModel
from tennis.models.registry import (
    UnknownModelVersionError,
    create_model,
    default_model_version,
    fit_registered_model,
    list_model_versions,
)

__all__ = [
    "CalibratedLogisticModel",
    "CareerEloModel",
    "ConstantProbabilityModel",
    "LogisticFeatureModel",
    "MarketImpliedModel",
    "RankBaselineModel",
    "SurfaceEloModel",
    "UnknownModelVersionError",
    "WEloModel",
    "create_model",
    "default_model_version",
    "fit_registered_model",
    "list_model_versions",
]
