"""Loopback-only-by-default terminal HTTP/WebSocket transport, API version 1."""

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError, WebSocketRequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .display_boundary import DisplayBoundary, display_document, safe_detail
from .display_frame import pack_frame
from .funding_reference import gate_for, reference_funding
from .instruments import Instrument
from .precision import decimal
from .ownership import join_owned
from .runtime import RuntimeFailure, TerminalRuntime
from .transport import PublicTransportError


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CreateSession(StrictInput):
    mode: Literal["demo", "replay", "live"] = "demo"
    source_id: str | None = Field(default=None, max_length=256)
    instrument_id: str | None = Field(default=None, max_length=512)


class SessionAction(StrictInput):
    session_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-f0-9]+$")
    generation: str = Field(max_length=20, pattern=r"^[0-9]+$")


class DisplayListings(StrictInput):
    venue: str = Field(min_length=1, max_length=32)


class GeminiProduct(SessionAction):
    symbol: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z0-9]+$")


class DisplayWatch(SessionAction):
    instrument_ids: list[Annotated[str, Field(min_length=1, max_length=512)]] = Field(
        max_length=48
    )


class MarketDataRequest(SessionAction):
    after_delivery: str = Field(default="0", max_length=24, pattern=r"^[0-9]+$")
    after_event: int = Field(default=-1, ge=-1, le=10**9)
    limit: int = Field(default=1000, ge=1, le=2000)

    @model_validator(mode="after")
    def initial_cursor(self):
        if int(self.after_delivery) == 0 and self.after_event != -1:
            raise ValueError("initial market cursor event must be -1")
        return self


class RecordingStart(SessionAction):
    scope: Literal["instrument", "cohort"] = "instrument"


class RecordingStop(SessionAction):
    id: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]{32}$")


class SelectInstrument(SessionAction):
    instrument_id: str = Field(min_length=1, max_length=512)


class ComparisonAction(SelectInstrument):
    enabled: bool
    scope: Literal["market", "context"] = "market"


class ReplayAction(SessionAction):
    action: Literal["play", "pause", "step", "speed", "seek", "reset"]
    count: int = Field(default=1, ge=1, le=1000)
    speed: str = Field(default="1", max_length=32)
    delivery_index: str = Field(default="0", max_length=20, pattern=r"^[0-9]+$")

    @field_validator("speed")
    @classmethod
    def valid_speed(cls, value):
        parsed = decimal(value, positive=True)
        if not decimal("0.01") <= parsed <= decimal("100"):
            raise ValueError("speed must be 0.01..100")
        return value


class ClockInput(StrictInput):
    clock_id: str = Field(min_length=1, max_length=256)
    mono_ns: str = Field(max_length=24, pattern=r"^[0-9]+$")
    wall_ns: str | None = Field(default=None, max_length=24, pattern=r"^[0-9]+$")


class FXInput(StrictInput):
    base_asset_id: str = Field(min_length=1, max_length=256)
    quote_asset_id: str = Field(min_length=1, max_length=256)
    bid: str = Field(max_length=128)
    ask: str = Field(max_length=128)
    asof: ClockInput
    source: str = Field(min_length=1, max_length=256)
    conversion_fee_rate: str | None = Field(default=None, max_length=128)
    assumed: bool = True


class InventoryInput(StrictInput):
    venue: str = Field(min_length=1, max_length=256)
    asset_id: str = Field(min_length=1, max_length=256)
    available: str = Field(max_length=128)
    provenance: str = Field(
        default="user supplied prefunded balance", min_length=1, max_length=256
    )
    asof: ClockInput | None = None


class CostRequest(SessionAction):
    side: Literal["buy", "sell"]
    base_quantity: str | None = Field(default=None, max_length=128)
    quote_budget: str | None = Field(default=None, max_length=128)
    fee_bps: str | None = Field(default=None, max_length=128)
    fee_provenance: str | None = Field(default=None, min_length=1, max_length=256)
    fee_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    latency_bps: str = Field(default="0", max_length=128)
    rebalance_quote: str = Field(default="0", max_length=128)
    numeraire: str | None = Field(default=None, min_length=1, max_length=256)
    fx_rates: list[FXInput] = Field(default_factory=list, max_length=16)
    inventory: list[InventoryInput] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def validate_financial_inputs(self):
        if (self.base_quantity is None) == (self.quote_budget is None):
            raise ValueError("exactly one base quantity or quote budget is required")
        for name in (
            "base_quantity",
            "quote_budget",
            "fee_bps",
            "latency_bps",
            "rebalance_quote",
        ):
            value = getattr(self, name)
            if value is not None:
                parsed = decimal(
                    value, positive=name in ("base_quantity", "quote_budget")
                )
                if parsed < 0:
                    raise ValueError(name + " must be nonnegative")
                if name in ("fee_bps", "latency_bps") and parsed > 10000:
                    raise ValueError(name + " exceeds 10000")
        fee_fields = (self.fee_bps, self.fee_provenance, self.fee_date)
        if any(value is not None for value in fee_fields) and not all(
            value is not None for value in fee_fields
        ):
            raise ValueError("fee rate, provenance and date must be supplied together")
        if self.fee_date is not None:
            from datetime import date

            date.fromisoformat(self.fee_date)
        return self


