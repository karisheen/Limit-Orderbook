"""Authored packets and real native recording files, not market evidence."""

import asyncio
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import time

import pytest

from src.market_intelligence.catalog import Catalog
from src.market_intelligence.evidence import encode_packet
from src.market_intelligence.observed_view import observed_flow_lane
from src.market_intelligence.view_model import ViewRequest
from src.workstation.adapters.hyperliquid import HyperliquidAdapter
from src.workstation.events import (
    Gap,
    StreamId,
    SubscriptionKey,
    Trade,
    synthetic_envelope,
    synthetic_frame,
)
from src.workstation.instruments import synthetic_instrument
from src.workstation.recording import (
    Recorder,
    RecordingError,
    RecordingReader,
    StreamSpec,
)
from tools.pr8_recorded_flow import (
    RecordingAccessError,
    RecordingGrant,
    public_summary,
    read_recorded_flow,
)


START = 1_735_689_600_000_000_000
STEP = 60_000_000_000
KNOWN = START + 10 * STEP


def packets():
    result = []
    for venue in ("binance", "bybit"):
        for leg in ("spot", "perp"):
            message = (
                {
                    "e": "aggTrade",
                    "s": "BTCUSDT",
                    "a": 1,
                    "f": 1,
                    "l": 1,
                    "T": START // 1_000_000 + 1,
                    "p": "100",
                    "q": "1" if leg == "spot" else "2",
                    "m": leg == "perp",
                }
                if venue == "binance"
                else {
                    "topic": "publicTrade.BTCUSDT",
                    "data": [
                        {
                            "s": "BTCUSDT",
                            "i": "one",
                            "T": START // 1_000_000 + 1,
                            "p": "100",
                            "v": "1" if leg == "spot" else "2",
                            "S": "Buy" if leg == "spot" else "Sell",
                        }
                    ],
                }
            )
            result.append(
                dict(
                    kind="print",
                    valid_ns=START + 1_000_000,
                    known_ns=KNOWN,
                    key=f"{venue}-{leg}-print",
                    payload=dict(
                        venue=venue,
                        leg=leg,
                        representation="aggTrades" if venue == "binance" else "trades",
                        clock=f"controlled-{venue}",
                        received_ns=START + 2_000_000,
                        evidence="arrival_only",
                        message=message,
                    ),
                )
            )
            result.append(
                dict(
                    kind="flow_coverage",
                    valid_ns=START,
                    known_ns=KNOWN,
                    key=f"{venue}-{leg}-coverage",
                    payload=dict(
                        venue=venue,
                        leg=leg,
                        start_ns=START,
                        end_ns=START + STEP,
                        status="full",
                        procedure="authored-controlled-complete-interval",
                        clock=f"controlled-{venue}",
                        basis="event",
                    ),
                )
            )
    return result


def render(tmp_path, records, **changes):
    root = tmp_path / "catalog"
    root.mkdir(mode=0o700)
    catalog = Catalog(root)
    catalog.initialize()
    buffer, meta = encode_packet(
        "controlled-flow",
        records,
        source="controlled",
        evidence_class="controlled",
        rights_reference="authored-controlled-fixture",
        expires_ns=time.time_ns() + 3_600_000_000_000,
    )
    staged = tmp_path / "packet.parquet"
    staged.write_bytes(buffer.to_pybytes())
    with catalog.writer("controlled-evidence") as writer:
        fact = writer.put(staged, meta)
        bundle = writer.publish(
            {"evidence:controlled-flow": fact},
            dict(test_only=True, evidence_class="controlled"),
        )
    request = ViewRequest(
        known_ns=bundle.known_ns,
        start_ns=START,
        valid_ns=START + STEP,
        basis="observed",
        resolution="minute",
        limit=200,
    )
    request = replace(request, **changes)
    with catalog.pin(bundle.id, known_ns=bundle.known_ns, verify_all=False) as pinned:
        return observed_flow_lane(catalog, pinned, request, lambda: None)


def cells(result, scope):
    selected = next(item for item in result["rows"] if item["values"][0] == scope)
    return dict(zip(result["columns"], selected["values"], strict=True))


def test_real_packet_join_independent_receipt_clocks_and_comparable_event_bins(
    tmp_path,
):
    result = render(tmp_path, packets())
    combined = cells(result, "consolidated")
    assert result["status"] == "ready"
    assert (
        combined["observed_net_BTC"]
        == combined["full_net_BTC"]
        == combined["CVD_BTC"]
        == "-2"
    )
    assert combined["divergence"] == "2"
    assert combined["observed_net_USDT"] == "-200"
    assert "arrival_only" in combined["clock"]
    assert cells(result, "binance-spot")["CVD_BTC"] == "1"
    assert cells(result, "bybit-perp")["CVD_BTC"] == "-2"
    assert cells(result, "binance")["divergence"] == "2"
    assert combined["start_utc"].startswith("2025-01-01T00:00:00")
    assert {
        tile["value"]
        for tile in result["tiles"]
        if tile["series"] == "consolidated:divergence"
    } == {"2"}


