"""Offline synthetic population contracts through strict native read and replay."""

import asyncio
from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
import json
import stat

import pytest

from src.workstation.demo import demo_source
from src.workstation.events import BookUpdate, Control, Gap, Trade
from src.workstation.recording import RecordingReader
from src.workstation.replay import ReplaySession
from tools import pr3_native_population as canonical
from tools import pr91_native_population as depth


@pytest.fixture(scope="module")
def population(tmp_path_factory):
    parent = tmp_path_factory.mktemp("native-depth-private")
    parent.chmod(0o700)
    root = parent / "recordings"
    output = StringIO()
    with redirect_stdout(output):
        asyncio.run(depth.generate(root))
    receipt = json.loads((root / "population.json").read_text())
    return root, receipt, output.getvalue()


def test_strict_capture_retains_metadata_cut_privacy_and_bounds(population):
    root, receipt, output = population
    assert depth.SESSION not in output
    assert receipt["source_identity"] not in output
    assert str(root) not in output
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE((root / "population.json").stat().st_mode) & 0o077 == 0
    assert receipt["session_id"] == "pr91-native-depth-v1"
    assert receipt["cuts"]["end-tick-276"]["delivery"] == "1672"
    assert receipt["last_tick"] == "288"
    assert receipt["step_ns"] == "5000000000"
    source = demo_source()
    with RecordingReader(root / depth.SESSION) as reader:
        manifest = reader.manifest
        assert manifest.complete
        assert manifest.batch_count == 1744
        assert manifest.raw_count == 1730
        assert "TEST ONLY" in manifest.provenance
        assert "not market history" in manifest.provenance
        assert dict(manifest.config)["fixture_sha256"] == source.fixture_hash
        assert dict(manifest.config)["fixture_use"] == "metadata_only"
        assert {
            (spec.instrument.instrument_id, spec.key.channel)
            for spec in manifest.streams
        } == {
            (canonical.COINBASE, "book"),
            (canonical.COINBASE, "trades"),
            (canonical.HYPERLIQUID, "book"),
            (canonical.HYPERLIQUID, "trades"),
            (canonical.HYPERLIQUID, "reference"),
            (canonical.HYPERLIQUID, "context"),
        }
        for spec in manifest.streams:
            original = next(item for item in source.streams if item.key == spec.key)
            assert spec.instrument == original.instrument
            assert spec.adapter_revision == original.adapter_revision
            assert spec.config_hash == original.config_hash
            assert spec.adapter_config == original.adapter_config
        assert len(manifest.streams) == 6
    with pytest.raises(ValueError, match="absent"):
        asyncio.run(depth.generate(root))


