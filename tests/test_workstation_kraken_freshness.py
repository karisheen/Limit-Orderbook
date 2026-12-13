"""Authored native Kraken frames only; no captured or live provider evidence."""

import zlib

import pytest

from src.workstation.adapters.base import wrap_decoded
from src.workstation.adapters.kraken import KrakenAdapter
from src.workstation.events import Control, SegmentId, SubscriptionKey, synthetic_frame
from src.workstation.instruments import synthetic_instrument
from src.workstation.quality import ClockReading, evaluate


_CONTROLS = (
    b'{"channel":"heartbeat"}',
    b'{"method":"pong","req_id":1}',
    b'{"channel":"status","type":"update","data":[{"system":"online"}]}',
)


def _checksum():
    # Independent native top-ten CRC: asks ascending, then bids descending,
    # with the authored price and quantity decimal zeros retained.
    wire = "".join(f"{price}002000" for price in range(101, 111))
    wire += "".join(f"{price}001000" for price in range(99, 89, -1))
    return zlib.crc32(wire.encode("ascii")) & 0xFFFFFFFF


def _book_message(kind, *, corrupt=False):
    def levels(prices, quantity):
        return ",".join(
            f'{{"price":{price}.00,"qty":{quantity}.000}}' for price in prices
        )

    bids = levels(range(99, 74, -1) if kind == "snapshot" else (99,), 1)
    asks = levels(range(101, 126), 2) if kind == "snapshot" else ""
    checksum = _checksum() ^ int(corrupt)
    return (
        f'{{"channel":"book","type":"{kind}","data":[{{"symbol":"BTC/USD",'
        f'"bids":[{bids}],"asks":[{asks}],"checksum":{checksum}}}]}}'
    ).encode("ascii")


def _setup():
    adapter = KrakenAdapter()
    instrument = synthetic_instrument(
        venue="kraken", api_family="spot-v2", native_symbol="BTC/USD"
    )
    key = SubscriptionKey.for_instrument(instrument, depth=25)
    return adapter, instrument, key, adapter.new_reducer(instrument, key)


def _apply(adapter, instrument, key, reducer, payload, ordinal, mono_ns):
    frame = synthetic_frame(
        payload,
        ordinal=ordinal,
        mono_ns=mono_ns,
        transport="ws",
        endpoint_id=adapter.websocket_url,
    )
    decoded = adapter.decode(frame, instrument, key)
    assert decoded.error is None, decoded.error
    events = wrap_decoded(
        frame, instrument, key, decoded, SegmentId("initial"), "ws_delta"
    )
    return reducer.apply(events)


@pytest.mark.parametrize("restore", [False, True])
def test_transport_controls_never_extend_checked_book_freshness(restore):
    adapter, instrument, key, reducer = _setup()
    snapshot = _apply(
        adapter, instrument, key, reducer, _book_message("snapshot"), 1, 1_000_000_000
    )
    original = snapshot.book
    assert snapshot.recovery is None
    assert original is not None
    assert len(original.bids) == len(original.asks) == 25
    assert snapshot.events[0].checksum.result == "match"
    assert snapshot.events[0].checksum.calculated == str(_checksum())
    assert original.quality.integrity == "valid"
    assert original.quality.last_healthy_observation_mono_ns == 1_000_000_000
    assert evaluate(
        original,
        instrument,
        "comparison",
        ClockReading("synthetic-clock", 1_000_000_000),
    ).eligible

    ordinal = 1
    for times in (
        (2_000_000_000, 3_000_000_000, 4_000_000_000),
        (6_000_000_001, 7_000_000_000, 8_000_000_000),
    ):
        for payload, now in zip(_CONTROLS, times, strict=True):
            ordinal += 1
            result = _apply(adapter, instrument, key, reducer, payload, ordinal, now)
            book = result.book
            assert result.recovery is None and not result.changed
            assert tuple(event.payload for event in result.events) == (
                Control("heartbeat"),
            )
            assert book is not None
            assert book.bids is original.bids and book.asks is original.asks
            assert book.asof == original.asof and book.revision == original.revision
            assert book.quality.transport_alive
            assert book.quality.last_transport_mono_ns == now
            assert book.quality.last_book_observation_mono_ns == 1_000_000_000
            assert book.quality.last_book_change_mono_ns == 1_000_000_000
            assert book.quality.last_healthy_observation_mono_ns == 1_000_000_000
            assert book.quality.continuous_since_ordinal == 1
            assert book.quality.integrity == "valid"
            assert reducer.sequence is None
            for purpose in ("comparison", "depth_walk", "event_ofi", "paper_fill"):
                eligibility = evaluate(
                    book, instrument, purpose, ClockReading("synthetic-clock", now)
                )
                expected = () if now <= 6_000_000_000 else ("stale",)
                assert eligibility.reasons == expected

        if times[0] == 2_000_000_000:
            assert evaluate(
                reducer.book,
                instrument,
                "comparison",
                ClockReading("synthetic-clock", 6_000_000_000),
            ).eligible
        if restore and times[0] == 2_000_000_000:
            checkpoint = reducer.checkpoint()
            reducer = adapter.new_reducer(instrument, key)
            reducer.restore(checkpoint)
            assert reducer.book == checkpoint.book
            # Restore owns independent level tuples; subsequent controls still
            # reuse them rather than rebuilding or advancing the checked book.
            original = reducer.book

    refreshed = _apply(
        adapter,
        instrument,
        key,
        reducer,
        _book_message("update"),
        ordinal + 1,
        9_000_000_000,
    )
    assert refreshed.recovery is None and not refreshed.changed
    assert refreshed.events[0].checksum.result == "match"
    assert refreshed.events[0].checksum.calculated == str(_checksum())
    assert refreshed.book.revision == original.revision + 1
    assert refreshed.book.quality.last_book_observation_mono_ns == 9_000_000_000
    assert refreshed.book.quality.last_healthy_observation_mono_ns == 9_000_000_000
    assert refreshed.book.quality.last_book_change_mono_ns == 1_000_000_000
    assert original.quality.last_healthy_observation_mono_ns == 1_000_000_000
    for purpose in ("comparison", "depth_walk", "event_ofi", "paper_fill"):
        assert evaluate(
            refreshed.book,
            instrument,
            purpose,
            ClockReading("synthetic-clock", 9_000_000_000),
        ).eligible


def test_transport_controls_cannot_repair_failed_native_crc():
    adapter, instrument, key, reducer = _setup()
    _apply(
        adapter, instrument, key, reducer, _book_message("snapshot"), 1, 1_000_000_000
    )
    failed = _apply(
        adapter,
        instrument,
        key,
        reducer,
        _book_message("update", corrupt=True),
        2,
        6_000_000_001,
    )
    assert failed.recovery.reason == "checksum_mismatch"
    assert not reducer.synchronized
    assert reducer.quality.last_healthy_observation_mono_ns == 1_000_000_000
    for ordinal, payload in enumerate(_CONTROLS, start=3):
        now = ordinal * 3_000_000_000
        result = _apply(adapter, instrument, key, reducer, payload, ordinal, now)
        assert result.book is None
        assert not reducer.synchronized
        assert reducer.quality.transport_alive
        assert reducer.quality.last_transport_mono_ns == now
        assert reducer.quality.last_healthy_observation_mono_ns == 1_000_000_000
        assert reducer.quality.integrity == "invalid"