class CandleRequest(SessionAction):
    interval: str = Field(min_length=1, max_length=8, pattern=r"^[1-9][0-9]*[mhdwM]$")
    limit: int = Field(default=300, ge=1, le=500)
    source: Literal["session_trades", "venue_ohlcv"] = "session_trades"
    instrument_ids: list[str] = Field(default_factory=list, max_length=16)
    before_ns: str | None = Field(default=None, max_length=19, pattern=r"^[1-9][0-9]*$")

    @model_validator(mode="after")
    def valid_candle_boundary(self):
        if self.before_ns is not None:
            if self.source != "venue_ohlcv":
                raise ValueError("older history requires venue_ohlcv")
            if int(self.before_ns) > 2**63 - 1:
                raise ValueError("candle boundary exceeds signed 64-bit timestamp")
        return self

    @field_validator("instrument_ids")
    @classmethod
    def valid_candle_cohort(cls, values):
        if any(not 1 <= len(value) <= 256 for value in values):
            raise ValueError("invalid candle instrument identity")
        if len(values) != len(set(values)):
            raise ValueError("duplicate candle instrument identity")
        return values


class VisualizationRequest(SessionAction):
    """Optional price_min pins a pane's exact, nonnegative lower grid origin.

    It must align to an explicit price_step and cannot request recenter. The
    displayed low is max(0, price_min + price_offset_rows * price_step).
    Omitting it retains the shared legacy auto-fit/recenter behavior.
    """

    start_ns: str | None = Field(default=None, max_length=24, pattern=r"^[0-9]+$")
    end_ns: str | None = Field(default=None, max_length=24, pattern=r"^[0-9]+$")
    price_step: str | None = Field(default=None, max_length=128)
    price_min: str | None = Field(default=None, max_length=128)
    price_offset_rows: int = Field(default=0, ge=-100000, le=100000)
    recenter: bool = False
    bucket_ns: Literal["1000000000", "5000000000", "10000000000"] | None = None
    rows: int = Field(default=128, ge=32, le=256)
    max_columns: int = Field(default=180, ge=1, le=600)
    after_column: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("price_step")
    @classmethod
    def valid_step(cls, value):
        if value is not None:
            decimal(value, positive=True)
        return value

    @model_validator(mode="after")
    def valid_origin(self):
        if self.price_min is not None:
            decimal(self.price_min, nonnegative=True)
            if self.price_step is None:
                raise ValueError("price_min requires explicit price_step")
            if self.recenter:
                raise ValueError("price_min cannot be combined with recenter")
        return self


class LadderRequest(SessionAction):
    price_step: str | None = Field(default=None, max_length=128)
    rows: int = Field(default=20, ge=1, le=100)

    @field_validator("price_step")
    @classmethod
    def valid_step(cls, value):
        if value is not None:
            decimal(value, positive=True)
        return value


class ProposalRiskRequest(SessionAction):
    side: Literal["buy", "sell"]
    entry_price: str = Field(max_length=128)
    stop_price: str = Field(max_length=128)
    base_quantity: str | None = Field(default=None, max_length=128)
    risk_budget: str | None = Field(default=None, max_length=128)
    fee_bps: str | None = Field(default=None, max_length=128)
    fee_provenance: str | None = Field(default=None, min_length=1, max_length=256)
    fee_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")

    @model_validator(mode="after")
    def validate_proposal(self):
        if (self.base_quantity is None) == (self.risk_budget is None):
            raise ValueError("exactly one base quantity or risk budget is required")
        for name in ("entry_price", "stop_price", "base_quantity", "risk_budget"):
            value = getattr(self, name)
            if value is not None:
                decimal(value, positive=True)
        fee_fields = (self.fee_bps, self.fee_provenance, self.fee_date)
        if any(value is not None for value in fee_fields) and not all(
            value is not None for value in fee_fields
        ):
            raise ValueError("fee rate, provenance and date must be supplied together")
        if self.fee_bps is not None:
            if not 0 <= decimal(self.fee_bps) < 10000:
                raise ValueError("fee bps must be nonnegative and below 10000")
            from datetime import date

            assert self.fee_date is not None
            date.fromisoformat(self.fee_date)
        return self


class FeeInput(StrictInput):
    fee_bps: str | None = Field(default=None, max_length=128)
    fee_provenance: str | None = Field(default=None, min_length=1, max_length=256)
    fee_date: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    fee_asset_id: str | None = Field(default=None, min_length=1, max_length=256)

    @model_validator(mode="after")
    def validate_fee(self):
        values = (self.fee_bps, self.fee_provenance, self.fee_date)
        if any(value is not None for value in values):
            if not all(value is not None for value in values):
                raise ValueError(
                    "fee rate, provenance and date must be supplied together"
                )
            assert self.fee_bps is not None
            if not 0 <= decimal(self.fee_bps) < 10000:
                raise ValueError("fee bps must be nonnegative and below 10000")
            from datetime import date

            assert self.fee_date is not None
            date.fromisoformat(self.fee_date)
        return self


class AlertQuery(SessionAction):
    event_limit: int = Field(default=20, ge=1, le=100)


