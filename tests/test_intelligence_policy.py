"""Controlled, offline policy tests; none of these fixtures grants real access."""

from collections import namedtuple
from dataclasses import FrozenInstanceError
from datetime import date
import json

import httpx
import pytest

from src.market_intelligence import policy


Usage = namedtuple("Usage", "total used free")
NOW = 1_735_689_600_000_000_000  # 2025-01-01 UTC


@pytest.fixture
def clock(monkeypatch):
    state = {"wall": NOW, "mono": 0}
    monkeypatch.setattr(policy.time, "time_ns", lambda: state["wall"])
    monkeypatch.setattr(policy.time, "monotonic_ns", lambda: state["mono"])
    return state


@pytest.fixture
def space(monkeypatch):
    state = {"total": 1000, "free": 1000}
    monkeypatch.setattr(
        policy.shutil,
        "disk_usage",
        lambda path: Usage(
            state["total"], state["total"] - state["free"], state["free"]
        ),
    )
    return state


def grant(root, **changes):
    values = dict(
        id="controlled-grant",
        source=policy.BINANCE_ARCHIVE,
        operations=frozenset({"archive", "checksum"}),
        population="BTCUSDT",
        start_date=date(2025, 1, 1),
        end_date=date(2025, 2, 1),
        destination_root=root,
        expires_at_ns=NOW + 60_000_000_000,
        max_requests=4,
        max_bytes=80,
        max_request_bytes=20,
        max_seconds=10,
        max_partition_bytes=20,
        max_staging_bytes=40,
        rights_reference="controlled test evidence only",
        status="granted",
        archive_legs=frozenset({"spot", "um"}),
        archive_products=frozenset({"aggTrades", "trades", "1m"}),
    )
    values.update(changes)
    return policy.Grant(**values)


def begin(authority, root, **changes):
    values = dict(
        leg="spot",
        product="aggTrades",
        period="2025-01-01",
        destination=root / "input.zip",
        staging_bytes=20,
        partition_bytes=20,
    )
    values.update(changes)
    return authority.begin_archive("controlled-grant", **values)


def installed(root, **changes):
    authority = policy.Policy()
    authority.install(grant(root, **changes))
    return authority


def test_reserve_inclusive_exact_integer_ceiling(tmp_path, space):
    space.update(total=1001, free=211)
    policy.admit_space(tmp_path, 10, 5)
    space["free"] = 210
    with pytest.raises(policy.ResourceLimit, match="reserve=201"):
        policy.admit_space(tmp_path, 10, 5)


