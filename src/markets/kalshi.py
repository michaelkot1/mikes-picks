"""Kalshi trade-api clients: RSA-signed authenticated client + candlesticks.

Signing scheme (Kalshi trade-api v2): every request carries three headers —
``KALSHI-ACCESS-KEY`` (the API key id), ``KALSHI-ACCESS-TIMESTAMP``
(milliseconds since epoch), and ``KALSHI-ACCESS-SIGNATURE``: the base64
RSA-PSS/SHA-256 signature of ``f"{timestamp_ms}{METHOD}{path}"`` where
``path`` includes the ``/trade-api/v2`` prefix and excludes any query string.
"""

from __future__ import annotations

import base64
import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from markets.models import MarketSnapshot

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://external-api.kalshi.com/trade-api/v2"
VALID_INTERVALS = frozenset({1, 60, 1440})
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_PAGE_LIMIT = 200


class KalshiError(RuntimeError):
    """Unrecoverable Kalshi API failure. Never contains key material."""


def sign_request(
    api_key_id: str,
    private_key_pem: str,
    timestamp_ms: int,
    method: str,
    path: str,
) -> dict[str, str]:
    """Build Kalshi auth headers for one request.

    ``path`` must include the ``/trade-api/v2`` prefix; any query string is
    stripped before signing (Kalshi signs the bare path only).
    """
    bare_path = urlsplit(path).path
    message = f"{timestamp_ms}{method.upper()}{bare_path}".encode("utf-8")
    private_key = _load_private_key(private_key_pem)
    signature = private_key.sign(
        message,
        padding.PSS(
            mgf=padding.MGF1(hashes.SHA256()),
            salt_length=padding.PSS.DIGEST_LENGTH,
        ),
        hashes.SHA256(),
    )
    return {
        "KALSHI-ACCESS-KEY": api_key_id,
        "KALSHI-ACCESS-TIMESTAMP": str(timestamp_ms),
        "KALSHI-ACCESS-SIGNATURE": base64.b64encode(signature).decode("ascii"),
    }


def _load_private_key(private_key_pem: str) -> rsa.RSAPrivateKey:
    try:
        key = load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
    except Exception as exc:
        # Deliberately drop the underlying message: it can echo key bytes.
        raise KalshiError(
            f"could not parse Kalshi RSA private key ({type(exc).__name__})"
        ) from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise KalshiError("Kalshi private key must be an RSA key")
    return key