class AlertRuleRequest(AlertQuery):
    rule_id: str | None = Field(default=None, min_length=1, max_length=128)
    instrument_id: str | None = Field(default=None, min_length=1, max_length=512)
    kind: Literal[
        "spread_shock",
        "depth_shock",
        "large_executed_print",
        "event_ofi",
        "best_quote_imbalance",
        "persistent_displayed_liquidity",
        "net_cost",
    ]
    direction: Literal["above", "below"]
    threshold: str = Field(max_length=128)
    rearm_threshold: str = Field(max_length=128)
    window_ns: str = Field(default="0", max_length=20, pattern=r"^[0-9]+$")
    cooldown_ns: str = Field(default="0", max_length=20, pattern=r"^[0-9]+$")
    depth_side: Literal["bid", "ask"] = "bid"
    depth_bps: str = Field(default="10", max_length=128)
    sell_instrument_id: str | None = Field(default=None, min_length=1, max_length=512)
    base_quantity: str | None = Field(default=None, max_length=128)
    buy_fees: FeeInput = Field(default_factory=FeeInput)
    sell_fees: FeeInput = Field(default_factory=FeeInput)
    latency_bps: str = Field(default="0", max_length=128)
    rebalance_quote: str = Field(default="0", max_length=128)


class AlertRemoveRequest(AlertQuery):
    rule_id: str = Field(min_length=1, max_length=128)


class AlertEvidenceRequest(SessionAction):
    rule_id: str | None = Field(default=None, min_length=1, max_length=128)
    event_id: str | None = Field(default=None, max_length=20, pattern=r"^[0-9]+$")

    @model_validator(mode="after")
    def validate_target(self):
        if (self.rule_id is None) == (self.event_id is None):
            raise ValueError("choose one current rule or historical event")
        return self


class ContextRequest(SessionAction):
    fx_rates: list[FXInput] = Field(default_factory=list, max_length=16)


class PositioningRequest(SessionAction):
    interval: str = Field(min_length=1, max_length=8, pattern=r"^[1-9][0-9]*[mhdwM]$")
    limit: int = Field(default=300, ge=1, le=500)


class PaperQuery(SessionAction):
    orders_limit: int = Field(default=20, ge=1, le=100)
    fills_limit: int = Field(default=20, ge=1, le=100)
    funding_payments_limit: int = Field(default=20, ge=1, le=100)
    liquidations_limit: int = Field(default=20, ge=1, le=100)


class PaperFeeInput(FeeInput):
    instrument_id: str = Field(min_length=1, max_length=512)


class PaperRiskInput(StrictInput):
    instrument_id: str = Field(min_length=1, max_length=512)
    leverage: str = Field(max_length=128)
    maintenance_margin_rate: str = Field(max_length=128)
    liquidation_fee_rate: str = Field(max_length=128)
    provenance: str = Field(min_length=1, max_length=4096)
    asof_wall_ns: str = Field(max_length=20, pattern=r"^[0-9]+$")


class PaperFundingEventInput(StrictInput):
    wall_ns: str = Field(max_length=20, pattern=r"^[0-9]+$")
    rate: str = Field(max_length=128)


class PaperFundingInput(StrictInput):
    instrument_id: str = Field(min_length=1, max_length=512)
    mode: Literal["none", "periodic", "events"]
    provenance: str = Field(min_length=1, max_length=4096)
    asof_wall_ns: str = Field(max_length=20, pattern=r"^[0-9]+$")
    rate: str | None = Field(default=None, max_length=128)
    interval_ns: str | None = Field(default=None, max_length=20, pattern=r"^[0-9]+$")
    first_wall_ns: str | None = Field(default=None, max_length=20, pattern=r"^[0-9]+$")
    events: list[PaperFundingEventInput] = Field(
        default_factory=list, max_length=10_000
    )


class PaperConfigureRequest(PaperQuery):
    balances: list[InventoryInput] = Field(max_length=64)
    fees: list[PaperFeeInput] = Field(max_length=64)
    risk_models: list[PaperRiskInput] = Field(default_factory=list, max_length=64)
    funding_models: list[PaperFundingInput] = Field(default_factory=list, max_length=64)
    feed_latency_ns: str = Field(default="0", max_length=20, pattern=r"^[0-9]+$")
    decision_latency_ns: str = Field(default="0", max_length=20, pattern=r"^[0-9]+$")
    order_latency_ns: str = Field(default="0", max_length=20, pattern=r"^[0-9]+$")


class PaperOrderInput(PaperQuery):
    instrument_id: str | None = Field(default=None, min_length=1, max_length=512)
    side: Literal["buy", "sell"]
    quantity: str = Field(max_length=128)
    order_type: Literal["market", "limit"] = "market"
    limit_price: str | None = Field(default=None, max_length=128)
    reduce_only: bool = False


class PaperCancelRequest(PaperQuery):
    order_id: str = Field(min_length=1, max_length=128)


class PaperRunRequest(PaperQuery):
    run_id: str = Field(min_length=1, max_length=128)


class PaperRunsRequest(SessionAction):
    limit: int = Field(default=20, ge=1, le=100)


