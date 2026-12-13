"""Terminal-only observer reuse: authority, rejection and continuation edges."""

import asyncio
from dataclasses import replace
from decimal import Decimal

import pytest

from src.workstation import navigation
from src.workstation.api import VisualizationRequest
from src.workstation.runtime import RuntimeFailure
from tests.test_recording import fixture_stream
from tests.test_replay import book_message, raw, record
from tests.test_replay_command_model import runtime_owner
from tests.test_workstation_api_runtime import offline_runtime

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize(
    "dependency", ["catalog", "normalized", "raw", "checkpoint", "checkpoint_aux"]
)
async def test_changed_dependency_cannot_publish_a_cached_prefix(tmp_path, dependency):
    spec = fixture_stream("book")
    frames = []
    for index in range(1, 5):
        message = book_message(f"{index}.000")
        message["data"]["coin"] = spec.instrument.native_symbol
        frames.append(raw(spec, index, message))
    capture = await asyncio.to_thread(record, tmp_path / "capture", (spec,), frames)
    async with runtime_owner((capture, spec), tmp_path) as (runtime, session):
        path = capture.path / next(
            item.path
            for item in session.reader.manifest.files
            if item.kind == dependency
        )
        await session.work(session._seek, 2)
        # Even after complete reader eviction, recover exact evidence from disk.
        await session.work(session.reader._batch_cache.clear)
        await session.work(session._seek, 2)
        assert session.replay.checkpoint_status == "observer_cut_restored"
        retained = session.replay
        original = path.read_bytes()
        try:
            # Same length, unchanged manifest and an already hot owner. Replace
            # the inode, never write through SQLite's immutable mapped file.
            changed = tmp_path / "changed"
            changed.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
            changed.replace(path)
            with pytest.raises(RuntimeFailure, match="source content changed"):
                await session.control(
                    str(session.generation), "seek", delivery_index="3"
                )
            assert session.replay is retained and retained.cursor.delivery_index == 2
            assert (await session.frame())["book"] is None
            assert runtime.source(session.source_id)["status"] == "unavailable"
        finally:
            restored = tmp_path / "restored"
            restored.write_bytes(original)
            restored.replace(path)
        # The rejected candidate did not advance or partially restore the old owner.
        await session.work(retained.step)
        assert str((await session.work(retained.books))[0].bids[0].quantity) == "3.000"


async def test_restored_file_must_not_authorize_rows_read_during_substitution(tmp_path):
    spec = fixture_stream("cache-scope")

    def build(name, size):
        frames = []
        for i in range(1, 4):
            message = book_message(size if i == 2 else "1.000")
            message["data"]["coin"] = spec.instrument.native_symbol
            frames.append(raw(spec, i, message))
        return record(tmp_path / name, (spec,), frames)

    capture = await asyncio.to_thread(build, "source", "2.000")
    alternate = await asyncio.to_thread(build, "changed", "9.000")
    async with runtime_owner((capture, spec), tmp_path) as (_, session):
        await session.work(session._seek, 1)
        reader = session.reader
        relative = next(
            item.path for item in reader.manifest.files if item.kind == "normalized"
        )
        path = capture.path / relative
        original = tmp_path / "original"
        path.replace(original)
        try:
            (alternate.path / relative).replace(path)
            await session.work(reader._batch_cache.clear)
            await session.work(reader._group_cache.clear)
            await session.work(session.replay.step)
            assert (
                str((await session.work(session.replay.books))[0].bids[0].quantity)
                == "9.000"
            )
        finally:
            original.replace(path)
        await session.work(session._seek, 2)
        assert (
            str((await session.work(session.replay.books))[0].bids[0].quantity)
            == "2.000"
        )
        await session.work(session.replay.step)
        assert (
            str((await session.work(session.replay.books))[0].bids[0].quantity)
            == "1.000"
        )


async def test_changed_projection_config_requires_an_ordered_seek(tmp_path):
    spec = fixture_stream("config")
    message = book_message()
    message["data"]["coin"] = spec.instrument.native_symbol
    capture = await asyncio.to_thread(
        record, tmp_path / "config", (spec,), (raw(spec, 1, message),)
    )
    async with runtime_owner((capture, spec), tmp_path) as (_, session):
        await session.work(session._seek, 1)
        session.replay.source = replace(
            session.replay.source, config=(("dedup_capacity", "1"),)
        )
        await session.work(session._seek, 1)
        assert session.replay.projection.dedup_capacity == 1
        assert session.replay.checkpoint_status == "observer_history_recomputed"