def test_missing_leg_stays_fixed_partial_basket_not_survivor_total(tmp_path):
    records = [
        record for record in packets() if not record["key"].startswith("bybit-perp")
    ]
    result = render(tmp_path, records)
    combined = cells(result, "consolidated")
    assert result["status"] == "partial"
    assert combined["expected_members"] == "4"
    assert combined["observed_members"] == "3"
    assert combined["observed_net_BTC"] == "0"
    assert (
        combined["full_net_BTC"]
        is combined["CVD_BTC"]
        is combined["divergence"]
        is None
    )
    assert cells(result, "binance")["full_net_BTC"] == "-1"


@pytest.mark.parametrize(
    "field,value", [("clock", "another-receiver"), ("basis", "receive")]
)
def test_incompatible_coverage_cannot_certify_event_bins(tmp_path, field, value):
    records = packets()
    records[1]["payload"][field] = value
    result = render(tmp_path, records)
    assert cells(result, "binance-spot")["full_net_BTC"] is None
    assert cells(result, "consolidated")["divergence"] is None


def test_future_valid_suffix_does_not_change_current_observation(tmp_path):
    records = packets()
    future = deepcopy(records[0])
    future["key"] = "future-print"
    future["valid_ns"] = START + STEP
    future["payload"]["message"]["T"] = (START + STEP) // 1_000_000
    future["payload"]["message"]["a"] = 2
    future["payload"]["message"]["q"] = "999"
    future["payload"]["received_ns"] = START + STEP + 1
    result = render(tmp_path, records + [future])
    assert cells(result, "consolidated")["observed_net_BTC"] == "-2"


def test_generic_print_cannot_claim_native_delivery(tmp_path):
    records = packets()
    records[0]["payload"]["evidence"] = "native_delivery"
    with pytest.raises(ValueError):
        render(tmp_path, records)


def test_partial_edge_window_is_not_zero_filled(tmp_path):
    result = render(tmp_path, packets(), start_ns=START + 1)
    assert result["status"] == "unavailable"
    assert result["rows"] == []