def test_replay_window_has_native_walls_removals_trades_and_real_gaps(population):
    root, receipt, _ = population
    end_wall = int(receipt["cuts"]["end-tick-276"]["receive_wall_ns"])
    # D1446 ends tick239, immediately before the 37 samples at ticks240..276.
    samples = {canonical.COINBASE: [], canonical.HYPERLIQUID: []}
    gaps, recoveries, removals = set(), set(), set()
    traded_sides = set()
    with RecordingReader(root / depth.SESSION) as reader:
        raw = ReplaySession(reader, mode="raw")
        normalized = ReplaySession(reader, mode="normalized")
        try:
            raw.seek_delivery(1446)
            normalized.seek_delivery(1446)
            for _ in range(depth.DISPLAY_DELIVERY - 1446):
                (batch,) = raw.step()
                assert normalized.step() == (batch,)
                assert raw.books() == normalized.books()
                for event in batch.events:
                    payload = event.payload
                    instrument = event.key.instrument_id
                    if isinstance(payload, Gap):
                        assert payload.continuity_lost and not payload.capture_lost
                        assert payload.affected_streams == (event.stream_id,)
                        gaps.add((instrument, event.key.channel))
                        if event.key.channel == "book":
                            book = next(
                                book
                                for book in raw.books()
                                if book.instrument_id == instrument
                            )
                            assert book.quality.integrity != "valid"
                    elif isinstance(payload, Control):
                        if payload.kind == "source_change":
                            assert event.connection_epoch == 2
                    elif isinstance(payload, BookUpdate):
                        book = next(
                            book
                            for book in raw.books()
                            if book.instrument_id == instrument
                        )
                        assert book.quality.integrity == "valid"
                        # Native slice clocks span 180 seconds; stream delivery
                        # offsets are preserved, not rewritten to common instants.
                        assert (
                            0
                            <= end_wall - event.receive_wall_ns
                            <= depth.WINDOW_NS + 5_000_000
                        )
                        assert book.bids[0].price < book.asks[0].price
                        count = (
                            (32, 48) if instrument == canonical.COINBASE else (20, 20)
                        )
                        for side in (book.bids, book.asks):
                            assert count[0] <= len(side) <= count[1]
                            assert len({level.price for level in side}) == len(side)
                            quantities = {level.quantity for level in side}
                            assert len(quantities) >= 8
                            assert min(quantities) < Decimal("0.1")
                            assert Decimal("0.6") < max(quantities) < Decimal("1.1")
                        samples[instrument].append(book)
                        if payload.kind == "snapshot" and event.connection_epoch == 2:
                            recoveries.add(instrument)
                        if payload.kind == "delta" and any(
                            change.quantity == 0 for change in payload.changes
                        ):
                            frame = reader.raw_frame(
                                event.stream_id, event.ingest_ordinal
                            )
                            updates = json.loads(frame.payload)["events"][0]["updates"]
                            assert any(
                                update["new_quantity"] == "0.000" for update in updates
                            )
                            removals.add(instrument)
                    elif isinstance(payload, Trade):
                        book = next(
                            book
                            for book in raw.books()
                            if book.instrument_id == instrument
                        )
                        traded_sides.add((instrument, payload.taker_side))
                        assert Decimal("0.001") <= payload.quantity <= Decimal("0.009")
                        if payload.taker_side == "buy":
                            assert payload.price == book.asks[0].price
                        elif payload.taker_side == "sell":
                            assert payload.price == book.bids[0].price
                        else:
                            assert (
                                book.bids[0].price < payload.price < book.asks[0].price
                            )
            assert raw.cursor.delivery_index == 1672
            assert raw.state_hash == normalized.state_hash
            assert raw.book_hash == normalized.book_hash
            assert raw.clock.state_hash == normalized.clock.state_hash
        finally:
            raw.close()
            normalized.close()
    assert gaps == {
        (instrument, channel)
        for instrument in samples
        for channel in ("book", "trades")
    }
    assert recoveries == set(samples)
    assert removals == {canonical.COINBASE}
    assert traded_sides == {
        (instrument, side)
        for instrument in samples
        for side in ("buy", "sell", "unknown")
    }
    for books in samples.values():
        assert len(books) == 36  # 37 authored samples minus one genuine gap.
        for side_name in ("bids", "asks"):
            sides = [getattr(book, side_name) for book in books]
            # A shifting peak is actual per-price source evidence, not repeated
            # uniform depth. Persistent prices change size, and levels disappear.
            peaks = {
                max(side, key=lambda level: level.quantity).price for side in sides
            }
            assert len(peaks) > 4
            maps = [{level.price: level.quantity for level in side} for side in sides]
            assert any(
                left.keys() - right.keys() for left, right in zip(maps, maps[1:])
            )
            assert any(
                right.keys() - left.keys() for left, right in zip(maps, maps[1:])
            )
            assert any(
                left[price] != right[price]
                for left, right in zip(maps, maps[1:])
                for price in left.keys() & right.keys()
            )
        # The secondary near layer genuinely recedes; baseline liquidity is
        # still measured rather than replaced by a fictitious empty book.
        outer_sizes = [
            max(
                level.quantity
                for level in book.bids
                if 12 <= (book.bids[0].price - level.price + 1) <= 18
            )
            for book in books
        ]
        assert min(outer_sizes) < Decimal("0.1")
        assert max(outer_sizes) > Decimal("0.5")


