"""Offline authored PR10 contracts; never provider or external network inputs."""

import asyncio
from contextlib import asynccontextmanager
import json
import io
import shutil
import time
from types import SimpleNamespace

import httpx
import pytest
import tools.pr10_controlled as controlled_tool

from tools.pr10_controlled import (
    ControlledFixture,
    Distribution,
    LABEL,
    PEER,
    PRIMARY,
    REFUSALS,
    STREAMING,
    current_rss_bytes,
    finish_report,
    invalidate_recoveries,
    measurement_report,
    population_snapshot,
    record_cut,
    release_owner,
    sample_coverage,
    validate_selection,
    book_payload,
    metadata,
    private_state,
    readback,
    trade_payload,
)
from src.workstation.adapters.kraken import KrakenAdapter
from src.workstation.events import SubscriptionKey, Trade
from src.workstation.ingestion import FeedSupervisor
from src.workstation.runtime import TerminalRuntime


@asynccontextmanager
async def controlled(tmp_path):
    fixture = ControlledFixture(private_state(tmp_path / "private"))
    app = fixture.app()
    async with app.router.lifespan_context(app):
        # The real asynchronous demo loader otherwise competes with the live
        # ACK/book/trade deadline. Finish fixture initialization first; do not
        # extend or retry the four-second live readiness contract.
        async with asyncio.timeout(10):
            await fixture.runtime.demo_ready.wait()
        assert fixture.runtime.sources[fixture.runtime.demo_id]["status"] == "ready", (
            fixture.runtime.sources[fixture.runtime.demo_id]
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8019"
        ) as client:
            yield fixture, client


async def post(client, path, body):
    response = await client.post(path, json=body)
    assert response.status_code < 400, response.text
    return response.json()


async def create(client):
    return await post(
        client,
        "/api/v1/sessions",
        {
            "mode": "live",
            "source_id": "live",
            "instrument_id": PRIMARY,
        },
    )


def action(frame):
    return {"session_id": frame["session_id"], "generation": frame["generation"]}


def readiness(frame, instrument=PRIMARY):
    return next(
        row for row in frame["market_readiness"] if row["instrument_id"] == instrument
    )


async def until_frame(client, frame, predicate, *, seconds=4):
    started = time.monotonic()
    first = None
    try:
        async with asyncio.timeout(seconds):
            while True:
                response = await client.get(f"/api/v1/sessions/{frame['session_id']}")
                assert response.status_code == 200, response.text
                frame = response.json()
                if first is None:
                    first = frame
                if predicate(frame):
                    return frame
                await asyncio.sleep(0.025)
    except TimeoutError as exc:
        raise AssertionError(
            f"readiness exceeded {seconds}s ({time.monotonic() - started:.3f}s); "
            f"first={first!r}; last={frame!r}"
        ) from exc


