"""Real-disk, synthetic-only contracts for exact checkpoint sharing."""

import asyncio
from dataclasses import replace
from decimal import Decimal
import gzip
from hashlib import sha256
import json
import sqlite3

import pytest

from src.workstation import recording, wire
from src.workstation.book import BookCheckpoint
from src.workstation.events import Control, Gap, synthetic_envelope
from src.workstation.projection import RecordingProjection
from src.workstation.recording import (
    RecorderLimits,
    RecordingError,
    RecordingReader,
    recover_recordings,
)
from tests.test_recording import capture, fixture_message, fixture_stream, recorder_at


def _json(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def _reseal(path, *, schema=None, max_row_bytes=None):
    """Repair outer integrity evidence so tests reach inner format validation."""
    manifest = json.loads((path / "manifest.json").read_bytes())
    if schema is not None:
        manifest["schema_version"] = str(schema)
    if max_row_bytes is not None:
        manifest["limits"]["max_row_bytes"] = str(max_row_bytes)
    with sqlite3.connect(path / "index.sqlite3") as db:
        for item in manifest["files"]:
            if item["kind"] == "catalog":
                continue
            payload = (path / item["path"]).read_bytes()
            item["size_bytes"] = str(len(payload))
            item["sha256"] = sha256(payload).hexdigest()
            db.execute(
                "UPDATE files SET metadata=? WHERE path=?",
                (_json(item), item["path"]),
            )
    for item in manifest["files"]:
        if item["kind"] == "catalog":
            payload = (path / item["path"]).read_bytes()
            item["size_bytes"] = str(len(payload))
            item["sha256"] = sha256(payload).hexdigest()
    (path / "manifest.json").write_bytes(_json(manifest))


def _index(path):
    with sqlite3.connect(path / "index.sqlite3") as db:
        return {
            (delivery, stream): (relative, offset, auxiliary)
            for delivery, stream, relative, offset, auxiliary in db.execute(
                "SELECT delivery,stream,path,row_offset,aux_path FROM checkpoints"
            )
        }


def _row(path, descriptor):
    relative, offset, _ = descriptor
    return gzip.decompress((path / relative).read_bytes()).splitlines()[offset]


def _replace_row(path, descriptor, payload):
    relative, offset, _ = descriptor
    target = path / relative
    rows = gzip.decompress(target.read_bytes()).splitlines()
    rows[offset] = payload
    target.write_bytes(gzip.compress(b"\n".join(rows) + b"\n", mtime=0))


def _historical_checkpoint_table(path):
    # This is the actual schema-2 table, not a schema-version-only downgrade.
    with sqlite3.connect(path / "index.sqlite3") as db:
        db.executescript("""
            ALTER TABLE checkpoints RENAME TO new_checkpoints;
            CREATE TABLE checkpoints(delivery INTEGER, stream TEXT, path TEXT,
                row_offset INTEGER, aux_path TEXT,
                PRIMARY KEY(delivery,stream));
            INSERT INTO checkpoints
                SELECT delivery,stream,path,row_offset,aux_path FROM new_checkpoints;
            DROP TABLE new_checkpoints;
        """)
    (path / ".active-v3").rename(path / ".active")
    (path / ".active").write_bytes(b"")
    _reseal(path, schema=2)


def _shared_capture(
    root, *, extended=False, cache_bytes=32 * 1024 * 1024, cache_count=2
):
    cold, hot = fixture_stream("cold"), fixture_stream("hot")
    recorder = recorder_at(
        root,
        streams=(cold, hot),
        limits=RecorderLimits(
            checkpoint_interval_batches=1,
            checkpoint_group_count=1,
            reader_cache_count=cache_count,
            reader_cache_bytes=cache_bytes,
        ),
    )
    projection = RecordingProjection((cold, hot))
    expected = {}
    events = []

    def deliver(spec, ordinal, *, payload=None, epoch=0, lexical=False):
        raw, event = fixture_message(spec, ordinal)
        if payload is not None:
            event = synthetic_envelope(
                spec.instrument,
                payload,
                key=spec.key,
                stream_id=spec.stream_id,
                ordinal=ordinal,
                epoch=epoch,
                source_mode="ws_snapshot",
            )
        else:
            raw = replace(raw, connection_epoch=epoch)
            event = replace(event, connection_epoch=epoch, raw_ref=raw.ref())
            if lexical:
                event = replace(
                    event,
                    payload=replace(
                        event.payload,
                        changes=tuple(
                            replace(
                                change,
                                price=change.price.quantize(Decimal("0.1")),
                                quantity=change.quantity.quantize(Decimal("0.1")),
                            )
                            for change in event.payload.changes
                        ),
                    ),
                )
            recorder.append_raw(raw)
        recorder.append_events((event,))
        projection.apply_events((event,))
        events.append((event,))
        for checkpoint in projection.checkpoints():
            expected[ordinal, str(checkpoint.stream_id)] = (
                wire.dumps(checkpoint, canonical=False),
                projection.checkpoint_state(),
            )

    deliver(cold, 1)
    for ordinal in (2, 3, 4):
        deliver(hot, ordinal)
    if extended:
        deliver(cold, 5, lexical=True)
        deliver(cold, 6, payload=Gap("synthetic_continuity_loss"))
        deliver(cold, 7, payload=Control("source_change"), epoch=1)
        deliver(cold, 8, epoch=1, lexical=True)
        deliver(hot, 9)
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    assert manifest.schema_version == 3
    return recorder.path, expected, events


def test_real_sharing_preserves_lexical_quality_epoch_and_auxiliary_state(tmp_path):
    path, expected, events = _shared_capture(
        tmp_path, extended=True, cache_count=RecorderLimits().reader_cache_count
    )
    descriptors = _index(path)
    anchor = _row(path, descriptors[1, "cold"])
    for delivery in (2, 3, 4):
        assert wire.loads(
            _row(path, descriptors[delivery, "cold"]), tuple[int, int, bytes]
        ) == (delivery, 1, sha256(anchor).digest())
    for delivery in (5, 6, 8):
        position, _ = wire.loads(
            _row(path, descriptors[delivery, "cold"]), tuple[int, BookCheckpoint]
        )
        assert position == delivery
    with RecordingReader(path) as reader:
        reader.verify()
        assert [batch.events for batch in reader.iter_batches()] == events
        checkpoints = {
            (item.delivery_index, str(item.checkpoint.stream_id)): item
            for item in reader.iter_checkpoints()
        }
        assert {
            key: (wire.dumps(item.checkpoint, canonical=False), item.observer_state)
            for key, item in checkpoints.items()
        } == expected
        original = checkpoints[1, "cold"].checkpoint.book
        lexical = checkpoints[5, "cold"].checkpoint.book
        invalid = checkpoints[6, "cold"].checkpoint.book
        renewed = checkpoints[8, "cold"].checkpoint.book
        assert original is not None and lexical is not None
        assert invalid is not None and renewed is not None
        assert original.bids == lexical.bids == invalid.bids == renewed.bids
        assert str(original.bids[0].price) == "99.00"
        assert str(lexical.bids[0].price) == "99.0"
        assert str(original.bids[0].quantity) == "1.000"
        assert str(lexical.bids[0].quantity) == "1.0"
        assert lexical.quality.integrity == "valid"
        assert invalid.quality.integrity != "valid"
        assert renewed.connection_epoch == 1
        assert checkpoints[9, "cold"].checkpoint == checkpoints[8, "cold"].checkpoint
        # Reprime verified history without evicting distinct bodies for one stream.
        reader.verify()
        for delivery in (4, 9, 6, 9):
            assert {
                (item.delivery_index, str(item.checkpoint.stream_id)): (
                    wire.dumps(item.checkpoint, canonical=False),
                    item.observer_state,
                )
                for item in reader.iter_checkpoints(before_delivery=delivery)
            } == {key: value for key, value in expected.items() if key[0] <= delivery}


def test_explicit_checkpoint_is_full_and_collision_keeps_first_exact_row(tmp_path):
    cold, hot = fixture_stream("cold"), fixture_stream("hot")
    recorder = recorder_at(tmp_path, streams=(cold, hot))
    projection = RecordingProjection((cold, hot))
    raw, event = fixture_message(cold)
    recorder.append_raw(raw)
    recorder.append_events((event,))
    projection.apply_events((event,))
    (checkpoint,) = projection.checkpoints()
    first_state = projection.checkpoint_state()
    recorder.append_checkpoint(checkpoint, observer_state=first_state)
    recorder.append_checkpoint(
        replace(checkpoint, config_hash="conflicting-explicit-checkpoint"),
        observer_state=b"conflicting auxiliary bytes",
    )
    raw, event = fixture_message(hot, 2)
    recorder.append_raw(raw)
    recorder.append_events((event,))
    projection.apply_events((event,))
    second_state = projection.checkpoint_state()
    recorder.append_checkpoint(checkpoint, observer_state=second_state)
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    descriptors = _index(recorder.path)
    for delivery in (1, 2):
        assert _row(recorder.path, descriptors[delivery, "cold"]) == wire.dumps(
            (delivery, checkpoint), canonical=False
        )
    with RecordingReader(recorder.path) as reader:
        items = {
            item.delivery_index: item
            for item in reader.iter_checkpoints()
            if item.checkpoint.stream_id == cold.stream_id
        }
        assert wire.dumps(items[1].checkpoint, canonical=False) == wire.dumps(
            checkpoint, canonical=False
        )
        assert items[1].observer_state == first_state
        assert items[2].observer_state == second_state
        assert first_state != second_state


@pytest.mark.parametrize(
    "fault",
    [
        "same_delivery",
        "future",
        "missing",
        "missing_index",
        "chain",
        "cycle",
        "wrong_stream",
        "digest",
        "digest_width",
        "position",
        "anchor_position",
        "offset",
    ],
)
def test_resealed_reference_faults_fail_closed(tmp_path, fault):
    path, _, _ = _shared_capture(tmp_path)
    descriptors = _index(path)
    target = descriptors[4, "cold"]
    anchor = _row(path, descriptors[1, "cold"])
    position, prior, digest = 4, 1, sha256(anchor).digest()
    if fault == "same_delivery":
        prior = 4
    elif fault == "future":
        target = descriptors[2, "hot"]
        position, prior = 2, 3
        digest = sha256(_row(path, descriptors[3, "hot"])).digest()
    elif fault == "missing":
        prior = 0
    elif fault == "missing_index":
        with sqlite3.connect(path / "index.sqlite3") as db:
            db.execute("DELETE FROM checkpoints WHERE delivery=1 AND stream='cold'")
    elif fault in ("chain", "cycle"):
        if fault == "cycle":
            _replace_row(
                path,
                descriptors[2, "cold"],
                wire.dumps((2, 4, b"x" * 32), canonical=False),
            )
        prior = 2
        digest = sha256(_row(path, descriptors[2, "cold"])).digest()
    elif fault == "wrong_stream":
        _, checkpoint = wire.loads(
            _row(path, descriptors[2, "hot"]), tuple[int, BookCheckpoint]
        )
        anchor = wire.dumps((1, checkpoint), canonical=False)
        _replace_row(path, descriptors[1, "cold"], anchor)
        digest = sha256(anchor).digest()
    elif fault == "digest":
        digest = bytes([digest[0] ^ 1]) + digest[1:]
    elif fault == "digest_width":
        digest = digest[:-1]
    elif fault == "position":
        position = 3
    elif fault == "anchor_position":
        _, checkpoint = wire.loads(anchor, tuple[int, BookCheckpoint])
        anchor = wire.dumps((0, checkpoint), canonical=False)
        _replace_row(path, descriptors[1, "cold"], anchor)
        digest = sha256(anchor).digest()
    elif fault == "offset":
        with sqlite3.connect(path / "index.sqlite3") as db:
            db.execute(
                "UPDATE checkpoints SET row_offset=999 "
                "WHERE delivery=1 AND stream='cold'"
            )
    _replace_row(path, target, wire.dumps((position, prior, digest), canonical=False))
    _reseal(path)
    with pytest.raises(RecordingError):
        RecordingReader(path)


def test_resealed_reference_cannot_skip_same_stream_delivery(tmp_path):
    low, advancing, high = (fixture_stream(name) for name in ("L", "A", "H"))
    recorder = recorder_at(
        tmp_path,
        streams=(low, advancing, high),
        limits=RecorderLimits(
            checkpoint_interval_batches=1,
            checkpoint_group_count=3,
        ),
    )
    for spec, ordinal in (
        (low, 1),
        (advancing, 2),
        (high, 5),
        (advancing, 3),
        (high, 4),
    ):
        raw, event = fixture_message(spec, ordinal)
        recorder.append_raw(raw)
        recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    path = recorder.path
    descriptors = _index(path)
    with RecordingReader(path) as reader:
        checkpoints = {
            (item.delivery_index, str(item.checkpoint.stream_id)): item
            for item in reader.iter_checkpoints()
        }
    assert checkpoints[2, "A"].checkpoint.ordinal == 2
    assert checkpoints[5, "A"].checkpoint.ordinal == 3
    assert checkpoints[5, "H"].checkpoint.ordinal == 5
    assert checkpoints[4, "A"].observer_state == checkpoints[5, "A"].observer_state
    assert checkpoints[3, "A"].observer_state != checkpoints[5, "A"].observer_state
    target = descriptors[5, "A"]
    origin = _row(path, descriptors[2, "A"])
    assert wire.loads(_row(path, target), tuple[int, int, bytes]) == (
        5,
        4,
        sha256(_row(path, descriptors[4, "A"])).digest(),
    )
    group = next(item for item in manifest.files if item.path == target[0])
    assert (
        group.row_count,
        group.first_ordinal,
        group.last_ordinal,
        group.first_delivery,
        group.last_delivery,
    ) == (3, 1, 5, 5, 5)
    _replace_row(
        path, target, wire.dumps((5, 2, sha256(origin).digest()), canonical=False)
    )
    with sqlite3.connect(path / "index.sqlite3") as db:
        db.execute(
            "UPDATE checkpoints SET aux_path=? WHERE delivery=5",
            (descriptors[3, "A"][2],),
        )
    # L1 and H5 mask the rollback from A3 to A2 in the group's range.
    # D4 still indexes the original D5 auxiliary file, so none is orphaned.
    forged_ordinals = [
        checkpoints[5, "L"].checkpoint.ordinal,
        checkpoints[2, "A"].checkpoint.ordinal,
        checkpoints[5, "H"].checkpoint.ordinal,
    ]
    assert (min(forged_ordinals), max(forged_ordinals)) == (
        group.first_ordinal,
        group.last_ordinal,
    )
    _reseal(path)
    with pytest.raises(RecordingError):
        RecordingReader(path)
    with RecordingReader(path, verify=False) as reader:
        with pytest.raises(RecordingError):
            list(reader.iter_checkpoints())


def test_resealed_duplicate_checkpoint_key_across_files_is_rejected(tmp_path):
    path, _, _, _ = capture(tmp_path)
    descriptor = next(iter(_index(path).values()))
    manifest = json.loads((path / "manifest.json").read_bytes())
    original = next(item for item in manifest["files"] if item["path"] == descriptor[0])
    duplicate = dict(original, path="checkpoints/duplicate.jsonl.gz")
    (path / duplicate["path"]).write_bytes((path / original["path"]).read_bytes())
    manifest["files"].append(duplicate)
    manifest["checkpoint_count"] = str(int(manifest["checkpoint_count"]) + 1)
    catalog = next(item for item in manifest["files"] if item["kind"] == "catalog")
    catalog["row_count"] = str(int(catalog["row_count"]) + 1)
    with sqlite3.connect(path / "index.sqlite3") as db:
        db.executescript("""
            ALTER TABLE checkpoints RENAME TO unique_checkpoints;
            CREATE TABLE checkpoints(delivery INTEGER, stream TEXT, path TEXT,
                row_offset INTEGER, aux_path TEXT);
            INSERT INTO checkpoints SELECT * FROM unique_checkpoints;
            DROP TABLE unique_checkpoints;
        """)
        db.execute(
            "INSERT INTO checkpoints SELECT delivery,stream,?,row_offset,aux_path "
            "FROM checkpoints",
            (duplicate["path"],),
        )
        db.execute(
            "INSERT INTO files(path,metadata) VALUES (?,?)",
            (duplicate["path"], _json(duplicate)),
        )
    (path / "manifest.json").write_bytes(_json(manifest))
    _reseal(path)
    with pytest.raises(RecordingError):
        RecordingReader(path)


def test_resealed_reference_outside_sqlite_integer_range_is_quarantined(tmp_path):
    path, _, _ = _shared_capture(tmp_path)
    descriptor = _index(path)[4, "cold"]
    position, origin = 2**63 + 2048, 2**63
    with sqlite3.connect(path / "index.sqlite3") as db:
        db.execute(
            "UPDATE checkpoints SET delivery=? WHERE delivery=4 AND stream='cold'",
            (float(position),),
        )
    _replace_row(
        path, descriptor, wire.dumps((position, origin, b"x" * 32), canonical=False)
    )
    _reseal(path)
    before = {
        item.relative_to(path): item.read_bytes()
        for item in path.rglob("*")
        if item.is_file()
    }
    with pytest.raises(RecordingError):
        RecordingReader(path)
    (recovered,) = recover_recordings(tmp_path)
    assert recovered.name.startswith(f"quarantine-{path.name}-")
    assert not path.exists()
    assert {
        item.relative_to(recovered): item.read_bytes()
        for item in recovered.rglob("*")
        if item.is_file()
    } == before


def test_manifest_whitespace_at_size_bound_and_one_byte_over(tmp_path, monkeypatch):
    path, manifest, _, _ = capture(tmp_path)
    target = path / "manifest.json"
    payload = target.read_bytes()
    bound = 384 * 1024
    monkeypatch.setattr(recording, "_MANIFEST_LIMIT", bound)
    target.write_bytes(payload + b" " * (bound - len(payload)))
    with RecordingReader(path) as reader:
        reader.verify()
        assert reader.manifest == manifest
    with target.open("ab") as handle:
        handle.write(b" ")
    with pytest.raises(RecordingError, match="oversized manifest"):
        RecordingReader(path)


@pytest.mark.parametrize("cache_bytes", [1, 32 * 1024 * 1024])
def test_referenced_full_row_symlink_is_rechecked_after_warming(tmp_path, cache_bytes):
    path, _, _ = _shared_capture(tmp_path / "captures", cache_bytes=cache_bytes)
    descriptors = _index(path)
    with RecordingReader(path) as reader:
        assert any(item.delivery_index == 4 for item in reader.iter_checkpoints())
        assert reader._checkpoint_cache.used_bytes <= cache_bytes
        assert len(reader._checkpoint_cache.entries) <= 2
        target = path / descriptors[1, "cold"][0]
        outside = tmp_path / "identical-full-row.gz"
        outside.write_bytes(target.read_bytes())
        target.unlink()
        target.symlink_to(outside)
        with pytest.raises(RecordingError, match="symlink"):
            next(reader.iter_checkpoints())
        with pytest.raises(RecordingError, match="symlink"):
            reader.verify()


def test_historical_schema_two_reopens_and_recovers_without_session_rewrite(tmp_path):
    path, _, raw, event = capture(tmp_path)
    _historical_checkpoint_table(path)
    assert (path / ".active").is_file()
    assert (path / ".active").read_bytes() == b""
    assert not (path / ".active-v3").exists()
    descriptor = next(iter(_index(path).values()))
    position, checkpoint = wire.loads(
        _row(path, descriptor), tuple[int, BookCheckpoint]
    )
    assert position == 1
    before = {
        item.relative_to(path): item.read_bytes()
        for item in path.rglob("*")
        if item.is_file()
    }
    for _ in range(2):
        with RecordingReader(path) as reader:
            reader.verify()
            assert reader.manifest.schema_version == 2
            assert list(reader.iter_raw()) == [raw]
            assert [batch.events for batch in reader.iter_batches()] == [(event,)]
            (item,) = reader.iter_checkpoints()
            assert item.checkpoint == checkpoint
        assert recover_recordings(tmp_path) == ()
    assert {
        item.relative_to(path): item.read_bytes()
        for item in path.rglob("*")
        if item.is_file()
    } == before


@pytest.mark.parametrize("malformed", [False, True])
def test_schema_two_never_accepts_reference_rows(tmp_path, malformed):
    path, _, _ = _shared_capture(tmp_path)
    if malformed:
        _replace_row(path, _index(path)[4, "cold"], wire.dumps((4, 1), canonical=False))
    _historical_checkpoint_table(path)
    with pytest.raises(RecordingError):
        RecordingReader(path)


@pytest.mark.parametrize("kind", ["checkpoint", "raw"])
@pytest.mark.parametrize("tail", ["concatenated", "truncated", "crc", "garbage"])
def test_gzip_members_validate_short_members_and_entire_tail(tmp_path, kind, tail):
    path, manifest, raw, event = capture(tmp_path)
    target = path / next(item.path for item in manifest.files if item.kind == kind)
    payload = gzip.decompress(target.read_bytes())
    compressed = b"".join(
        gzip.compress(part, mtime=0)
        for part in (payload[:1], payload[1:7], payload[7:], b"")
    )
    if tail == "truncated":
        compressed = compressed[:-1]
    elif tail == "crc":
        compressed = compressed[:-8] + bytes([compressed[-8] ^ 1]) + compressed[-7:]
    elif tail == "garbage":
        compressed += b"invalid trailing member"
    target.write_bytes(compressed)
    if kind == "raw":
        with sqlite3.connect(path / "index.sqlite3") as db:
            db.execute("UPDATE raw SET length=?", (len(compressed),))
    _reseal(path)
    if tail == "concatenated":
        with RecordingReader(path) as reader:
            assert list(reader.iter_raw()) == [raw]
            assert [batch.events for batch in reader.iter_batches()] == [(event,)]
            (checkpoint,) = reader.iter_checkpoints()
            assert checkpoint.delivery_index == 1
    else:
        with pytest.raises(RecordingError, match="gzip"):
            RecordingReader(path)


@pytest.mark.parametrize("kind", ["checkpoint", "checkpoint_aux", "raw"])
def test_resealed_invalid_deflate_is_quarantined_without_rewriting(tmp_path, kind):
    path, manifest, _, _ = capture(tmp_path)
    target = path / next(item.path for item in manifest.files if item.kind == kind)
    compressed = bytearray(target.read_bytes())
    # BFINAL=1, BTYPE=3 is a reserved DEFLATE block type, not a CRC/tail error.
    compressed[10] = 7
    target.write_bytes(compressed)
    _reseal(path)
    before = {
        item.relative_to(path): item.read_bytes()
        for item in path.rglob("*")
        if item.is_file()
    }
    with pytest.raises(RecordingError, match="gzip"):
        RecordingReader(path)
    (recovered,) = recover_recordings(tmp_path)
    assert recovered.name.startswith(f"quarantine-{path.name}-")
    assert not path.exists()
    assert {
        item.relative_to(recovered): item.read_bytes()
        for item in recovered.rglob("*")
        if item.is_file()
    } == before


@pytest.mark.parametrize("delta", [-1, 1])
def test_indexed_gzip_short_read_is_not_a_complete_row(tmp_path, delta):
    path, _, _, _ = capture(tmp_path)
    with sqlite3.connect(path / "index.sqlite3") as db:
        db.execute("UPDATE raw SET length=length+?", (delta,))
    _reseal(path)
    with pytest.raises(RecordingError, match="truncated"):
        RecordingReader(path)


@pytest.mark.parametrize("delta", [0, -1])
def test_checkpoint_decompressed_bound_includes_newline(tmp_path, delta):
    path, _, _, _ = capture(tmp_path)
    descriptor = next(iter(_index(path).values()))
    bound = len(_row(path, descriptor)) + 1
    _reseal(path, max_row_bytes=bound + delta)
    if delta == 0:
        with RecordingReader(path) as reader:
            (item,) = reader.iter_checkpoints()
            assert item.delivery_index == 1
    else:
        with pytest.raises(RecordingError, match="oversized decompressed row"):
            RecordingReader(path)


@pytest.mark.parametrize("delta", [0, -1])
def test_reference_bound_counts_delivery_digit_growth_and_newline(tmp_path, delta):
    cold, hot = fixture_stream("cold-" + "c" * 256), fixture_stream("hot")
    raw, first = fixture_message(cold)
    events = [(first,)] + [
        (
            synthetic_envelope(
                hot.instrument,
                Control("clock_tick"),
                key=hot.key,
                stream_id=hot.stream_id,
                ordinal=delivery,
                source_mode="ws_snapshot",
            ),
        )
        for delivery in range(2, 11)
    ]

    def record(root, max_row_bytes):
        recorder = recorder_at(
            root,
            streams=(cold, hot),
            limits=RecorderLimits(
                max_row_bytes=max_row_bytes,
                checkpoint_interval_batches=1,
                checkpoint_group_count=1,
            ),
        )
        recorder.append_raw(raw)
        for batch in events:
            recorder.append_events(batch)
        return recorder.path, asyncio.run(recorder.finalize())

    path, manifest = record(tmp_path / "larger", 1024 * 1024)
    assert manifest.complete, manifest.incomplete_reasons
    assert manifest.schema_version == 3
    descriptors = _index(path)
    anchor = _row(path, descriptors[1, str(cold.stream_id)])
    _, checkpoint = wire.loads(anchor, tuple[int, BookCheckpoint])
    logical = wire.dumps((10, checkpoint), canonical=False) + b"\n"
    assert len(logical) == len(anchor) + 2
    reference = _row(path, descriptors[10, str(cold.stream_id)])
    assert wire.loads(reference, tuple[int, int, bytes]) == (
        10,
        1,
        sha256(anchor).digest(),
    )
    bound = len(logical) + delta
    assert len(reference) + 1 < bound
    with RecordingReader(path) as reader:
        expected = list(reader.iter_checkpoints())
        assert [batch.events for batch in reader.iter_batches()] == events
    # No other logical row, physical group, auxiliary state or input can
    # explain refusal: only the unchanged cold checkpoint at delivery 10 grows.
    assert all(
        len(wire.dumps((item.delivery_index, item.checkpoint), canonical=False)) + 1
        <= bound
        for item in expected
        if (item.delivery_index, item.checkpoint.stream_id) != (10, cold.stream_id)
    )
    assert all(
        len(gzip.decompress((path / item.path).read_bytes())) <= bound
        for item in manifest.files
        if item.kind in ("raw", "checkpoint", "checkpoint_aux")
    )
    assert all(len(wire.dumps(batch, canonical=False)) <= bound for batch in events)

    bounded, result = record(tmp_path / "bounded", bound)
    if delta == 0:
        assert result.complete, result.incomplete_reasons
        with RecordingReader(bounded) as reader:
            assert list(reader.iter_checkpoints()) == expected
            assert [batch.events for batch in reader.iter_batches()] == events
    else:
        assert not result.complete
        assert any(
            "oversized checkpoint" in reason for reason in result.incomplete_reasons
        )
        with pytest.raises(RecordingError, match="incomplete"):
            RecordingReader(bounded)

    # Independently constrain an otherwise complete, valid larger capture:
    # a writer's incomplete flag must not be the reader's reason for refusal.
    _reseal(path, max_row_bytes=bound)
    if delta == 0:
        with RecordingReader(path) as reader:
            assert list(reader.iter_checkpoints()) == expected
    else:
        with pytest.raises(RecordingError, match="oversized checkpoint"):
            RecordingReader(path)


@pytest.mark.parametrize(
    "tail", ["single", "concatenated", "over_bound", "crc", "truncated"]
)
def test_large_gzip_ingestion_checks_final_byte_and_last_member(tmp_path, tail):
    raw, event = fixture_message(fixture_stream())
    raw = replace(raw, payload=b"synthetic" * (40 * 1024), payload_sha256="")
    event = replace(event, raw_ref=raw.ref())
    payload = wire.dumps(raw, canonical=False) + b"\n"
    bound = len(payload)
    assert bound > 64 * 1024 + 256 * 1024
    recorder = recorder_at(tmp_path, limits=RecorderLimits(max_row_bytes=bound))
    recorder.append_raw(raw)
    recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    assert manifest.complete, manifest.incomplete_reasons
    target = recorder.path / next(
        item.path for item in manifest.files if item.kind == "raw"
    )
    assert gzip.decompress(target.read_bytes()) == payload
    if tail != "single":
        # Cross both ingestion chunk sizes before a final LF-only member.
        compressed = b"".join(
            gzip.compress(part, mtime=0)
            for part in (payload[: 64 * 1024], payload[64 * 1024 : -1], payload[-1:])
        )
        if tail == "crc":
            compressed = compressed[:-8] + bytes([compressed[-8] ^ 1]) + compressed[-7:]
        elif tail == "truncated":
            compressed = compressed[:-1]
        target.write_bytes(compressed)
        with sqlite3.connect(recorder.path / "index.sqlite3") as db:
            db.execute("UPDATE raw SET length=?", (len(compressed),))
    _reseal(recorder.path, max_row_bytes=bound - (tail == "over_bound"))
    if tail in ("single", "concatenated"):
        with RecordingReader(recorder.path) as reader:
            assert list(reader.iter_raw()) == [raw]
            assert reader.raw_frame(raw.stream_id, raw.ingest_ordinal) == raw
            assert [batch.events for batch in reader.iter_batches()] == [(event,)]
    else:
        message = "oversized decompressed row" if tail == "over_bound" else "gzip"
        with pytest.raises(RecordingError, match=message):
            RecordingReader(recorder.path)


@pytest.mark.parametrize("delta", [0, -1])
def test_writer_checkpoint_bound_matches_reader_bound(tmp_path, delta):
    baseline, _, _, _ = capture(tmp_path / "baseline")
    bound = len(_row(baseline, next(iter(_index(baseline).values())))) + 1
    recorder = recorder_at(
        tmp_path / "bounded", limits=RecorderLimits(max_row_bytes=bound + delta)
    )
    raw, event = fixture_message(fixture_stream())
    recorder.append_raw(raw)
    recorder.append_events((event,))
    manifest = asyncio.run(recorder.finalize())
    if delta == 0:
        assert manifest.complete, manifest.incomplete_reasons
        with RecordingReader(recorder.path) as reader:
            assert [batch.events for batch in reader.iter_batches()] == [(event,)]
            (item,) = reader.iter_checkpoints()
            assert item.delivery_index == 1
    else:
        assert not manifest.complete
        assert any(
            "oversized checkpoint" in reason for reason in manifest.incomplete_reasons
        )
        with pytest.raises(RecordingError, match="incomplete"):
            RecordingReader(recorder.path)