def test_canonical_pr3_profile_keeps_original_economics_and_controls():
    assert (canonical.SESSION, canonical.CLOCK) == (
        "pr3-native-population-v1",
        "pr3-native-population-clock-v1",
    )
    assert (canonical.STEP_NS, canonical.LAST_TICK, canonical.DEPTH) == (
        5_000_000_000,
        288,
        12,
    )
    assert canonical.WALL_NS == 1_793_545_279_085_000_000
    assert canonical.MONO_NS == 1_000_000_000
    assert canonical.CANONICAL_PROFILE.gap_ticks == (96, 144)
    assert canonical.CANONICAL_PROFILE.stream_prefix == "pr3"
    assert canonical.CANONICAL_PROFILE.print_receipt
    assert canonical.CANONICAL_PROFILE.author_path is None
    specs = [
        spec
        for spec in demo_source().streams
        if spec.instrument.instrument_id in (canonical.COINBASE, canonical.HYPERLIQUID)
    ]
    for tick in (0, 95, 97, 144, 240, 276, 288):
        center = (
            60000
            + (tick // 12 % 8 - 4) * 11
            + (0, 3, 7, 10, 6, 2, -4, -8, -5, -1, 4, 1)[tick % 12] * 2
        )
        expected = {
            (
                side,
                f"{center + sign * (2 + level * 2)}.00",
            ): f"{Decimal(100 + (tick * 7 + level * 11) % 80) / 1000:.3f}"
            for side, sign in (("bid", -1), ("ask", 1))
            for level in range(12)
        }
        assert canonical.mid(tick) == center
        assert canonical.levels(tick) == expected
        for spec in specs:
            payload, current = canonical.message(
                spec, tick, tick, canonical.WALL_NS, {}, True
            )
            source = json.loads(payload)
            if spec.key.channel == "book":
                assert current == expected
            elif spec.key.channel == "trades":
                trades = (
                    source["events"][0]["trades"]
                    if spec.instrument.venue == "coinbase"
                    else source["data"]
                )
                assert [trade.get("price", trade.get("px")) for trade in trades] == [
                    f"{center + index - 1}.00" for index in range(3)
                ]
                assert [trade.get("size", trade.get("sz")) for trade in trades] == [
                    f"{Decimal(1 + (tick + index * 2) % 9) / 1000:.3f}"
                    for index in range(3)
                ]
            elif spec.key.channel == "reference":
                assert (
                    source["data"]["mids"][spec.instrument.native_symbol]
                    == f"{center}.00"
                )
            elif spec.key.channel == "context":
                assert source["data"]["ctx"] == {
                    "markPx": f"{center}.00",
                    "oraclePx": f"{center - 2}.00",
                    "funding": str(Decimal(tick // 12 % 7 - 3) / 100000),
                    "openInterest": str(1000 + 5 * abs(tick % 96 - 48)),
                }


@pytest.mark.parametrize("marker_kind", ["directory", "file"])
def test_population_refuses_any_worktree_without_creating_output(tmp_path, marker_kind):
    checkout = tmp_path / "other-worktree"
    checkout.mkdir(mode=0o700)
    marker = checkout / ".git"
    if marker_kind == "directory":
        marker.mkdir()
    else:
        marker.write_text("gitdir: /nonexistent/test-only\n")
    parent = checkout / "private"
    parent.mkdir(mode=0o700)
    root = parent / "must-not-exist"
    with pytest.raises(ValueError, match="outside every Git worktree"):
        asyncio.run(depth.generate(root))
    assert not root.exists()


def test_population_requires_absent_private_parent_and_rejects_symlinks(tmp_path):
    tmp_path.chmod(0o700)
    with pytest.raises(ValueError, match="absolute"):
        asyncio.run(depth.generate(type(tmp_path)("relative-output")))
    root = tmp_path / "output"
    root.mkdir()
    with pytest.raises(ValueError, match="absent"):
        asyncio.run(depth.generate(root))
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "absent")
    with pytest.raises(ValueError, match="absent"):
        asyncio.run(depth.generate(link))
    parent_link = tmp_path / "parent-link"
    parent_link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="user-owned private"):
        asyncio.run(depth.generate(parent_link / "absent-output"))
    public = tmp_path / "public"
    public.mkdir()
    public.chmod(0o755)
    with pytest.raises(ValueError, match="parent must be private"):
        asyncio.run(depth.generate(public / "absent-output"))
    assert not (public / "absent-output").exists()