@pytest.mark.parametrize("history", ["trade_history", "positioning"])
async def test_reduced_observer_scope_cannot_revive_prior_history(
    memory_source, tmp_path, history
):
    runtime = offline_runtime(memory_source, state_dir=tmp_path)
    try:
        owner = await runtime.create()
        await owner.work(owner._seek, 330)
        assert owner.trade_history.trades and any(owner.positioning.bars.values())
        await owner.work(getattr(owner, history).replace_streams, ())
        await owner.work(owner._seek, 330)
        assert owner.replay.checkpoint_status == "observer_history_recomputed"
        await owner.work(owner.replay.step, 45)
        assert not (
            owner.trade_history.trades
            if history == "trade_history"
            else owner.positioning.bars
        )
    finally:
        await runtime.close()


async def test_selection_query_epoch_bucket_speed_and_suffix(memory_source, tmp_path):
    runtime = offline_runtime(memory_source, state_dir=tmp_path)
    try:
        session = await runtime.create()
        reference = await runtime.create()
        btc = session.instrument_id
        eth = next(
            str(s.instrument.instrument_id)
            for s in session.streams
            if s.key.channel == "book"
            and s.instrument.venue == "coinbase"
            and s.instrument.native_symbol == "ETH-USD"
        )
        await session.work(session._seek, 420)
        await reference.work(reference.replay.seek_delivery, 420)
        await session.control(str(session.generation), "speed", speed="7.25")
        old = session.replay
        snapshot = await session.work(session._visual_snapshot)
        snapshot.query(
            VisualizationRequest(
                session_id=session.id,
                generation=str(session.generation),
                bucket_ns="5000000000",
                recenter=True,
            ),
            session.generation,
        )
        assert await session.work(session.visuals.accept_query, snapshot)
        await session.control(str(session.generation), "seek", delivery_index="420")
        assert session.replay is not old and session.replay.clock.speed == Decimal(
            "7.25"
        )
        assert session.visuals.bucket_ns == 5_000_000_000
        assert (
            session.visuals.price_step is None
            and session.visuals.anchor == reference.visuals.anchor
        )
        assert not await session.work(session.visuals.accept_query, snapshot)
        await runtime.select(session, str(session.generation), eth)
        assert session.visuals.instrument.native_symbol == "ETH-USD"
        await runtime.select(session, str(session.generation), btc)
        assert session.replay.checkpoint_status == "observer_cut_restored"
        assert session.visuals.bucket_ns == 1_000_000_000
        assert session.visuals.instrument.native_symbol == "BTC-USD"
        await session.work(old.seek_delivery, 0)
        assert session.replay.cursor.delivery_index == 420

        def concrete(owner):
            return (
                owner.replay.clock.state_hash,
                owner.replay.projection.checkpoint_state(),
                tuple(c.reducer_state for c in owner.replay.projection.checkpoints()),
                tuple(item.checkpoint() for item in owner._observers()),
                owner.visuals.accounted_bytes,
                owner.trade_history.floor_cursor,
            )

        for count in (1, 67):
            await session.work(session.replay.step, count)
            await reference.work(reference.replay.step, count)
            assert await session.work(concrete, session) == await reference.work(
                concrete, reference
            )
    finally:
        await runtime.close()


async def test_unowned_memory_and_byte_refusal_cannot_reuse(
    memory_source, tmp_path, monkeypatch
):
    for index, source in enumerate(
        (
            replace(memory_source, raw_frames=dict(memory_source.raw_frames)),
            memory_source,
        )
    ):
        if index:
            monkeypatch.setattr(navigation, "_MAX_BYTES", 1)
        runtime = offline_runtime(source, state_dir=tmp_path / str(index))
        try:
            owner = await runtime.create()
            await owner.work(owner._seek, 230)
            await owner.work(owner._seek, 240)
            assert owner.replay.checkpoint_status == "observer_history_recomputed"
            assert (
                owner.replay.cursor.ordinal
                == source.batches[239].events[-1].ingest_ordinal
            )
            assert owner.trade_history.highwater == owner.engine.delivery_index == 240
        finally:
            await runtime.close()