class JournalQuery(SessionAction):
    limit: int = Field(default=50, ge=1, le=100)
    all_sources: bool = False
    run_id: str | None = Field(default=None, min_length=1, max_length=128)


class JournalPutRequest(SessionAction):
    entry_id: str | None = Field(default=None, min_length=1, max_length=128)
    rationale: str = Field(min_length=1, max_length=8192)
    entry: str | None = Field(default=None, max_length=128)
    stop: str | None = Field(default=None, max_length=128)
    context: str = Field(default="", max_length=16384)
    run_id: str | None = Field(default=None, min_length=1, max_length=128)
    order_id: str | None = Field(default=None, min_length=1, max_length=128)


class ResearchQuery(SessionAction):
    limit: int = Field(default=20, ge=1, le=100)
    attempt_id: str | None = Field(default=None, min_length=1, max_length=128)
    trial_offset: int = Field(default=0, ge=0, le=50000)
    trial_limit: int = Field(default=50, ge=1, le=200)


class VisualAck(SessionAction):
    view_id: str = Field(min_length=1, max_length=64, pattern=r"^[a-f0-9]+$")
    browser_receive_to_paint_ms: float = Field(ge=0, le=60000, allow_inf_nan=False)


class RenderAck(StrictInput):
    type: Literal["ack"]
    frame_id: str = Field(max_length=24, pattern=r"^[0-9]+$")
    browser_receive_to_paint_ms: float = Field(ge=0, le=60000, allow_inf_nan=False)


class LocalBoundary:
    """Reject untrusted browser origins and bounded request bodies before parsing."""

    def __init__(self, app, origins):
        self.app, self.origins = app, frozenset(origins)

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = {key.lower(): value for key, value in scope.get("headers", ())}
        origin = headers.get(b"origin", b"").decode("latin-1")
        if (origin and origin not in self.origins) or headers.get(
            b"sec-fetch-site"
        ) == b"cross-site":
            if scope["type"] == "websocket":
                return await send({"type": "websocket.close", "code": 1008})
            return await JSONResponse(
                {"detail": "origin not allowed"}, status_code=403
            )(scope, receive, send)
        if scope["type"] == "http":
            # Buffer only this small bounded API body, including chunked input.
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body.extend(message.get("body", b""))
                if len(body) > 65536:
                    return await JSONResponse(
                        {"detail": "request body too large"}, status_code=413
                    )(scope, receive, send)
                if not message.get("more_body", False):
                    break
            sent = False

            async def bounded_receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {
                        "type": "http.request",
                        "body": bytes(body),
                        "more_body": False,
                    }
                return await receive()

            return await self.app(scope, bounded_receive, send)
        return await self.app(scope, receive, send)