def test_reserve_uses_partition_peak_without_float_rounding(tmp_path, space):
    space.update(total=2**60 + 1, free=(2**60 + 5) // 5 + 9)
    policy.admit_space(tmp_path, 9, 1)
    space.update(total=1000, free=610)
    policy.admit_space(tmp_path, 10, 300)
    space["free"] -= 1
    with pytest.raises(policy.ResourceLimit, match="reserve=600"):
        policy.admit_space(tmp_path, 10, 300)


@pytest.mark.parametrize("value", [-1, True, 1.0])
def test_reserve_rejects_invalid_byte_counts(tmp_path, value):
    with pytest.raises(ValueError):
        policy.admit_space(tmp_path, value, 0)


def test_preexisting_reserve_deficit_denies_materialization(tmp_path, space):
    # Authored capacity units: the one-fifth reserve already exceeds free space.
    space.update(total=750, free=149)
    with pytest.raises(policy.ResourceLimit, match="reserve=150"):
        policy.admit_space(tmp_path, 3, 2)


def test_unknown_denied_expired_and_resource_limit_are_distinct(tmp_path, clock, space):
    with pytest.raises(policy.UnknownPermission) as unknown:
        begin(policy.Policy(), tmp_path)
    denied = installed(tmp_path, status="denied")
    with pytest.raises(policy.PermissionDenied) as no:
        begin(denied, tmp_path)
    expired = installed(tmp_path, expires_at_ns=NOW)
    with pytest.raises(policy.PermissionExpired) as old:
        begin(expired, tmp_path)
    space["free"] = 0
    with pytest.raises(policy.ResourceLimit) as full:
        begin(installed(tmp_path), tmp_path)
    assert [e.value.code for e in (unknown, no, old, full)] == [
        "unknown",
        "denied",
        "expired",
        "resource_limit",
    ]


def test_unknown_default_and_missing_external_evidence(tmp_path, clock, space):
    with pytest.raises(policy.UnknownPermission):
        begin(installed(tmp_path, status="unknown"), tmp_path)
    with pytest.raises(policy.UnknownPermission):
        grant(tmp_path, rights_reference="")


@pytest.mark.parametrize(
    "changes",
    [
        {"purpose": "production"},
        {"source": "binance_live"},
        {"population": "ETHUSDT"},
        {"operations": frozenset({"live"})},
        {"archive_legs": frozenset()},
        {"archive_products": frozenset({"depth"})},
    ],
)
def test_grant_is_source_population_purpose_specific(tmp_path, changes):
    with pytest.raises(policy.PermissionDenied):
        grant(tmp_path, **changes)


def test_month_requires_entire_half_open_date_scope(tmp_path, clock, space):
    authority = installed(tmp_path, end_date=date(2025, 1, 31))
    with pytest.raises(policy.PermissionDenied, match="date scope"):
        begin(authority, tmp_path, period="2025-01")
    with begin(authority, tmp_path, period="2025-01-30") as permit:
        permit.finish()
    with pytest.raises(policy.PermissionDenied, match="date scope"):
        begin(authority, tmp_path, period="2025-01-31")


def test_archive_exact_routes_and_unscoped_operations(tmp_path, clock, space):
    authority = installed(tmp_path)
    with begin(authority, tmp_path, leg="um", product="1m", period="2025-01") as permit:
        assert permit.plan.url == (
            "https://data.binance.vision/data/futures/um/monthly/klines/"
            "BTCUSDT/1m/BTCUSDT-1m-2025-01.zip"
        )
        with pytest.raises(FrozenInstanceError):
            permit.plan.url = "https://other.invalid"
        with pytest.raises(AttributeError):
            permit.plan = policy.RequestPlan("GET", "https://other.invalid")
    restricted = installed(
        tmp_path, archive_legs=frozenset({"spot"}), operations=frozenset({"archive"})
    )
    with pytest.raises(policy.PermissionDenied):
        begin(restricted, tmp_path, leg="um")
    with pytest.raises(policy.PermissionDenied):
        begin(restricted, tmp_path, checksum=True)


@pytest.mark.parametrize(
    "period",
    [
        "https://evil.invalid/file",
        "2025-01-01?x=1",
        "../2025-01-01",
        "2025-02-30",
        "2025-1-01",
        "2025-01-01#fragment",
    ],
)
def test_requester_cannot_supply_a_url_or_escape_archive_route(
    tmp_path, clock, space, period
):
    with pytest.raises(policy.PermissionDenied):
        begin(installed(tmp_path), tmp_path, period=period)


def test_partition_and_concurrent_staging_caps(tmp_path, clock, space):
    authority = installed(tmp_path, max_staging_bytes=30)
    with pytest.raises(policy.ResourceLimit, match="partition"):
        begin(authority, tmp_path, partition_bytes=21)
    with begin(authority, tmp_path) as first:
        with pytest.raises(policy.ResourceLimit, match="staging"):
            begin(authority, tmp_path, destination=tmp_path / "second.zip")
        first.consume(20)
        first.finish()
    # Closing releases staging, but not charged bytes/requests.
    with begin(authority, tmp_path) as second:
        second.consume(20)
        second.finish()


def test_pending_grants_share_actual_filesystem_reserve(tmp_path, clock, space):
    authority = installed(tmp_path)
    authority.install(grant(tmp_path, id="other"))
    space["free"] = 239
    with begin(authority, tmp_path):
        with pytest.raises(policy.ResourceLimit, match="peak=40"):
            authority.begin_archive(
                "other",
                leg="spot",
                product="trades",
                period="2025-01-01",
                destination=tmp_path / "other.zip",
                staging_bytes=20,
                partition_bytes=20,
            )


def test_path_escape_and_symlink_change_are_denied(tmp_path, clock, space):
    root = tmp_path / "private"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    authority = installed(root)
    for path in (
        outside / "out.zip",
        root / ".." / "out.zip",
        root,
        policy.Path("relative"),
    ):
        with pytest.raises(policy.PermissionDenied):
            begin(authority, root, destination=path)
    sub = root / "stage"
    sub.mkdir()
    with begin(authority, root, destination=sub / "out.zip") as permit:
        sub.rmdir()
        sub.symlink_to(outside, target_is_directory=True)
        with pytest.raises(policy.PermissionDenied, match="escapes"):
            permit.consume(1)


def test_permission_expiry_rechecked_mid_operation_and_before_finish(
    tmp_path, clock, space
):
    authority = installed(tmp_path)
    with begin(authority, tmp_path) as permit:
        permit.consume(1)
        clock["wall"] = NOW + 60_000_000_000
        with pytest.raises(policy.PermissionExpired):
            permit.consume(0)
        with pytest.raises(policy.PermissionExpired):
            permit.finish()


def test_revocation_prevents_remaining_bytes_and_grant_reset(tmp_path, clock, space):
    authority = installed(tmp_path)
    with begin(authority, tmp_path) as permit:
        permit.consume(1)
        authority.revoke("controlled-grant")
        with pytest.raises(policy.PermissionDenied, match="revoked"):
            permit.consume(1)
        with pytest.raises(policy.PermissionDenied):
            permit.finish()
    with pytest.raises(policy.PermissionDenied, match="reset"):
        authority.install(grant(tmp_path))


def test_deadline_is_monotonic_and_inclusive(tmp_path, clock, space):
    with begin(installed(tmp_path), tmp_path) as permit:
        clock["wall"] -= 1_000_000_000
        clock["mono"] = 10_000_000_000
        with pytest.raises(policy.ResourceLimit, match="deadline"):
            permit.consume(1)


def test_actual_free_space_rechecked_before_retaining_chunk(tmp_path, clock, space):
    with begin(installed(tmp_path), tmp_path) as permit:
        space["free"] = 219
        with pytest.raises(policy.ResourceLimit, match="disk reserve"):
            permit.consume(1)


def test_attempts_bytes_and_overflow_are_not_refunded(tmp_path, clock, space):
    authority = installed(tmp_path, max_requests=2, max_bytes=20)
    with begin(authority, tmp_path) as first:
        first.consume(10)
    with begin(authority, tmp_path) as second:
        with pytest.raises(policy.ResourceLimit, match="byte cap"):
            second.consume(11)
        with pytest.raises(policy.PermissionDenied, match="closed"):
            second.consume(0)
    with pytest.raises(policy.ResourceLimit):
        begin(authority, tmp_path)


def hlp_grant(root, **changes):
    return grant(
        root,
        source=policy.HYPERLIQUID_HLP,
        population=policy.HLP_POPULATION,
        operations=frozenset({"hlp_state", "hlp_context"}),
        archive_legs=frozenset(),
        archive_products=frozenset(),
        **changes,
    )


def test_hlp_requires_separate_grant_and_exact_public_parent(tmp_path, clock, space):
    authority = installed(tmp_path)
    arguments = dict(
        operation="hlp_state",
        observation_date=date(2025, 1, 1),
        destination=tmp_path / "private-response",
        staging_bytes=20,
        partition_bytes=20,
    )
    with pytest.raises(policy.PermissionDenied, match="source/population"):
        authority.begin_hlp("controlled-grant", **arguments)
    authority = policy.Policy()
    authority.install(hlp_grant(tmp_path))
    for operation in ("hlp_state", "hlp_context"):
        arguments["operation"] = operation
        with authority.begin_hlp("controlled-grant", **arguments) as permit:
            assert permit.plan.url == "https://api.hyperliquid.xyz/info"
            body = json.loads(permit.plan.body)
            if operation == "hlp_state":
                assert body == {
                    "type": "clearinghouseState",
                    "user": policy.HLP_ADDRESS,
                    "dex": "",
                }
            else:
                assert body == {"type": "metaAndAssetCtxs", "dex": ""}
    with pytest.raises(policy.ResourceLimit, match="two requests"):
        authority.begin_hlp("controlled-grant", **arguments)
    with pytest.raises(policy.PermissionDenied, match="current UTC date"):
        authority.begin_hlp(
            "controlled-grant",
            **{
                **arguments,
                "observation_date": date(2024, 12, 31),
            },
        )


def mock_http(monkeypatch, handler):
    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: client_type(transport=httpx.MockTransport(handler), **kwargs),
    )