class KalshiClient:
    """RSA-signed httpx client with bounded retries for Kalshi trade-api v2."""

    def __init__(
        self,
        *,
        api_key_id: str,
        private_key_pem: str,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.Client | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        sleep: Callable[[float], None] = time.sleep,
        now_ms: Callable[[], int] | None = None,
    ) -> None:
        if not api_key_id.strip():
            raise ValueError("api_key_id must be non-empty")
        # Fail fast on an unparseable key, before any request is attempted.
        _load_private_key(private_key_pem)
        self._api_key_id = api_key_id
        self._private_key_pem = private_key_pem
        self._base_url = base_url.rstrip("/")
        self._sign_path_prefix = urlsplit(self._base_url).path
        self._max_retries = max_retries
        self._sleep = sleep
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=self._base_url,
            timeout=timeout_seconds,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> KalshiClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- Generic transport -------------------------------------------------

    def get_json(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        """GET with signing and bounded retries (429/timeouts/5xx)."""
        return self._request_json("GET", path, params=params)

    def post_json(self, path: str, *, json: dict[str, Any] | None = None) -> Any:
        """POST with signing and bounded retries (429/timeouts/5xx)."""
        return self._request_json("POST", path, json_body=json)

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        last_error: Exception | None = None
        verb = method.upper()
        for attempt in range(1, self._max_retries + 1):
            headers = sign_request(
                self._api_key_id,
                self._private_key_pem,
                self._now_ms(),
                verb,
                f"{self._sign_path_prefix}{path}",
            )
            try:
                if verb == "GET":
                    response = self._client.get(path, params=params, headers=headers)
                elif verb == "POST":
                    response = self._client.post(path, json=json_body, headers=headers)
                else:
                    raise ValueError(f"unsupported HTTP method {verb}")
            except httpx.TimeoutException as exc:
                last_error = exc
                self._backoff(attempt, retry_after=None)
                continue
            except httpx.HTTPError as exc:
                last_error = exc
                self._backoff(attempt, retry_after=None)
                continue

            if response.status_code == 429:
                last_error = KalshiError("rate limited by Kalshi API")
                self._backoff(attempt, retry_after=response.headers.get("Retry-After"))
                continue
            if response.status_code >= 500:
                last_error = KalshiError(
                    f"Kalshi API server error status={response.status_code}"
                )
                self._backoff(attempt, retry_after=None)
                continue
            if response.status_code >= 400:
                raise KalshiError(
                    f"Kalshi API client error status={response.status_code} "
                    f"path={path}"
                )
            if response.status_code == 204 or not response.content:
                return {}
            return response.json()

        raise KalshiError(
            f"exhausted retries for {path}: {type(last_error).__name__}"
        ) from last_error

    def paginate(
        self,
        path: str,
        *,
        items_key: str,
        params: dict[str, Any] | None = None,
        page_limit: int = DEFAULT_PAGE_LIMIT,
    ) -> list[dict[str, Any]]:
        """Follow Kalshi cursor pagination until the cursor runs out."""
        items: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            page_params: dict[str, Any] = dict(params or {})
            page_params["limit"] = page_limit
            if cursor:
                page_params["cursor"] = cursor
            payload = self.get_json(path, params=page_params)
            if not isinstance(payload, dict):
                raise KalshiError(f"expected an object payload from {path}")
            page_items = payload.get(items_key) or []
            items.extend(item for item in page_items if isinstance(item, dict))
            cursor = payload.get("cursor") or None
            if not cursor or not page_items:
                return items

    def _backoff(self, attempt: int, *, retry_after: str | None) -> None:
        if retry_after is not None:
            try:
                delay = float(retry_after)
            except ValueError:
                delay = float(2 ** (attempt - 1))
        else:
            delay = float(2 ** (attempt - 1))
        logger.warning(
            "Retrying Kalshi API request attempt=%s delay_seconds=%s",
            attempt,
            delay,
        )
        self._sleep(delay)

    # -- Endpoints ----------------------------------------------------------

    def smoke_authenticated(self) -> dict[str, Any]:
        """Minimal authenticated call used by the auth-smoke CLI command."""
        payload = self.get_json("/portfolio/balance")
        if not isinstance(payload, dict):
            raise KalshiError("unexpected balance payload shape")
        return {"balance": payload.get("balance")}

    def get_exchange_status(self) -> dict[str, Any]:
        """GET /exchange/status — public per Kalshi docs (``security: []``).

        Still signed with our client so one transport path covers all calls.
        Key fields: ``exchange_active`` (False under maintenance / no state
        changes) and ``trading_active`` (False outside trading hours or when
        Kalshi pauses trading).
        """
        payload = self.get_json("/exchange/status")
        if not isinstance(payload, dict):
            raise KalshiError("unexpected exchange status payload shape")
        return payload

    def fetch_market(self, ticker: str) -> dict[str, Any]:
        payload = self.get_json(f"/markets/{quote(ticker, safe='')}")
        market = payload.get("market") if isinstance(payload, dict) else None
        if not isinstance(market, dict):
            raise KalshiError(f"market payload missing for ticker={ticker}")
        return market

    def fetch_orderbook(self, ticker: str) -> dict[str, Any]:
        """Return the order-book object, preferring the fixed-point form.

        Current Kalshi responses nest levels under ``orderbook_fp`` with
        dollar-string prices (``yes_dollars``/``no_dollars``). Older
        integer-cent books under ``orderbook`` are still accepted.
        """
        payload = self.get_json(f"/markets/{quote(ticker, safe='')}/orderbook")
        if not isinstance(payload, dict):
            return {}
        for key in ("orderbook_fp", "orderbook"):
            book = payload.get(key)
            if isinstance(book, dict):
                return book
        return {}

    def fetch_live_snapshot(
        self,
        ticker: str,
        *,
        match_id: str | None = None,
        observed_at: datetime | None = None,
    ) -> MarketSnapshot:
        """Point-in-time market + order-book state as an interval-0 snapshot."""
        market = self.fetch_market(ticker)
        orderbook = self.fetch_orderbook(ticker)
        now = observed_at or datetime.now(timezone.utc)
        return normalize_live_snapshot(
            market,
            orderbook,
            observed_at=now,
            match_id=match_id,
        )

    def create_order(self, body: dict[str, Any]) -> dict[str, Any]:
        """POST a live order (Kalshi V2 event-market create-order path).

        Callers must gate this behind ``Settings.live_orders`` — the signals
        execute CLI never invokes this when live trading is disabled.
        """
        payload = self.post_json("/portfolio/events/orders", json=body)
        if not isinstance(payload, dict):
            raise KalshiError("unexpected create_order payload shape")
        return payload


class KalshiHistoricalClient:
    """Fetch archived Kalshi candlesticks; results remain separate from BSD.

    The historical endpoint is public, so this client works unauthenticated;
    pass ``client=`` an httpx client or use ``auth=`` a ``KalshiClient`` for
    signed access if Kalshi ever requires it.
    """

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        client: httpx.Client | None = None,
        auth: KalshiClient | None = None,
    ) -> None:
        self._auth = auth
        self._client = (
            None
            if auth is not None
            else (client or httpx.Client(base_url=base_url, timeout=30.0))
        )

    def fetch_candlesticks(
        self,
        *,
        ticker: str,
        start_at: datetime,
        end_at: datetime,
        interval_minutes: int = 60,
        match_id: str | None = None,
    ) -> list[MarketSnapshot]:
        """Fetch candlesticks from live or historical partition.

        Recently settled markets often still live under
        ``GET /markets/{ticker}/candlesticks``; older archived markets require
        ``GET /historical/markets/{ticker}/candlesticks``. Try live first, then
        historical on 404 (cutoff boundary).
        """
        if interval_minutes not in VALID_INTERVALS:
            raise ValueError("interval_minutes must be 1, 60, or 1440")
        start = _as_utc(start_at)
        end = _as_utc(end_at)
        if start >= end:
            raise ValueError("start_at must precede end_at")
        encoded = quote(ticker, safe="")
        params = {
            "start_ts": int(start.timestamp()),
            "end_ts": int(end.timestamp()),
            "period_interval": interval_minutes,
        }
        payload = self._get_candlestick_payload(
            live_path=f"/markets/{encoded}/candlesticks",
            historical_path=f"/historical/markets/{encoded}/candlesticks",
            params=params,
        )
        response_ticker = str(payload.get("ticker") or ticker)
        return [
            _normalize_candlestick(
                response_ticker,
                raw,
                interval_minutes=interval_minutes,
                match_id=match_id,
            )
            for raw in payload.get("candlesticks", [])
        ]

    def _get_candlestick_payload(
        self,
        *,
        live_path: str,
        historical_path: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        last_error: Exception | None = None
        for path in (live_path, historical_path):
            try:
                if self._auth is not None:
                    return self._auth.get_json(path, params=params)
                assert self._client is not None
                response = self._client.get(path, params=params)
                if response.status_code == 404:
                    last_error = httpx.HTTPStatusError(
                        "not found",
                        request=response.request,
                        response=response,
                    )
                    continue
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise KalshiError("candlestick response must be an object")
                return payload
            except httpx.HTTPStatusError as exc:
                last_error = exc
                if exc.response is not None and exc.response.status_code == 404:
                    continue
                raise
            except KalshiError as exc:
                # Authenticated client wraps 404 as KalshiError — try next path.
                if "status=404" in str(exc):
                    last_error = exc
                    continue
                raise
        if last_error is not None:
            raise last_error
        raise KalshiError("candlestick fetch failed with no response")


def normalize_live_snapshot(
    market: dict[str, Any],
    orderbook: dict[str, Any],
    *,
    observed_at: datetime,
    match_id: str | None = None,
) -> MarketSnapshot:
    """Normalize live market + orderbook payloads to an interval-0 snapshot.

    Prefer Kalshi's fixed-point dollar fields (``yes_bid_dollars``,
    ``volume_fp``, …). Fall back to legacy integer-cent fields
    (``yes_bid``, ``volume``, …) so older fixtures and API shapes still work.
    """
    now = _as_utc(observed_at)
    ticker = str(market.get("ticker") or "")
    if not ticker:
        raise ValueError("live market payload missing ticker")
    return MarketSnapshot(
        market_ticker=ticker,
        match_id=match_id,
        period_start_at=now,
        period_end_at=now,
        interval_minutes=0,
        yes_bid_close=None,
        yes_ask_close=None,
        price_open=None,
        price_high=None,
        price_low=None,
        price_close=_quote_dollars(market, "last_price"),
        price_mean=None,
        volume=_quantity(market, "volume"),
        open_interest=_quantity(market, "open_interest"),
        raw_payload={"market": market, "orderbook": orderbook},
        yes_bid=_quote_dollars(market, "yes_bid"),
        yes_ask=_quote_dollars(market, "yes_ask"),
        no_bid=_quote_dollars(market, "no_bid"),
        no_ask=_quote_dollars(market, "no_ask"),
        order_book_summary=summarize_orderbook(orderbook),
    )


def summarize_orderbook(orderbook: dict[str, Any]) -> dict[str, Any]:
    """Compact resting-liquidity summary; the full book stays in raw_payload."""
    summary: dict[str, Any] = {}
    for side in ("yes", "no"):
        levels = (
            orderbook.get(f"{side}_dollars")
            or orderbook.get(side)
            or []
        )
        clean: list[tuple[Decimal, Decimal]] = []
        for level in levels:
            if not isinstance(level, (list, tuple)) or len(level) < 2:
                continue
            price = _as_decimal_price(level[0])
            qty = Decimal(str(level[1]))
            if price is not None:
                clean.append((price, qty))
        best_bid = max((price for price, _qty in clean), default=None)
        summary[f"{side}_levels"] = len(clean)
        summary[f"{side}_depth_contracts"] = str(
            sum((qty for _price, qty in clean), Decimal(0))
        )
        summary[f"{side}_best_bid"] = str(best_bid) if best_bid is not None else None
    return summary


def _quote_dollars(market: dict[str, Any], field: str) -> Decimal | None:
    """Read ``{field}_dollars`` (string) or legacy integer-cent ``{field}``."""
    dollars = market.get(f"{field}_dollars")
    if dollars is not None:
        return Decimal(str(dollars))
    cents = market.get(field)
    if cents is None:
        return None
    return Decimal(int(cents)) * Decimal("0.01")


def _quantity(market: dict[str, Any], field: str) -> Decimal:
    """Read ``{field}_fp`` (string) or legacy integer ``{field}``."""
    fixed = market.get(f"{field}_fp")
    if fixed is not None:
        return Decimal(str(fixed))
    return Decimal(str(market.get(field) or 0))


def _as_decimal_price(value: object) -> Decimal | None:
    if value is None:
        return None
    # Integer cents (legacy) vs already-dollar strings/numbers.
    if isinstance(value, int):
        return Decimal(value) * Decimal("0.01")
    return Decimal(str(value))


def _normalize_candlestick(
    ticker: str,
    raw: dict[str, Any],
    *,
    interval_minutes: int,
    match_id: str | None,
) -> MarketSnapshot:
    end_at = datetime.fromtimestamp(int(raw["end_period_ts"]), tz=timezone.utc)
    price = _mapping(raw, "price")
    yes_bid = _mapping(raw, "yes_bid")
    yes_ask = _mapping(raw, "yes_ask")
    return MarketSnapshot(
        market_ticker=ticker,
        match_id=match_id,
        period_start_at=end_at - timedelta(minutes=interval_minutes),
        period_end_at=end_at,
        interval_minutes=interval_minutes,
        yes_bid_close=_optional_decimal(yes_bid.get("close")),
        yes_ask_close=_optional_decimal(yes_ask.get("close")),
        price_open=_optional_decimal(price.get("open")),
        price_high=_optional_decimal(price.get("high")),
        price_low=_optional_decimal(price.get("low")),
        price_close=_optional_decimal(price.get("close")),
        price_mean=_optional_decimal(price.get("mean")),
        volume=Decimal(str(raw["volume"])),
        open_interest=Decimal(str(raw["open_interest"])),
        raw_payload=raw,
    )


def _mapping(raw: dict[str, Any], key: str) -> dict[str, Any]:
    value = raw.get(key)
    if not isinstance(value, dict):
        raise ValueError(f"candlestick {key} must be an object")
    return value


def _optional_decimal(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("Kalshi request timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)