def create_app(
    runtime: TerminalRuntime | None = None,
    *,
    allowed_hosts=("127.0.0.1", "localhost", "[::1]"),
    allowed_origins=(
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    ),
    frontend_dist: Path | None = None,
    intelligence_root: Path | None = None,
) -> FastAPI:
    runtime = runtime or TerminalRuntime()
    display = getattr(runtime, "display", None)
    dist = frontend_dist or Path(__file__).resolve().parents[2] / "frontend" / "dist"
    intelligence_reader = None

    @asynccontextmanager
    async def lifespan(app):
        async def cleanup():
            try:
                if intelligence_reader is not None:
                    await intelligence_reader.close()
            finally:
                await runtime.close()

        try:
            await runtime.start()
            yield
        finally:
            await join_owned(asyncio.create_task(cleanup()))

    app = FastAPI(
        title="Limit Orderbook terminal",
        version="1",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None if display is not None else "/openapi.json",
    )
    app.state.runtime = runtime
    app.add_middleware(LocalBoundary, origins=allowed_origins)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(allowed_hosts))
    if display is not None:
        # Added last so it also encloses origin, host and parsing failures.
        app.add_middleware(DisplayBoundary, origins=allowed_origins, frontend_dist=dist)

        @app.get("/api/v1/discovery")
        async def display_discovery():
            states = {
                "unknown",
                "available",
                "unavailable",
                "blocked",
                "ready",
                "failed",
            }
            return {
                "enabled": False,
                "reason": "provider_discovery_disabled",
                "perpfinder": bool(display.perpfinder),
                **(
                    {"gemini_symbols": list(display.gemini_symbols)}
                    if "gemini" in display.venues
                    else {}
                ),
                "venues": [
                    {
                        "venue": venue,
                        "metadata_state": status.state
                        if status.state in states
                        else "unavailable",
                        "metadata_detail": "display_metadata_available"
                        if status.state in ("available", "ready")
                        else "display_metadata_unavailable",
                    }
                    for venue, status in display.registry.catalog.statuses.items()
                ],
            }

        @app.exception_handler(RequestValidationError)
        async def display_validation(request: Request, exc: RequestValidationError):
            return JSONResponse({"detail": "invalid display request"}, status_code=422)

        @app.exception_handler(WebSocketRequestValidationError)
        async def display_socket_validation(
            websocket: WebSocket, exc: WebSocketRequestValidationError
        ):
            await websocket.close(code=1008)

        @app.exception_handler(HTTPException)
        async def display_http_error(request: Request, exc: HTTPException):
            return JSONResponse(
                {"detail": safe_detail(exc.status_code)}, status_code=exc.status_code
            )
    else:
        from .intelligence_api import create_router
        from .live_directory import install_live_directory

        configured_root = (
            intelligence_root
            if intelligence_root is not None
            else os.environ.get("LOB_INTELLIGENCE_ROOT")
        )
        intelligence_router, intelligence_reader = create_router(
            Path(configured_root).absolute() if configured_root else None
        )
        install_live_directory(app, runtime)
        app.include_router(intelligence_router)

    @app.exception_handler(RuntimeFailure)
    async def runtime_failure(request: Request, exc: RuntimeFailure):
        detail = (
            safe_detail(exc.status, exc.detail) if display is not None else exc.detail
        )
        return JSONResponse({"detail": detail}, status_code=exc.status)

    @app.exception_handler(ValueError)
    async def invalid_value(request: Request, exc: ValueError):
        detail = "invalid display request" if display is not None else str(exc)[:1024]
        return JSONResponse({"detail": detail}, status_code=422)

    from .instruments import UnknownInstrument

    @app.exception_handler(UnknownInstrument)
    async def unknown_instrument(request: Request, exc: UnknownInstrument):
        return JSONResponse({"detail": "unknown exact instrument"}, status_code=422)

    @app.get("/health/live")
    async def live():
        return {"live": not runtime.closed}

    @app.get("/health/ready")
    async def ready():
        reasons = []
        sources = list(runtime.sources.values())
        if not any(source["status"] == "ready" for source in sources):
            reasons.append("no_ready_source")
        if not runtime.sessions:
            reasons.append("no_synchronized_session")
        for session in tuple(runtime.sessions.values()):
            health = session.health()
            if not health["ready"]:
                reasons.append(session.id + ":" + ",".join(health["reasons"]))
        return JSONResponse(
            {"ready": not reasons, "reasons": reasons, "sources": sources},
            status_code=503 if reasons else 200,
        )

    async def catalog_response(
        request: Request, source_id, *, include_sources=True, directory=False
    ):
        selected: tuple[Instrument, ...]
        if directory:
            selected = ()
        elif source_id is not None:
            runtime.source(source_id)
            selected = runtime.source_instruments.get(source_id, ())
        else:
            selected = tuple(runtime.instruments.values())
        sources = (
            tuple(
                {**source, "reasons": list(source["reasons"])}
                for source in runtime.sources.values()
            )
            if include_sources
            else ()
        )
        content, etag = await runtime._catalog_work(
            runtime._catalog_response,
            selected,
            sources,
            "live" if runtime.enable_live else runtime.demo_id,
            ("sources",) if directory else ("instruments", source_id, include_sources),
        )
        headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
        candidates = request.headers.get("if-none-match", "").split(",")
        if any(
            candidate.strip() in (etag, "W/" + etag, "*") for candidate in candidates
        ):
            return Response(status_code=304, headers=headers)
        # Already encoded off-loop; avoid a second recursive framework walk.
        return Response(content=content, media_type="application/json", headers=headers)

    @app.get("/api/v1/sources")
    async def sources(request: Request):
        return await catalog_response(request, None, directory=True)

    @app.get("/api/v1/instruments")
    async def instruments(
        request: Request,
        source_id: str | None = Query(default=None, max_length=256),
        include_sources: bool = Query(default=True),
    ):
        return await catalog_response(
            request, source_id, include_sources=include_sources
        )

    @app.get("/api/v1/sessions")
    async def sessions():
        return {
            "sessions": [
                {
                    "id": session.id,
                    "generation": str(session.generation),
                    "mode": session.mode,
                    "source_id": session.source_id,
                    "status": session.status,
                }
                for session in runtime.sessions.values()
            ]
        }

    @app.post("/api/v1/sessions", status_code=201)
    async def create_session(request: CreateSession):
        mode = (
            "live"
            if display is not None and "mode" not in request.model_fields_set
            else request.mode
        )
        session = await runtime.create(mode, request.source_id, request.instrument_id)
        return await session.frame()

    @app.get("/api/v1/sessions/{session_id}")
    async def session_frame(session_id: str):
        snapshot = await runtime.get(session_id).frame()
        # Native DTOs are already JSON-safe, completed-owner snapshots. Encode
        # off-loop and bypass FastAPI's second recursive jsonable_encoder walk.
        return await runtime._catalog_work(JSONResponse, snapshot)

    @app.delete("/api/v1/sessions/{session_id}")
    async def delete_session(session_id: str):
        await runtime.remove(session_id)
        return {"closed": True}

    @asynccontextmanager
    async def presentation_change(session):
        async with session.activity(), session.actions:
            # Wake a paused socket at both edges of long operations. Commands
            # still serialize on the owner; a wake carries no market evidence.
            session.presentation_changed.set()
            try:
                yield
            finally:
                session.presentation_changed.set()

    @app.post("/api/v1/subscriptions")
    async def subscribe(request: SelectInstrument):
        session = runtime.get(request.session_id)
        async with presentation_change(session):
            return await runtime.select(
                session, request.generation, request.instrument_id
            )

    @app.post("/api/v1/comparisons")
    async def comparison(request: ComparisonAction):
        session = runtime.get(request.session_id)
        async with session.activity(), session.actions:
            return await runtime.compare(
                session,
                request.generation,
                request.instrument_id,
                request.enabled,
                request.scope,
            )

    if display is not None:
        if display.perpfinder:

            @app.post("/api/v1/display/funding")
            async def display_funding(request: SessionAction, http_request: Request):
                session = runtime.get(request.session_id)

                def pinned_asset():
                    session.check(request.generation)
                    if (
                        runtime.sessions.get(session.id) is not session
                        or session.mode != "live"
                        or session.source_id != "live"
                        or session.status != "live"
                        or session.instrument_id is None
                        or session.key is None
                        or session.key.instrument_id != session.instrument_id
                    ):
                        raise RuntimeFailure(403, "display operation not allowed")
                    runtime._require_display_live("live", (session.instrument_id,))
                    try:
                        (instrument,) = display.resolve((session.instrument_id,))
                    except ValueError:
                        raise RuntimeFailure(
                            409, "display state changed or unavailable"
                        ) from None
                    if (
                        instrument.venue != "hyperliquid"
                        or instrument.api_family != "info"
                        or instrument.market_type != "perpetual"
                        or instrument.dex_namespace != "default"
                        or instrument.status != "active"
                        or instrument.metadata_status != "verified"
                        or instrument.data_access != "available"
                        or str(instrument.instrument_id)
                        != f"hyperliquid:info:perpetual:{instrument.native_symbol}"
                        or instrument.base.ticker != instrument.native_symbol
                        or str(instrument.base.asset_id) != instrument.native_symbol
                        or not instrument.native_symbol.isascii()
                        or not instrument.native_symbol.isalnum()
                        or len(instrument.native_symbol) > 32
                        or not any(
                            spec.key == session.key and spec.instrument == instrument
                            for spec in session.streams
                        )
                    ):
                        raise RuntimeFailure(403, "display operation not allowed")
                    display.transport.check("perpfinder")
                    return instrument.native_symbol

                async with session.activity():
                    asset = pinned_asset()
                    if await http_request.is_disconnected():
                        raise RuntimeFailure(
                            409, "display state changed or unavailable"
                        )
                    if pinned_asset() != asset:
                        raise RuntimeFailure(
                            409, "display state changed or unavailable"
                        )
                    gate = gate_for(display)
                    if not gate.reserve():
                        raise RuntimeFailure(429, "display capacity reached")
                    try:
                        result = await reference_funding(display, asset)
                        if await http_request.is_disconnected():
                            raise RuntimeFailure(
                                409, "display state changed or unavailable"
                            )
                        if pinned_asset() != asset:
                            raise RuntimeFailure(
                                409, "display state changed or unavailable"
                            )
                    except PublicTransportError as exc:
                        status = (
                            429
                            if exc.reason == "rate_limited"
                            else 403
                            if exc.reason
                            in ("blocked", "expired", "exhausted", "closed")
                            or exc.status in (401, 403, 451)
                            else 503
                        )
                        raise RuntimeFailure(
                            status, "display source unavailable"
                        ) from None
                    except ValueError:
                        raise RuntimeFailure(
                            503, "display source unavailable"
                        ) from None
                    finally:
                        gate.release()
                    return {
                        "session_id": session.id,
                        "generation": str(session.generation),
                        **result,
                    }

        @app.post("/api/v1/display/listings")
        async def display_listings(request: DisplayListings):
            return await runtime.refresh_listings(request.venue)

        @app.post("/api/v1/display/watch")
        async def display_watch(request: DisplayWatch):
            session = runtime.get(request.session_id)
            async with presentation_change(session):
                session.check(request.generation)
                return await runtime.watch(
                    session, request.generation, request.instrument_ids
                )

        if "gemini" in display.venues:

            @app.post("/api/v1/display/gemini-product")
            async def display_gemini_product(request: GeminiProduct):
                session = runtime.get(request.session_id)
                async with session.activity(), session.actions:
                    if session.mode != "live":
                        raise RuntimeFailure(403, "display operation not allowed")
                    session.check(request.generation)
                    runtime._require_display_live(
                        "live", (f"gemini:ws-v1:spot:{request.symbol}",)
                    )
                    try:
                        display.transport.check("gemini")
                        instrument = await display.verify_gemini_product(request.symbol)
                        display.transport.check("gemini")
                    except PublicTransportError as exc:
                        if exc.reason == "rate_limited":
                            raise RuntimeFailure(
                                429, "display listings throttled"
                            ) from None
                        if exc.reason == "discovery_in_progress":
                            raise RuntimeFailure(
                                409, "display listings refresh in progress"
                            ) from None
                        raise RuntimeFailure(
                            403
                            if exc.reason
                            in ("blocked", "expired", "exhausted", "closed")
                            or exc.status in (401, 403, 451)
                            else 503,
                            "display listings authority unavailable",
                        ) from None
                    session.check(request.generation)
                    runtime._require_display_live(
                        "live", (str(instrument.instrument_id),)
                    )
                    runtime._publish_live_catalog()
                    return {
                        "venue": "gemini",
                        "symbol": request.symbol,
                        "status": instrument.status,
                    }

    @app.post("/api/v1/replay")
    async def replay(request: ReplayAction):
        session = runtime.get(request.session_id)
        async with presentation_change(session):
            return await session.control(
                request.generation,
                request.action,
                request.count,
                request.speed,
                request.delivery_index,
            )

    @app.post("/api/v1/market-data")
    async def market_data(request: MarketDataRequest):
        snapshot = await runtime.market_data(request)
        return await runtime._catalog_work(JSONResponse, snapshot)

    @app.get("/api/v1/recordings")
    async def recordings():
        captures = runtime.captures
        if captures is None:
            raise HTTPException(status_code=503, detail="recording service unavailable")
        return captures.listing()

    @app.post("/api/v1/recordings/start")
    async def start_recording(request: RecordingStart):
        return await runtime.recording_action(request)

    @app.post("/api/v1/recordings/stop")
    async def stop_recording(request: RecordingStop):
        return await runtime.recording_action(request, stop=True)

    @app.get("/api/v1/history")
    async def history(
        session_id: str = Query(max_length=64),
        generation: str = Query(max_length=20, pattern=r"^[0-9]+$"),
        start_delivery: int = Query(default=0, ge=0, le=10**18),
        end_delivery: int = Query(default=10**18, ge=0, le=10**18),
        limit: int = Query(default=100, ge=1, le=1000),
    ):
        session = runtime.get(session_id)
        session.check(generation)
        async with session.activity(), session.lock:
            session.check(generation)
            return await session.work(
                session._history, start_delivery, end_delivery, limit
            )

    @app.post("/api/v1/costs")
    async def costs(request: CostRequest):
        session = runtime.get(request.session_id)
        session.check(request.generation)
        async with session.activity(), session.lock:
            session.check(request.generation)
            return await session.work(session._costs, request)

    @app.post("/api/v1/visualization")
    async def visualization(request: VisualizationRequest):
        session = runtime.get(request.session_id)
        session.check(request.generation)
        async with session.activity(), session.actions:
            async with session.lock:
                session.check(request.generation)
                snapshot = await session.work(session._visual_snapshot)
            result = await runtime._visual_work(
                snapshot.query, request, request.generation
            )
            async with session.lock:
                session.check(request.generation)
                return await session.work(
                    session._publish_visualization, snapshot, result
                )

    @app.post("/api/v1/candles")
    async def candles(request: CandleRequest):
        return await runtime.candles(request)

    @app.post("/api/v1/ladder")
    async def ladder(request: LadderRequest):
        session = runtime.get(request.session_id)
        session.check(request.generation)
        async with session.activity(), session.actions, session.lock:
            session.check(request.generation)
            return await session.work(session._ladder, request)

    @app.post("/api/v1/proposal-risk")
    async def proposal(request: ProposalRiskRequest):
        session = runtime.get(request.session_id)
        session.check(request.generation)
        async with session.activity(), session.actions, session.lock:
            session.check(request.generation)
            return await session.work(session._proposal_risk, request)

    @app.post("/api/v1/visualization/ack")
    async def visual_ack(request: VisualAck):
        session = runtime.get(request.session_id)
        session.check(request.generation)
        async with session.activity(), session.actions, session.lock:
            session.check(request.generation)
            return await session.work(session._visual_ack, request)

    async def consumer_action(request, method: str):
        session = runtime.get(request.session_id)
        session.check(request.generation)
        async with session.activity(), session.actions, session.lock:
            session.check(request.generation)
            return await session.work(getattr(session, method), request)

    @app.post("/api/v1/alerts/query")
    async def alerts_query(request: AlertQuery):
        return await consumer_action(request, "_alerts_query")

    @app.post("/api/v1/alerts/rules/put")
    async def alert_put(request: AlertRuleRequest):
        return await consumer_action(request, "_alert_put")

    @app.post("/api/v1/alerts/rules/remove")
    async def alert_remove(request: AlertRemoveRequest):
        return await consumer_action(request, "_alert_remove")

    @app.post("/api/v1/alerts/evidence")
    async def alert_evidence(request: AlertEvidenceRequest):
        return await consumer_action(request, "_alert_evidence")

    @app.post("/api/v1/context")
    async def context_query(request: ContextRequest):
        return await consumer_action(request, "_context_query")

    @app.post("/api/v1/positioning")
    async def positioning_query(request: PositioningRequest):
        return await consumer_action(request, "_positioning_query")

    @app.post("/api/v1/paper/query")
    async def paper_query(request: PaperQuery):
        return await consumer_action(request, "_paper_query")

    @app.post("/api/v1/paper/configure")
    async def paper_configure(request: PaperConfigureRequest):
        return await consumer_action(request, "_paper_configure")

    @app.post("/api/v1/paper/orders")
    async def paper_order(request: PaperOrderInput):
        return await consumer_action(request, "_paper_order")

    @app.post("/api/v1/paper/cancel")
    async def paper_cancel(request: PaperCancelRequest):
        return await consumer_action(request, "_paper_cancel")

    @app.post("/api/v1/paper/runs")
    async def paper_runs(request: PaperRunsRequest):
        return await runtime.paper_runs(request)

    @app.post("/api/v1/paper/archive")
    async def paper_archive(request: PaperRunRequest):
        return await consumer_action(request, "_paper_archive")

    @app.post("/api/v1/paper/resume")
    async def paper_resume(request: PaperRunRequest):
        session = runtime.get(request.session_id)
        session.check(request.generation)
        async with presentation_change(session):
            async with session.lock:
                session.check(request.generation)
                candidate = await session.work(session._paper_candidate, request)
                # The held lock excludes all pacer work. Joining it here keeps
                # the staged prefix fixed through the atomic owner cutover.
                was_playing = session.status == "playing"
                try:
                    await session.stop_play()
                    session.check(request.generation)
                    await session.work(session._resume_paper, candidate)
                except BaseException:
                    if (
                        was_playing
                        and not session.closed
                        and session.status == "playing"
                        and session.play_task is None
                    ):
                        session.play_task = asyncio.create_task(session._play())
                    raise
            return await session.frame()

    @app.post("/api/v1/journal/query")
    async def journal_query(request: JournalQuery):
        return await consumer_action(request, "_journal_query")

    @app.post("/api/v1/journal/put")
    async def journal_put(request: JournalPutRequest):
        return await consumer_action(request, "_journal_put")

    @app.post("/api/v1/research/query")
    async def research_query(request: ResearchQuery):
        session = runtime.get(request.session_id)
        session.check(request.generation)
        # Immutable research history uses the catalog worker, not the replay
        # owner. Hold lifecycle actions, but leave source delivery unblocked.
        async with session.activity(), session.actions:
            session.check(request.generation)
            result = await runtime._catalog_work(runtime._research_query, request)
            session.check(request.generation)
            return {
                **result,
                "session_id": session.id,
                "generation": str(session.generation),
            }

    @app.websocket("/api/v1/stream")
    async def stream(
        websocket: WebSocket,
        session_id: str = Query(max_length=64),
        presentation: Literal["references-v1"] | None = Query(default=None),
    ):
        try:
            session = runtime.get(session_id)
        except RuntimeFailure:
            await websocket.close(code=1008)
            return
        if presentation is not None and (display is None or session.mode != "live"):
            await websocket.close(code=1008)
            return
        if session.socket_attached:
            await websocket.close(code=1008)
            return
        session.socket_attached = True
        try:
            await websocket.accept()
        except BaseException:
            session.socket_attached = False
            await join_owned(asyncio.create_task(runtime.remove(session.id)))
            raise

        async def publish():
            while True:
                session.presentation_changed.clear()
                frame = await session.frame()
                if presentation is not None:
                    frame = pack_frame(frame)
                # One in-flight snapshot. Slow sockets cannot enqueue analytical
                # events or unbounded frames; a nonresponsive client is evicted.
                await asyncio.wait_for(websocket.send_json(frame), timeout=5)
                await asyncio.sleep(0.2)
                if (
                    frame["replay"] is not None
                    and frame["status"] in ("paused", "ended")
                    and frame["status"] == session.status
                    and "owner_busy" not in frame["health"]["reasons"]
                ):
                    # Unchanged replay has no advancing source clock. Keep a
                    # full liveness/telemetry heartbeat, never a synthetic ACK.
                    try:
                        async with asyncio.timeout(0.8):
                            await session.presentation_changed.wait()
                    except TimeoutError:
                        pass

        async def acknowledgements():
            while True:
                raw = await websocket.receive_text()
                if len(raw) > 4096:
                    await websocket.close(code=1009)
                    return
                ack = RenderAck.model_validate_json(raw)
                session.ack(ack.frame_id, ack.browser_receive_to_paint_ms)

        tasks = (
            asyncio.create_task(publish()),
            asyncio.create_task(acknowledgements()),
        )
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketDisconnect, RuntimeFailure, ValueError, TimeoutError):
            pass
        finally:

            async def cleanup():
                for task in tasks:
                    task.cancel()
                await join_owned(asyncio.gather(*tasks, return_exceptions=True))
                session.socket_attached = False
                await runtime.remove(session.id)
                try:
                    await websocket.close(code=1000)
                except (RuntimeError, WebSocketDisconnect):
                    pass

            await join_owned(asyncio.create_task(cleanup()))

    @app.get("/", include_in_schema=False)
    async def terminal():
        index = dist / "index.html"
        if not index.is_file():
            return JSONResponse(
                {
                    "detail": "Frontend not built; run the documented frontend build or Vite development server."
                },
                status_code=503,
            )
        if display is not None:
            return await asyncio.to_thread(display_document, index)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    if display is not None:
        app.add_api_route(
            "/index.html", terminal, methods=["GET", "HEAD"], include_in_schema=False
        )
        app.add_api_route("/", terminal, methods=["HEAD"], include_in_schema=False)

    # Display assets are served directly by the boundary, not the route table.
    # Ordinary serving keeps its complete production bundle unchanged.
    if display is None and dist.is_dir():
        app.mount(
            "/",
            StaticFiles(directory=dist, follow_symlink=False),
            name="frontend",
        )

    return app