@pytest.mark.asyncio
async def test_redirect_does_not_follow_or_publish_bytes(
    tmp_path, clock, space, monkeypatch
):
    requests = []

    def respond(request):
        requests.append(str(request.url))
        return httpx.Response(
            302, headers={"Location": "https://other.invalid/private"}
        )

    mock_http(monkeypatch, respond)
    with begin(installed(tmp_path), tmp_path) as permit:
        with pytest.raises(policy.PermissionDenied, match="HTTP 302"):
            [chunk async for chunk in permit.aiter_bytes()]
    assert requests == [
        "https://data.binance.vision/data/spot/daily/aggTrades/"
        "BTCUSDT/BTCUSDT-aggTrades-2025-01-01.zip",
    ]


@pytest.mark.asyncio
async def test_transport_checks_expiry_before_exposing_response(
    tmp_path, clock, space, monkeypatch
):
    def respond(request):
        clock["wall"] = NOW + 60_000_000_000
        return httpx.Response(200, content=b"private")

    mock_http(monkeypatch, respond)
    with begin(installed(tmp_path), tmp_path) as permit:
        with pytest.raises(policy.PermissionExpired):
            [chunk async for chunk in permit.aiter_bytes()]


@pytest.mark.asyncio
async def test_transport_never_exposes_over_budget_chunk(
    tmp_path, clock, space, monkeypatch
):
    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"first"
            yield b"too much"

    mock_http(monkeypatch, lambda request: httpx.Response(200, stream=Body()))
    with begin(installed(tmp_path, max_request_bytes=5), tmp_path) as permit:
        chunks = permit.aiter_bytes()
        assert await anext(chunks) == b"first"
        with pytest.raises(policy.ResourceLimit):
            await anext(chunks)