def recording_fixture(tmp_path):
    instrument = synthetic_instrument(
        venue="hyperliquid", quote="USDC", api_family="info", native_symbol="BTC"
    )
    key = SubscriptionKey.for_instrument(instrument, depth=20)
    reducer = HyperliquidAdapter().new_reducer(instrument, key)
    spec = StreamSpec(
        StreamId("synthetic-stream"),
        instrument,
        key,
        reducer.adapter_revision,
        reducer.config_hash,
    )
    recorder = Recorder(
        tmp_path / "recordings",
        session_id="synthetic-session",
        clock_id="synthetic-clock",
        streams=(spec,),
        provenance="authored controlled bridge fixture",
        license="CC0-1.0",
    )
    raw = synthetic_frame(b'{"controlled":true}')
    first = synthetic_envelope(
        instrument,
        Trade("one", "one", Decimal("100"), Decimal("1"), taker_side="buy"),
        key=key,
        raw_ref=raw.ref(),
        exchange_event_wall_ns=200,
    )
    second = replace(
        first,
        event_index=1,
        exchange_event_wall_ns=100,
        payload=Trade("two", "two", Decimal("101"), Decimal("2"), taker_side="sell"),
    )
    history = replace(
        first,
        event_index=2,
        payload=Trade(
            "old",
            "old",
            Decimal("99"),
            Decimal("500"),
            taker_side="buy",
            is_subscription_history=True,
        ),
    )
    recorder.append_raw(raw)
    recorder.append_events((first, second, history))
    gap = synthetic_envelope(
        instrument, Gap("controlled-source-gap"), key=key, ordinal=2
    )
    recorder.append_events((gap,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    path = recorder.path
    grant = RecordingGrant(
        path,
        sha256((path / "manifest.json").read_bytes()).hexdigest(),
        frozenset(("read", "publish_summary")),
        "authored-controlled-fixture",
        "private_local_research",
        time.time_ns() + 3_600_000_000_000,
        1,
        2,
        16 * 1024**2,
        20,
        30,
        "controlled",
        True,
    )
    return path, grant, (first, second, history)


def test_verified_recording_preserves_full_order_frontier_gaps_and_quote(tmp_path):
    path, grant, events = recording_fixture(tmp_path)
    before = {
        item.relative_to(path): (item.stat().st_size, item.stat().st_mtime_ns)
        for item in path.rglob("*")
        if item.is_file()
    }
    snapshot = read_recorded_flow(grant)
    assert snapshot.transactions[0].events == events
    assert [
        event.exchange_event_wall_ns for event in snapshot.transactions[0].events[:2]
    ] == [200, 100]
    assert [batch.delivery_index for batch in snapshot.transactions] == [1, 2]
    assert len(snapshot.gaps) == 1
    assert snapshot.known_ns is None
    summary = public_summary(snapshot, grant)
    assert summary["known_ns"] is None
    assert summary["utc_asof"] == "unavailable"
    assert summary["analytics_admission"] == "not_recorded"
    assert summary["evidence_class"] == "controlled"
    assert summary["rows"][0]["quote"] == "USDC"
    assert summary["rows"][0]["observed_base"]["known_net"] == "-1"
    assert summary["rows"][0]["observed_quote"]["known_net"] == "-102"
    assert summary["excluded_history_or_unsupported"] == "1"
    after = {
        item.relative_to(path): (item.stat().st_size, item.stat().st_mtime_ns)
        for item in path.rglob("*")
        if item.is_file()
    }
    assert after == before
    prefix = read_recorded_flow(replace(grant, last_delivery=1))
    assert prefix.transactions[0].events == events
    assert prefix.gaps == ()
    with pytest.raises(RecordingAccessError, match="UTC"):
        read_recorded_flow(grant, domain="utc")


def test_recording_rights_privacy_resource_and_future_frontier_denials(tmp_path):
    _, grant, _ = recording_fixture(tmp_path)
    with pytest.raises(RecordingAccessError, match="expired"):
        read_recorded_flow(replace(grant, expires_ns=1))
    with pytest.raises(RecordingAccessError, match="byte budget"):
        read_recorded_flow(replace(grant, max_bytes=1))
    with pytest.raises(RecordingAccessError, match="not completed"):
        read_recorded_flow(replace(grant, last_delivery=3))
    with pytest.raises(RecordingAccessError, match="market evidence"):
        read_recorded_flow(replace(grant, evidence_class="market"))
    snapshot = read_recorded_flow(grant)
    with pytest.raises(RecordingAccessError, match="privacy"):
        public_summary(snapshot, replace(grant, public_summary=False))
    with pytest.raises(RecordingAccessError, match="absent"):
        public_summary(snapshot, replace(grant, operations=frozenset(("read",))))


def test_corrupted_recording_never_yields_verified_deliveries(tmp_path):
    path, grant, _ = recording_fixture(tmp_path)
    with RecordingReader(path, verify=True, allow_incomplete=False) as reader:
        part = path / next(
            item.path for item in reader.manifest.files if item.kind == "normalized"
        )
    with part.open("r+b") as handle:
        handle.write(b"bad!")
    with pytest.raises(RecordingError):
        read_recorded_flow(grant)


def test_future_knowledge_cannot_conflict_with_admitted_prints(tmp_path):
    records = packets()
    future = deepcopy(records[0])
    future["key"] = "future-knowledge-conflict"
    future["known_ns"] = time.time_ns() + 60_000_000_000
    future["payload"]["message"]["q"] = "999"
    # A later contradictory receipt is not a revision of the immutable first one.
    future["payload"]["received_ns"] = future["known_ns"] - 1
    result = render(tmp_path, records + [future])
    assert cells(result, "consolidated")["full_net_BTC"] == "-2"
    assert cells(result, "consolidated")["CVD_BTC"] == "-2"


def test_batched_bybit_prints_obey_child_event_cut(tmp_path):
    records = packets()
    message = records[4]["payload"]["message"]
    future = dict(
        message["data"][0], i="future-child", T=(START + STEP) // 1_000_000, v="999"
    )
    message["data"].append(future)
    result = render(tmp_path, records)
    assert cells(result, "bybit-spot")["observed_net_BTC"] == "1"
    assert cells(result, "consolidated")["full_net_BTC"] == "-2"


def test_first_page_contains_all_fixed_populations_including_missing_leg(tmp_path):
    records = [
        record for record in packets() if not record["key"].startswith("bybit-perp")
    ]
    # More than one bin ensures a group-major page would conceal missing scopes.
    for record in records:
        if record["kind"] == "flow_coverage":
            record["payload"]["end_ns"] = START + 2 * STEP
    result = render(tmp_path, records, valid_ns=START + 2 * STEP, limit=9)
    assert cells(result, "bybit-perp")["observed_net_BTC"] is None
    assert cells(result, "consolidated")["full_net_BTC"] is None
    assert {item["values"][1] for item in result["rows"]} == {str(START)}
    assert result["omitted"] == 9


@pytest.mark.parametrize(
    "change",
    (
        lambda snapshot: replace(snapshot, receipt_clock=""),
        lambda snapshot: replace(snapshot, receipt_clock="0" * 64),
        lambda snapshot: replace(snapshot, scope=""),
        lambda snapshot: replace(snapshot, domain="utc"),
        lambda snapshot: replace(snapshot, transactions=snapshot.transactions[:-1]),
        lambda snapshot: replace(
            snapshot, transactions=tuple(reversed(snapshot.transactions))
        ),
        lambda snapshot: replace(
            snapshot,
            transactions=(
                replace(snapshot.transactions[0], events=()),
                snapshot.transactions[1],
            ),
        ),
    ),
    ids=(
        "missing-clock",
        "wrong-clock",
        "missing-scope",
        "wrong-domain",
        "missing-delivery",
        "reordered-deliveries",
        "empty-transaction",
    ),
)
def test_native_summary_refuses_missing_delivery_or_clock_evidence(tmp_path, change):
    _, grant, _ = recording_fixture(tmp_path)
    snapshot = read_recorded_flow(grant)
    with pytest.raises(RecordingAccessError):
        public_summary(change(snapshot), grant)