def test_private_directory_never_reuses_existing_contents_or_symlinks(tmp_path):
    existing = tmp_path / "existing"
    existing.mkdir(mode=0o700)
    marker = existing / "evidence"
    marker.write_bytes(b"immutable")
    with pytest.raises(ValueError, match="empty"):
        private_state(existing)
    assert marker.read_bytes() == b"immutable"
    link = tmp_path / "linked"
    link.symlink_to(existing, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        private_state(link)
    public = tmp_path / "public"
    public.mkdir(mode=0o755)
    public.chmod(0o755)
    with pytest.raises(ValueError, match="private"):
        private_state(public)


def test_numeric_crc_snapshot_update_and_history_trade_semantics():
    async def exercise():
        adapter = KrakenAdapter()
        instrument = next(
            row for row in metadata(adapter).instruments if row.instrument_id == PRIMARY
        )
        key = SubscriptionKey(
            instrument.venue,
            instrument.api_family,
            instrument.instrument_id,
            "book",
            depth=25,
        )
        feed = FeedSupervisor(adapter, instrument, key)
        feed._start_epoch(False)
        for sequence in (1, 2):
            payload = book_payload(
                "BTC/USD", sequence, 1_700_000_000_000_000_000, snapshot=sequence == 1
            )
            row = json.loads(payload)["data"][0]
            assert type(row["checksum"]) is int
            assert type(row["bids"][0]["price"]) is int
            feed._receive(payload, "ws", adapter.websocket_url, feed.epoch)
            frame = feed.queue.get_nowait()
            feed.queued_bytes -= len(frame.payload)
            await feed._process(frame)
            assert feed.book.quality.integrity == "valid"
            assert len(feed.book.bids) == len(feed.book.asks) == 25
            assert feed.book.bids[0].quantity == sequence + 1
        trade_key = SubscriptionKey(
            instrument.venue, instrument.api_family, instrument.instrument_id, "trades"
        )
        decoded = []
        for sequence, history in ((1, True), (2, False), (3, False)):
            frame = feed.boundary.frame(
                feed.stream_id,
                "authored-trades",
                1,
                "ws",
                adapter.websocket_url,
                trade_payload("BTC/USD", sequence, time.time_ns(), history=history),
            )
            decoded.append(
                adapter.decode(frame, instrument, trade_key).events[0].payload
            )
        assert all(isinstance(item, Trade) for item in decoded)
        assert [item.is_subscription_history for item in decoded] == [
            True,
            False,
            False,
        ]
        assert [item.taker_side for item in decoded[1:]] == ["sell", "buy"]
        assert all(item.side_provenance == "kraken_taker_side" for item in decoded)

    asyncio.run(exercise())


def test_checksum_rejection_is_not_counted_as_validated_latency_and_recovery_is_explicit(
    tmp_path,
):
    async def exercise():
        async with controlled(tmp_path) as (fixture, client):
            frame = await create(client)
            frame = await until_frame(
                client,
                frame,
                lambda item: (
                    readiness(item)["book"]["eligible"]
                    and readiness(item)["trades"]["eligible"]
                ),
            )
            await post(client, "/__pr10/fault", {"kind": "checksum"})
            frame = await until_frame(
                client, frame, lambda item: not readiness(item)["book"]["eligible"]
            )
            stage = fixture.stages[PRIMARY + "/book/receive_to_validated_book"]
            rejected_count = stage.total
            await asyncio.sleep(0.35)
            assert stage.total == rejected_count
            assert fixture.hold_book
            await post(client, "/__pr10/fault", {"kind": "recover"})
            frame = await until_frame(
                client, frame, lambda item: readiness(item)["book"]["eligible"]
            )
            assert stage.total > rejected_count
            assert frame["selection"]["instrument_id"] == PRIMARY
            assert fixture.runtime.sources["live"]["synthetic"]
            assert fixture.runtime.sources["live"]["label"] == LABEL

    asyncio.run(exercise())


def test_optional_peer_failure_isolated_and_refusal_never_substitutes_primary(tmp_path):
    async def exercise():
        async with controlled(tmp_path) as (fixture, client):
            frame = await create(client)
            frame = await until_frame(
                client, frame, lambda item: readiness(item)["book"]["eligible"]
            )
            assert fixture.status()["physical_key_count"] == 2
            generation = frame["generation"]
            for candidate, reason in REFUSALS.items():
                before = frame
                response = await client.post(
                    "/api/v1/subscriptions",
                    json={**action(frame), "instrument_id": candidate},
                )
                frame = (
                    await client.get(f"/api/v1/sessions/{frame['session_id']}")
                ).json()
                assert (
                    validate_selection(
                        response.status_code, response.json(), before, frame, candidate
                    )
                    == "refused"
                )
                assert response.json()["detail"] == reason
                assert frame["generation"] == generation
                assert frame["selection"]["instrument_id"] == PRIMARY
                assert fixture.status()["physical_key_count"] == 2
            generation = frame["generation"]
            frame = await post(
                client,
                "/api/v1/comparisons",
                {
                    **action(frame),
                    "instrument_id": PEER,
                    "enabled": True,
                    "scope": "market",
                },
            )
            assert frame["generation"] == generation
            frame = await until_frame(
                client,
                frame,
                lambda item: (
                    readiness(item, PEER)["book"]["eligible"]
                    and readiness(item, PEER)["trades"]["eligible"]
                ),
            )
            primary_sockets = {
                ws
                for ws in fixture.sockets
                if str(ws.feed.key.instrument_id) == PRIMARY
            }
            await post(client, "/__pr10/fault", {"kind": "peer_failure"})
            frame = await until_frame(
                client,
                frame,
                lambda item: not readiness(item, PEER)["book"]["eligible"],
            )
            assert readiness(frame)["book"]["eligible"]
            await post(client, "/__pr10/fault", {"kind": "recover"})
            frame = await until_frame(
                client,
                frame,
                lambda item: (
                    readiness(item, PEER)["book"]["eligible"]
                    and readiness(item, PEER)["trades"]["eligible"]
                ),
            )
            assert readiness(frame)["book"]["eligible"]
            assert readiness(frame)["trades"]["eligible"]
            assert primary_sockets == {
                ws
                for ws in fixture.sockets
                if str(ws.feed.key.instrument_id) == PRIMARY
            }
            assert not any(ws.closed for ws in primary_sockets)
            frame = await post(
                client,
                "/api/v1/comparisons",
                {
                    **action(frame),
                    "instrument_id": PEER,
                    "enabled": False,
                    "scope": "market",
                },
            )
            assert frame["generation"] == generation
            assert fixture.status()["physical_key_count"] == 2
            response = await client.delete(f"/api/v1/sessions/{frame['session_id']}")
            assert response.status_code == 200
            status = fixture.status()
            assert status["physical_key_count"] == status["socket_count"] == 0
            assert status["leases"] == status["orphan_owners"] == []

    asyncio.run(exercise())


def test_independent_candles_do_not_unhold_book_or_subscribe_other_markets(tmp_path):
    async def exercise():
        async with controlled(tmp_path) as (fixture, client):
            frame = await create(client)
            await post(client, "/__pr10/fault", {"kind": "hold_book"})
            before = fixture.status()["physical_keys"]
            candles = await post(
                client,
                "/api/v1/candles",
                {
                    **action(frame),
                    "interval": "1m",
                    "limit": 20,
                    "source": "venue_ohlcv",
                },
            )
            assert candles["candles"]
            assert all(row["volume"] == "17" for row in candles["candles"])
            unsupported = await post(
                client,
                "/api/v1/candles",
                {
                    **action(frame),
                    "interval": "3m",
                    "limit": 20,
                    "source": "venue_ohlcv",
                },
            )
            assert unsupported["history"]["state"] == "unsupported"
            assert unsupported["candles"] == []
            assert fixture.hold_book
            assert fixture.status()["physical_keys"] == before
            assert fixture.counters["authored_candle_requests"] == 1

    asyncio.run(exercise())


def test_native_capture_seals_and_complete_raw_normalized_restore_parity(tmp_path):
    async def exercise():
        async with controlled(tmp_path) as (fixture, client):
            frame = await create(client)
            trade_before = fixture.sequence[(PRIMARY, "trades")]
            recording = await post(client, "/api/v1/recordings/start", action(frame))
            capture_id = recording["recording_id"]
            frame = await until_frame(
                client,
                frame,
                lambda item: (
                    readiness(item)["book"]["eligible"]
                    and readiness(item)["trades"]["eligible"]
                    and fixture.sequence[(PRIMARY, "trades")] >= trade_before + 2
                ),
            )
            live_population = population_snapshot(fixture)
            writer = next(
                row for row in live_population["writer"] if row["id"] == capture_id
            )
            # Native domain counts/bytes are lossless decimal strings, not
            # presentation numbers. Missing/null fields must fail, not become 0.
            assert int(writer["health"]["high_water_count"]) > 0
            assert int(writer["health"]["high_water_bytes"]) > 0
            assert (
                int(
                    live_population["analytical"]["sessions"][0]["telemetry"][
                        "queue_highwater_bytes"
                    ]
                )
                > 0
            )
            await post(
                client, "/api/v1/recordings/stop", {**action(frame), "id": capture_id}
            )
            recorder = fixture.recorders[capture_id]
            assert not recorder._thread.is_alive()
            retired_writer = next(
                row
                for row in population_snapshot(fixture)["writer"]
                if row["id"] == capture_id
            )
            assert int(retired_writer["health"]["high_water_bytes"]) >= int(
                writer["health"]["high_water_bytes"]
            )
            receipt = await asyncio.to_thread(readback, recorder.path)
            assert receipt["complete"]
            assert receipt["provenance"] == LABEL
            assert receipt["evidence_class"] == "synthetic_controlled"
            ordinary = TerminalRuntime(state_dir=fixture.runtime.state_dir)
            try:
                await ordinary.captures.load()
                source = ordinary.sources["capture-" + capture_id]
                assert source["synthetic"] is True
                assert source["status"] == "ready"
                row = next(
                    row
                    for row in ordinary.captures.listing()["recordings"]
                    if row["id"] == capture_id
                )
                assert row["initiating_session_id"] == frame["session_id"]
                assert row["session_id"] is None
            finally:
                await ordinary.close()
            assert receipt["raw_frames"] >= 4
            assert receipt["raw"]["batches"] == receipt["normalized"]["batches"]
            assert receipt["raw"]["state_hash"] == receipt["normalized"]["state_hash"]
            restore = tmp_path / "restored"
            await asyncio.to_thread(shutil.copytree, recorder.path, restore)
            restored = await asyncio.to_thread(readback, restore)
            assert restored["raw"]["state_hash"] == receipt["raw"]["state_hash"]
            assert (
                restored["disk_bytes_including_indexes_checkpoints"]
                == receipt["disk_bytes_including_indexes_checkpoints"]
            )

    asyncio.run(exercise())


def test_empty_and_sparse_stage_populations_never_claim_dense_percentiles():
    distribution = Distribution()
    empty = distribution.report()
    assert empty["n"] == 0 and empty["p99"] is None
    distribution.add(7.5)
    sample = distribution.report()
    assert sample["n"] == 1 and sample["p99"] == 7.5
    assert sample["sparse"] and sample["omitted"] == 0


def test_required_drop_seals_incomplete_and_never_registers_normal_replay(tmp_path):
    async def exercise():
        async with controlled(tmp_path) as (fixture, client):
            frame = await create(client)
            book_before = fixture.sequence[(PRIMARY, "book")]
            recording = await post(client, "/api/v1/recordings/start", action(frame))
            capture_id = recording["recording_id"]
            frame = await until_frame(
                client,
                frame,
                lambda item: (
                    readiness(item)["book"]["eligible"]
                    and fixture.sequence[(PRIMARY, "book")] > book_before
                ),
            )
            before = dict(fixture.counters)
            await fixture.fault("drop")
            assert (
                fixture.counters["forced_burst_offers"]
                == fixture.registry.config.queue_count + 1
            )
            assert (
                fixture.counters["authored_frames"] - before["authored_frames"]
                == fixture.counters["forced_burst_offers"]
            )
            assert (
                fixture.counters["authored_bytes"] - before["authored_bytes"]
                == fixture.counters["forced_burst_bytes"]
            )
            frame = await until_frame(
                client, frame, lambda item: not readiness(item)["book"]["eligible"]
            )
            listing = await post(
                client, "/api/v1/recordings/stop", {**action(frame), "id": capture_id}
            )
            row = next(
                item for item in listing["recordings"] if item["id"] == capture_id
            )
            assert row["status"] == "incomplete"
            assert row["reasons"]
            assert not row.get("source_id")
            assert not fixture.recorders[capture_id]._thread.is_alive()
            refused = await client.post(
                "/api/v1/sessions",
                json={
                    "mode": "replay",
                    "source_id": "capture-" + capture_id,
                    "instrument_id": PRIMARY,
                },
            )
            assert refused.status_code == 404
            assert fixture.hold_book

    asyncio.run(exercise())


def test_private_state_rejects_writable_ancestor_even_with_private_immediate_parent(
    tmp_path,
):
    public = tmp_path / "shared"
    public.mkdir()
    public.chmod(0o777)
    private = public / "owned"
    private.mkdir(mode=0o700)
    with pytest.raises(ValueError, match="protected canonical parent"):
        private_state(private / "receipt")
    assert not (private / "receipt").exists()
    public.chmod(0o1777)
    assert private_state(private / "receipt").stat().st_mode & 0o777 == 0o700


def test_socket_ack_qualifies_both_lanes_and_counts_controls(tmp_path, monkeypatch):
    decoded_acks = []
    decode = KrakenAdapter.decode

    def observe_decode(self, raw, instrument, key):
        result = decode(self, raw, instrument, key)
        payload = json.loads(raw.payload)
        if payload.get("method") == "subscribe":
            decoded_acks.append(
                (key.channel, payload["result"]["symbol"], len(raw.payload))
            )
        return result

    monkeypatch.setattr(KrakenAdapter, "decode", observe_decode)

    async def exercise():
        async with controlled(tmp_path) as (fixture, client):
            frame = await create(client)
            try:
                await until_frame(
                    client,
                    frame,
                    lambda row: (
                        readiness(row)["book"]["eligible"]
                        and readiness(row)["trades"]["eligible"]
                    ),
                )
            except AssertionError as exc:
                exc.add_note(
                    f"first attempt ACKs={decoded_acks!r}; fixture={fixture.status()!r}"
                )
                raise
            assert {(channel, symbol) for channel, symbol, _ in decoded_acks} == {
                ("book", "BTC/USD"),
                ("trades", "BTC/USD"),
            }
            assert fixture.counters["authored_control_frames"] == len(decoded_acks) == 2
            assert fixture.counters["authored_control_bytes"] == sum(
                size for _, _, size in decoded_acks
            )
            assert fixture.counters["authored_frames"] >= len(decoded_acks) + 3

    asyncio.run(exercise())


@pytest.mark.parametrize("candidate", [PEER, STREAMING])
def test_known_and_streaming_candidates_must_accept_and_publish_exact_book(
    tmp_path, candidate
):
    async def exercise():
        async with controlled(tmp_path) as (_, client):
            frame = await create(client)
            response = await client.post(
                "/api/v1/subscriptions",
                json={**action(frame), "instrument_id": candidate},
            )
            selected = response.json()
            assert (
                validate_selection(
                    response.status_code, selected, frame, selected, candidate
                )
                == "accepted"
            )
            selected = await until_frame(
                client,
                selected,
                lambda row: (
                    row.get("book") is not None
                    and row["book"]["instrument_id"] == candidate
                    and row["book"]["quality"]["integrity"] == "valid"
                ),
            )
            assert selected["source"]["id"] == "live"

    asyncio.run(exercise())


def test_lifecycle_validation_rejects_wrong_acceptance_refusal_and_generation():
    before = {
        "selection": {"instrument_id": PRIMARY},
        "generation": "1",
        "source": {"id": "live"},
    }
    for candidate in (PEER, STREAMING):
        with pytest.raises(AssertionError, match="was refused"):
            validate_selection(
                503, {"detail": "unavailable"}, before, before, candidate
            )
    for candidate, reason in REFUSALS.items():
        selected = {**before, "selection": {"instrument_id": candidate}}
        with pytest.raises(AssertionError, match="expected exact refusal"):
            validate_selection(200, selected, before, selected, candidate)
        with pytest.raises(AssertionError, match="refusal changed"):
            validate_selection(
                422,
                {"detail": reason},
                before,
                {**before, "generation": "2"},
                candidate,
            )
        with pytest.raises(AssertionError, match="refusal changed"):
            validate_selection(422, {"detail": reason}, before, selected, candidate)


def test_late_poll_cannot_repair_missed_incident_seconds():
    report = measurement_report()
    rows = [
        {
            "instrument_id": PRIMARY,
            "book": {"eligible": True},
            "trades": {"eligible": True},
        }
    ]
    record_cut(report, 100, 101.9, 103.1, rows)
    record_cut(report, 100, 104.1, 104.2, rows)
    finish_report(report)
    assert report["bins"][1]["sample_count"] == report["bins"][2]["sample_count"] == 0
    assert report["bins"][3]["discarded_cuts"][0]["crossed_bin_boundary"]
    assert report["bins"][3]["sample_count"] == 0
    assert not report["bins"][3]["joint"]
    assert report["bins"][4]["joint"]
    assert report["joint_coverage"] == {
        "eligible_seconds": 1,
        "scheduled_seconds": 70,
        "fraction": 1 / 70,
    }
    assert report["matched_1m"]["expected_complete_intervals"] == 1
    assert report["matched_1m"]["eligible"] == 0


def test_selection_percentiles_keep_timeouts_refusals_and_unreached_denominator():
    report = measurement_report()
    for index, cycle in enumerate(report["cycles"]):
        if index < 4:
            cycle["phases"]["primary"] = {
                "state": "succeeded",
                "first_valid_book_ms": 5,
            }
            cycle["attempted"] = True
        elif index < 16:
            cycle["phases"]["primary"] = {"state": "timed_out"}
            cycle["attempted"] = True
    report["cycles"][2]["phases"]["candidate"] = {"state": "refused"}
    finish_report(report)
    summary = report["primary_selection_to_crc_poll_upper_bound"]
    assert (
        summary["scheduled"],
        summary["attempted"],
        summary["succeeded"],
        summary["timed_out"],
        summary["not_reached"],
    ) == (20, 16, 4, 12, 4)
    assert summary["successful_only_ms"]["p95"] == 5
    assert summary["successful_only_ms"]["observed"] == 4
    assert summary["qualifying_deadline_met"] == 4
    assert not summary["all_qualifying_within_deadline"]
    assert report["candidate_selection_to_crc_poll_upper_bound"]["refused"] == 1
    assert not report["passed_software_exercise"]


def test_cleanup_failures_keep_live_highwaters_and_attempt_receipt(
    tmp_path, monkeypatch
):
    def fail_rss(*args, **kwargs):
        raise OSError("RSS query failed")

    monkeypatch.setattr(controlled_tool, "current_rss_bytes", fail_rss)

    async def exercise():
        async with controlled(tmp_path) as (fixture, client):
            frame = await create(client)
            await until_frame(
                client, frame, lambda row: readiness(row)["book"]["eligible"]
            )
            receipt = {}

            async def failed_delete(*args):
                raise OSError("DELETE failed")

            assert not await release_owner(fixture, failed_delete, frame, receipt)
            assert (
                receipt["before_retirement"]["analytical"]["sessions"][0]["telemetry"][
                    "queue_highwater"
                ]
                > 0
            )
            assert receipt["postcleanup_ownership"]["session_count"] == 1
            assert any("DELETE failed" in error for error in receipt["cleanup_errors"])
            assert any(
                "RSS query failed" in error for error in receipt["cleanup_errors"]
            )

            async def successful_delete(method, path):
                response = await client.request(method, path)
                response.raise_for_status()
                return response.json()

            released = {}
            assert await release_owner(fixture, successful_delete, frame, released)
            assert (
                released["before_retirement"]["analytical"]["sessions"][0]["id"]
                == frame["session_id"]
            )
            assert (
                released["before_retirement"]["analytical"]["sessions"][0]["telemetry"][
                    "queue_highwater_bytes"
                ]
                > 0
            )
            assert released["postcleanup_ownership"]["session_count"] == 0
            assert released["postcleanup_ownership"]["physical_key_count"] == 0
            assert released["postcleanup_ownership"]["leases"] == []
            assert len(released["cleanup_errors"]) == 1
            assert "RSS query failed" in released["cleanup_errors"][0]

    asyncio.run(exercise())


def test_measurement_writes_all_scheduled_rows_when_exercise_and_lifespan_fail(
    tmp_path, monkeypatch
):
    async def failed_exercise(fixture, client, report):
        report["cycles"][0].update(attempted=True, outcome="failed")
        report["cycles"][0]["phases"]["primary"]["state"] = "failed"
        raise OSError("authored exercise failure")

    @asynccontextmanager
    async def failed_lifespan(app):
        try:
            yield
        finally:
            raise OSError("authored teardown failure")

    status = {
        "counters": {},
        "raw": {},
        "analytical": {},
        "writer": [],
        "resources": {},
        "stages": {},
        "writer_threads": [],
    }
    fixture = SimpleNamespace(state=tmp_path, status=lambda **kwargs: status)
    app = SimpleNamespace(router=SimpleNamespace(lifespan_context=failed_lifespan))
    monkeypatch.setattr(controlled_tool, "exercise_measurement", failed_exercise)
    report = asyncio.run(controlled_tool.measure(fixture, app))
    saved = json.loads((tmp_path / "measurement.json").read_text())
    assert saved == report
    assert len(saved["cycles"]) == 20
    assert saved["attempts"]["attempted"] == 1
    assert saved["attempts"]["not_reached"] == 19
    assert saved["book_coverage"]["scheduled_seconds"] == 70
    assert saved["book_coverage"]["eligible_seconds"] == 0
    assert any("authored exercise failure" in error for error in saved["failures"])
    assert any("authored teardown failure" in error for error in saved["failures"])
    assert not saved["passed_software_exercise"]


def test_ambiguous_crossing_does_not_poison_real_current_observations():
    report = measurement_report()
    rows = [
        {
            "instrument_id": PRIMARY,
            "book": {"eligible": True},
            "trades": {"eligible": True},
        }
    ]
    record_cut(report, 100, 119.99, 120.01, rows)
    for index in range(9):
        record_cut(report, 100, 120.1 + index / 10, 120.11 + index / 10, rows)
    finish_report(report)
    assert report["bins"][20]["sample_count"] == 9
    assert report["bins"][20]["joint"]
    assert len(report["bins"][20]["discarded_cuts"]) == 1
    assert not report["bins"][19]["joint"]
    assert report["bins"][19]["reason"] == "not_sampled"
    assert report["joint_coverage"]["scheduled_seconds"] == 70


def test_latency_quantiles_use_exact_nearest_rank_of_retained_population():
    distribution = Distribution()
    for value in range(20, 0, -1):
        distribution.add(value)
    summary = distribution.report()
    assert (summary["p50"], summary["p95"], summary["p99"]) == (10, 19, 20)
    assert summary["n"] == summary["observed"] == 20
    assert summary["omitted"] == 0
    assert "nearest rank" in summary["quantile_definition"]


def native_cut_rows(evaluation_ns, *, eligible=True, instrument=PRIMARY):
    return [
        {
            "instrument_id": instrument,
            "book": {
                "eligible": eligible,
                "clock_id": "native",
                "last_observed_mono_ns": str(evaluation_ns - 250_000_000),
                "age_ns": "250000000",
            },
            "trades": {
                "eligible": eligible,
                "clock_id": "native",
                "last_observed_mono_ns": str(evaluation_ns - 500_000_000),
                "age_ns": "500000000",
            },
        }
    ]


@pytest.mark.parametrize(
    "evaluation_ns,eligible,second",
    [(102_477_000_000, True, 2), (103_100_000_000, False, 3)],
)
def test_slow_serialization_attributes_pre_or_post_gap_evaluation(
    evaluation_ns, eligible, second
):
    report = measurement_report()
    report["registry_clock_id"] = "native"
    # A gap starts at 103s; serialization finishes later than either evaluation.
    record_cut(
        report,
        100,
        102.476,
        103.564,
        native_cut_rows(evaluation_ns, eligible=eligible),
    )
    finish_report(report)
    retained = report["bins"][second]
    assert retained["sample_count"] == 1
    assert retained["joint"] is eligible
    cut = retained["cuts"][0]
    assert cut["evaluation_mono_ns"] == str(evaluation_ns)
    assert cut["evaluation_clock_id"] == "native"
    assert cut["elapsed"] == pytest.approx(evaluation_ns / 1e9 - 100)
    assert cut["response_elapsed"] == pytest.approx(3.564)
    assert cut["attribution"] == "native_evaluation"
    assert cut["crossed_bin_boundary"]
    # Neither source timestamps, download time nor neighboring bins get credit.
    assert sum(row["sample_count"] for row in report["bins"]) == 1
    assert report["bins"][5 - second]["sample_count"] == 0
    assert not report["bins"][0]["joint"]
    assert report["joint_coverage"]["scheduled_seconds"] == 70


@pytest.mark.parametrize(
    "problem",
    [
        "no_registry",
        "foreign_clock",
        "cross_clock",
        "disagreement",
        "missing_age",
        "missing_lane",
        "negative_age",
        "before_request",
        "after_response",
        "duplicate",
        "peer_disagreement",
        "pending",
        "empty",
    ],
)
def test_crossing_without_unique_in_interval_registry_evaluation_is_discarded(problem):
    report = measurement_report()
    report["registry_clock_id"] = "native"
    rows = native_cut_rows(102_477_000_000)
    if problem == "no_registry":
        del report["registry_clock_id"]
    elif problem == "foreign_clock":
        for lane in ("book", "trades"):
            rows[0][lane]["clock_id"] = "foreign"
    elif problem == "cross_clock":
        rows[0]["trades"]["clock_id"] = "foreign"
    elif problem == "disagreement":
        rows[0]["trades"]["age_ns"] = "500000001"
    elif problem == "missing_age":
        rows[0]["trades"]["age_ns"] = None
    elif problem == "missing_lane":
        rows[0]["trades"] = {"eligible": False}
    elif problem == "negative_age":
        rows[0]["trades"]["age_ns"] = "-1"
    elif problem == "before_request":
        rows = native_cut_rows(102_475_000_000)
    elif problem == "after_response":
        rows = native_cut_rows(103_565_000_000)
    elif problem == "duplicate":
        rows += native_cut_rows(102_477_000_000)
    elif problem == "peer_disagreement":
        rows += native_cut_rows(102_478_000_000, instrument=PEER)
    elif problem == "pending":
        rows = [
            {
                "instrument_id": PRIMARY,
                "book": {
                    "eligible": False,
                    "last_observed_mono_ns": None,
                    "age_ns": None,
                    "clock_id": None,
                },
                "trades": {
                    "eligible": False,
                    "last_observed_mono_ns": None,
                    "age_ns": None,
                    "clock_id": None,
                },
            }
        ]
    elif problem == "empty":
        rows = []
    record_cut(report, 100, 102.476, 103.564, rows)
    finish_report(report)
    assert all(row["sample_count"] == 0 for row in report["bins"])
    assert all(not row["joint"] for row in report["bins"])
    assert report["bins"][3]["discarded_cuts"][0]["attribution"] == "unproven_crossing"


def test_pending_startup_is_not_repaired_by_later_native_evaluation():
    report = measurement_report()
    report["registry_clock_id"] = "native"
    pending = [
        {
            "instrument_id": PRIMARY,
            "book": {"eligible": False},
            "trades": {"eligible": False},
        }
    ]
    record_cut(report, 100, 100, 100, pending)
    record_cut(report, 100, 100.1, 101.5, native_cut_rows(101_100_000_000))
    finish_report(report)
    assert report["bins"][0]["sample_count"] == 1
    assert not report["bins"][0]["joint"]
    assert report["bins"][1]["sample_count"] == 1
    assert report["bins"][1]["joint"]


def test_final_bin_native_evaluation_survives_response_after_schedule():
    report = measurement_report()
    report["registry_clock_id"] = "native"
    record_cut(report, 100, 169.1, 170.2, native_cut_rows(169_200_000_000))
    finish_report(report)
    assert len(report["bins"]) == 70
    assert report["bins"][69]["sample_count"] == 1
    assert report["bins"][69]["joint"]


@pytest.mark.parametrize(
    "evaluation_ns,request_at,response_at,expected",
    [
        (127_000_000_000, 126.9, 129.1, 3),
        (128_000_000_000, 127.9, 129.1, None),
        (129_000_000_000, 127.9, 129.1, None),
        (123_900_000_000, 123.8, 125.1, None),
        (124_750_000_000, 123.9, 125.1, 0.75),
    ],
)
def test_delayed_recovery_uses_evaluation_inside_exact_restoration_window(
    evaluation_ns, request_at, response_at, expected
):
    report = measurement_report()
    report["registry_clock_id"] = "native"
    recovery = {
        "instrument_id": PRIMARY,
        "clock_id": "native",
        "restored_mono_ns": "124000000000",
        "restored_elapsed": 24,
        "recovered_after_seconds": None,
        "invalidated_mono_ns": None,
    }
    report["recoveries"].append(recovery)
    invalidate_recoveries(report, PRIMARY, 128_000_000_000)
    record_cut(report, 100, request_at, response_at, native_cut_rows(evaluation_ns))
    assert recovery["recovered_after_seconds"] == expected
    if expected is not None:
        assert recovery["evaluation_mono_ns"] == str(evaluation_ns)
        assert recovery["attribution"] == "native_evaluation"
    else:
        assert "readiness" not in recovery


def test_coverage_observes_pending_startup_before_slow_create(tmp_path, monkeypatch):
    report = measurement_report()
    clock = [100.0]
    monkeypatch.setattr(
        controlled_tool, "time", SimpleNamespace(monotonic=lambda: clock[0])
    )

    async def sleep(delay):
        clock[0] += delay
        await asyncio.sleep(0)

    clocked_asyncio = SimpleNamespace(**vars(asyncio))
    clocked_asyncio.sleep = sleep
    monkeypatch.setattr(controlled_tool, "asyncio", clocked_asyncio)

    async def create_failure(*args, **kwargs):
        # A genuine pending cut must already exist before admission starts.
        assert report["bins"][0]["cuts"]
        while clock[0] < 102.5:
            await asyncio.sleep(0)
        raise OSError("first admission failed after slow setup")

    async def cleanup(fixture, request, frame, receipt):
        receipt["cleanup_errors"] = []
        assert frame is None
        return False

    monkeypatch.setattr(controlled_tool, "release_owner", cleanup)
    fixture = SimpleNamespace(
        runtime=SimpleNamespace(sessions={}),
        registry=SimpleNamespace(clock_id="native"),
    )
    client = SimpleNamespace(request=create_failure)
    asyncio.run(controlled_tool.exercise_measurement(fixture, client, report))
    finish_report(report)
    for second in range(3):
        row = report["bins"][second]
        assert row["sample_count"] > 0
        assert not row["joint"]
        assert row["cuts"][0]["readiness"][0]["book"]["reasons"] == [
            "session_admission_pending"
        ]
    assert report["joint_coverage"]["scheduled_seconds"] == 70
    assert any("first admission failed" in error for error in report["failures"])


def test_sampler_keeps_setup_and_recording_transition_observations(monkeypatch):
    report = measurement_report()
    report["bins"] = report["bins"][:5]
    clock = [100.0]
    phases = ("admission", "candles", "peer", "capture", "seal")
    monkeypatch.setattr(
        controlled_tool, "time", SimpleNamespace(monotonic=lambda: clock[0])
    )

    async def sleep(delay):
        clock[0] += delay
        await asyncio.sleep(0)

    clocked_asyncio = SimpleNamespace(**vars(asyncio))
    clocked_asyncio.sleep = sleep
    monkeypatch.setattr(controlled_tool, "asyncio", clocked_asyncio)

    async def observe():
        second = min(int(clock[0] - 100), 4)
        return [
            {
                "instrument_id": PRIMARY,
                "phase": phases[second],
                "book": {"eligible": second > 0},
                "trades": {"eligible": second > 1},
            }
        ]

    asyncio.run(sample_coverage(report, 100, observe))
    finish_report(report)
    for row, phase in zip(report["bins"], phases):
        assert row["sample_count"] > 0
        assert {cut["readiness"][0]["phase"] for cut in row["cuts"]} == {phase}
    assert not report["bins"][0]["book"]
    assert report["bins"][1]["book"] and not report["bins"][1]["trades"]
    assert all(row["joint"] for row in report["bins"][2:])


@pytest.mark.parametrize(
    "fault", ["hold_book", "checksum", "disconnect", "drop", "peer_failure"]
)
def test_recovery_wakes_only_deliberately_affected_channels(tmp_path, fault):
    class Socket:
        def __init__(self, instrument, channel):
            self.feed = SimpleNamespace(
                key=SimpleNamespace(
                    instrument_id=instrument,
                    channel=channel,
                )
            )
            self.closed = False
            self.wake = asyncio.Event()

    async def exercise():
        fixture = ControlledFixture(private_state(tmp_path / "private"))
        await fixture.fault(fault)
        fixture.sockets = {
            Socket(instrument, channel)
            for instrument in (PRIMARY, PEER)
            for channel in ("book", "trades")
        }
        restored = await fixture.fault("recover")
        affected = PEER if fault == "peer_failure" else PRIMARY
        channels = (
            {"book", "trades"} if fault in {"disconnect", "peer_failure"} else {"book"}
        )
        assert set(map(tuple, restored["fault"]["restored_channels"])) == {
            (affected, channel) for channel in channels
        }
        for socket in fixture.sockets:
            key = socket.feed.key
            assert not socket.closed
            assert socket.wake.is_set() == (
                key.instrument_id == affected and key.channel in channels
            )
            socket.wake.clear()
        await fixture.fault("recover")
        assert not any(
            socket.wake.is_set() or socket.closed for socket in fixture.sockets
        )

    asyncio.run(exercise())


@pytest.mark.parametrize("elapsed", [2.5, 30.1])
def test_recovery_requires_fresh_same_clock_book_and_nonhistory_trade(elapsed):
    report = measurement_report()
    recovery = {
        "instrument_id": PRIMARY,
        "clock_id": "native",
        "restored_mono_ns": "110000000000",
        "restored_elapsed": 10,
        "recovered_after_seconds": None,
        "invalidated_mono_ns": None,
    }
    report["recoveries"].append(recovery)

    def lane(stamp, clock="native", eligible=True):
        return {
            "eligible": eligible,
            "clock_id": clock,
            "last_observed_mono_ns": str(stamp),
        }

    for trade in (
        lane(109000000000),  # old print, even if the unaffected lane was current
        lane(111000000000, "other"),
        lane(111000000000, eligible=False),  # history/ACK cannot qualify
    ):
        record_cut(
            report,
            100,
            111.1,
            111.2,
            [
                {
                    "instrument_id": PRIMARY,
                    "book": lane(111000000000),
                    "trades": trade,
                }
            ],
        )
        assert recovery["recovered_after_seconds"] is None
    now = 110 + elapsed
    record_cut(
        report,
        100,
        now,
        now,
        [
            {
                "instrument_id": PRIMARY,
                "book": lane(int(now * 1e9)),
                "trades": lane(int(now * 1e9)),
            }
        ],
    )
    assert recovery["recovered_after_seconds"] == pytest.approx(elapsed)
    finish_report(report)
    assert any("recovery within 30s" in error for error in report["failures"]) == (
        elapsed > 30
    )


@pytest.mark.parametrize("instrument", [PRIMARY, PEER])
def test_next_same_scope_fault_keeps_earlier_restore_unproven(instrument):
    report = measurement_report()
    first = {
        "instrument_id": instrument,
        "clock_id": "native",
        "restored_mono_ns": "124000000000",
        "restored_elapsed": 24,
        "recovered_after_seconds": None,
        "invalidated_mono_ns": None,
    }
    report["recoveries"].append(first)

    def observe(now, book_ns, trade_ns):
        record_cut(
            report,
            100,
            now,
            now,
            [
                {
                    "instrument_id": instrument,
                    "book": {
                        "eligible": True,
                        "clock_id": "native",
                        "last_observed_mono_ns": str(book_ns),
                    },
                    "trades": {
                        "eligible": True,
                        "clock_id": "native",
                        "last_observed_mono_ns": str(trade_ns),
                    },
                }
            ],
        )

    # An old book plus a fresh actual print does not prove the first restore.
    observe(125.1, 123000000000, 125000000000)
    assert first["recovered_after_seconds"] is None
    other = PEER if instrument == PRIMARY else PRIMARY
    invalidate_recoveries(report, other, 126000000000)
    assert first["invalidated_mono_ns"] is None
    invalidate_recoveries(report, instrument, 128000000000)
    assert first["invalidated_mono_ns"] == "128000000000"

    # Even an in-flight poll delivered during the new fault cannot repair it.
    observe(129.1, 127000000000, 127000000000)
    assert first["recovered_after_seconds"] is None
    second = {
        **first,
        "restored_mono_ns": "130000000000",
        "restored_elapsed": 30,
        "invalidated_mono_ns": None,
    }
    report["recoveries"].append(second)
    # The second restore needs its own actual trade as well as its own book.
    observe(130.5, 130400000000, 127000000000)
    assert second["recovered_after_seconds"] is None
    observe(131.0, 130900000000, 130900000000)
    assert second["recovered_after_seconds"] == pytest.approx(1)
    assert first["recovered_after_seconds"] is None
    assert "readiness" not in first
    # Later faults neither reopen the first window nor revoke a proven one.
    invalidate_recoveries(report, instrument, 132000000000)
    assert first["invalidated_mono_ns"] == "128000000000"
    assert second["invalidated_mono_ns"] is None
    finish_report(report)
    assert report["failures"] == [
        f"recovery within 30s not proven: {instrument} after 24.000s"
        "; interrupted by next same-instrument fault"
    ]
    assert not report["passed_software_exercise"]


def test_real_self_rss_is_available_without_process_subcommands():
    if controlled_tool.sys.platform not in {"darwin", "linux"}:
        with pytest.raises(NotImplementedError, match="unsupported"):
            current_rss_bytes()
    else:
        assert current_rss_bytes() > 0


def test_linux_current_rss_uses_resident_not_virtual_pages(monkeypatch):
    monkeypatch.setattr(controlled_tool.sys, "platform", "linux")
    monkeypatch.setattr(controlled_tool.os, "sysconf", lambda name: 4096)

    def statm(path, **kwargs):
        assert path == "/proc/self/statm"
        return io.StringIO("9000 123 4 5 6 7 8\n")

    monkeypatch.setattr(controlled_tool, "open", statm, raising=False)
    assert current_rss_bytes() == 123 * 4096


def test_mach_current_rss_never_uses_resident_highwater(monkeypatch):
    class Function:
        def __init__(self, call):
            self.call = call

        def __call__(self, *args):
            return self.call(*args)

    def task_info(task, flavor, info, count):
        assert task == 123 and flavor == 20
        assert count._obj.value == 12
        info._obj.resident_size = 4096
        info._obj.resident_size_max = 65536
        return 0

    system = SimpleNamespace(
        mach_task_self=Function(lambda: 123),
        task_info=Function(task_info),
    )
    monkeypatch.setattr(controlled_tool.sys, "platform", "darwin")
    monkeypatch.setattr(controlled_tool.ctypes, "CDLL", lambda path: system)
    assert current_rss_bytes() == 4096
    system.task_info = Function(lambda *args: 5)
    with pytest.raises(OSError, match="Mach self task_info failed: 5"):
        current_rss_bytes()


def test_unsupported_rss_is_explicit_not_a_highwater_substitution(monkeypatch):
    monkeypatch.setattr(controlled_tool.sys, "platform", "unsupported")
    with pytest.raises(NotImplementedError, match="current self RSS unsupported"):
        current_rss_bytes()