def test_root_replacement_revokes_destination_identity(tmp_path, clock, space):
    root = tmp_path / "private"
    root.mkdir()
    authority = installed(root)
    with begin(authority, root) as permit:
        root.rename(tmp_path / "original")
        root.mkdir()
        with pytest.raises(policy.PermissionDenied, match="root has changed"):
            permit.consume(1)


def test_hlp_one_mib_cap_cannot_be_enlarged_by_grant(tmp_path, clock, space):
    space.update(total=100_000_000, free=100_000_000)
    authority = policy.Policy()
    authority.install(
        hlp_grant(
            tmp_path,
            max_bytes=4 << 20,
            max_request_bytes=2 << 20,
            max_partition_bytes=2 << 20,
            max_staging_bytes=2 << 20,
        )
    )
    with authority.begin_hlp(
        "controlled-grant",
        operation="hlp_state",
        observation_date=date(2025, 1, 1),
        destination=tmp_path / "response",
        staging_bytes=2 << 20,
        partition_bytes=2 << 20,
    ) as permit:
        permit.consume(1 << 20)
        with pytest.raises(policy.ResourceLimit, match="byte cap"):
            permit.consume(1)


@pytest.mark.asyncio
async def test_stalled_headers_obey_total_deadline(tmp_path, clock, space, monkeypatch):
    import asyncio

    async def respond(request):
        await asyncio.Event().wait()

    mock_http(monkeypatch, respond)
    with begin(installed(tmp_path), tmp_path) as permit:
        # Model the final instant of the absolute deadline without a timed sleep.
        monkeypatch.setattr(permit, "remaining_seconds", lambda: 0)
        with pytest.raises(policy.ResourceLimit, match="network deadline"):
            [chunk async for chunk in permit.aiter_bytes()]


@pytest.mark.asyncio
async def test_environment_proxy_and_credentials_cannot_reach_request(
    tmp_path,
    clock,
    space,
    monkeypatch,
):
    requests = []

    class Transport(httpx.AsyncBaseTransport):
        def __init__(self, **kwargs):
            self.proxy = kwargs.get("proxy")

        async def handle_async_request(self, request):
            if self.proxy is not None:
                raise AssertionError(
                    "private request was sent through an environment proxy"
                )
            requests.append(request)
            return httpx.Response(200, stream=Body())

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"safe"

    monkeypatch.setenv("HTTPS_PROXY", "http://user:secret@proxy.invalid:8080")
    monkeypatch.setenv("ALL_PROXY", "http://user:secret@proxy.invalid:8080")
    monkeypatch.setattr(httpx, "AsyncHTTPTransport", Transport)
    # The client's constructor resolves this transport in its own module.
    monkeypatch.setattr(httpx._client, "AsyncHTTPTransport", Transport)
    with begin(installed(tmp_path), tmp_path) as permit:
        assert [chunk async for chunk in permit.aiter_bytes()] == [b"safe"]
    assert len(requests) == 1
    assert "authorization" not in requests[0].headers
    assert "proxy-authorization" not in requests[0].headers
    assert "cookie" not in requests[0].headers


def test_clock_rollback_cannot_extend_original_permission_expiry(
    tmp_path, clock, space
):
    with begin(
        installed(tmp_path, expires_at_ns=NOW + 1_000_000_000), tmp_path
    ) as permit:
        clock["wall"] = NOW - 10_000_000_000
        clock["mono"] = 1_000_000_000
        with pytest.raises(policy.PermissionExpired):
            permit.consume(1)


def test_permission_rechecked_after_filesystem_admission(
    tmp_path, clock, space, monkeypatch
):
    authority = installed(tmp_path)
    original = policy.admit_space

    def revoke_during_admission(*args):
        original(*args)
        authority.revoke("controlled-grant")

    monkeypatch.setattr(policy, "admit_space", revoke_during_admission)
    with pytest.raises(policy.PermissionDenied, match="revoked"):
        begin(authority, tmp_path)


def test_hlp_operation_cannot_cross_its_observation_date(tmp_path, clock, space):
    day = 86_400_000_000_000
    clock["wall"] = NOW + day - 1_000_000_000
    authority = policy.Policy()
    authority.install(hlp_grant(tmp_path, expires_at_ns=NOW + 2 * day))
    with authority.begin_hlp(
        "controlled-grant",
        operation="hlp_state",
        observation_date=date(2025, 1, 1),
        destination=tmp_path / "response",
        staging_bytes=20,
        partition_bytes=20,
    ) as permit:
        clock["wall"] = NOW + day
        with pytest.raises(policy.PermissionExpired):
            permit.consume(1)
