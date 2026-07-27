"""Simple player-name matching for Kalshi slate → LiveTennis filtering."""

from __future__ import annotations

import re
import unicodedata

from tennis.ingestion.models import NormalizedTennisMatch


def normalize_player_name(name: str) -> str:
    """Lowercase, strip accents/punctuation, collapse whitespace."""
    text = unicodedata.normalize("NFKD", name.strip())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^\w\s]", "", text.lower())
    return " ".join(text.split())


def _last_token(name: str) -> str:
    tokens = normalize_player_name(name).split()
    return tokens[-1] if tokens else ""


def names_match(kalshi_name: str, provider_name: str) -> bool:
    """Return True when a Kalshi subtitle plausibly matches a provider name."""
    left = normalize_player_name(kalshi_name)
    right = normalize_player_name(provider_name)
    if not left or not right:
        return False
    if left == right:
        return True
    if left in right or right in left:
        return True
    left_last = _last_token(kalshi_name)
    right_last = _last_token(provider_name)
    if left_last and left_last == right_last and len(left_last) >= 3:
        return True
    return False


def match_involves_slate_player(
    match: NormalizedTennisMatch,
    slate_names: set[str],
) -> bool:
    """True if either side of the fixture matches any Kalshi slate player."""
    for slate_name in slate_names:
        if names_match(slate_name, match.player_a.name) or names_match(
            slate_name, match.player_b.name
        ):
            return True
    return False


def filter_matches_for_slate(
    matches: list[NormalizedTennisMatch],
    slate_names: set[str],
) -> list[NormalizedTennisMatch]:
    """Keep fixtures involving at least one Kalshi slate player."""
    if not slate_names:
        return []
    return [m for m in matches if match_involves_slate_player(m, slate_names)]


def dedupe_matches(
    matches: list[NormalizedTennisMatch],
) -> list[NormalizedTennisMatch]:
    """Last-write-wins dedupe by provider external_id."""
    by_id: dict[str, NormalizedTennisMatch] = {}
    for match in matches:
        by_id[match.external_id] = match
    return list(by_id.values())
