"""Durable creation evidence is distinct from historical accounting archives."""

from contextlib import closing
from dataclasses import replace
from decimal import Decimal, localcontext
import json
import sqlite3

import pytest

from src.workstation import paper
from src.workstation.book import BookReducer
from src.workstation.costs import FeeSchedule
from src.workstation.events import (
    BookUpdate,
    LevelChange,
    SubscriptionKey,
    synthetic_envelope,
)
from src.workstation.instruments import synthetic_instrument
from src.workstation.paper import (
    PaperCommand,
    PaperConfig,
    PaperEngine,
    PaperError,
    PaperFee,
    PaperRun,
    PaperSnapshot,
    PaperStore,
    _baseline_digest,
    _encode,
)
from src.workstation.quality import ClockReading
from src.workstation.recording import StreamSpec


@pytest.fixture
def evidence():
    instrument = synthetic_instrument()
    key = SubscriptionKey.for_instrument(instrument, depth=10)
    event = synthetic_envelope(
        instrument,
        BookUpdate(
            "snapshot",
            (
                LevelChange("bid", Decimal("99.00"), Decimal("2.000")),
                LevelChange("ask", Decimal("100.00"), Decimal("1.000")),
            ),
            10,
        ),
        key=key,
        mono_ns=100,
    )
    reducer = BookReducer(instrument, key, segment_id="synthetic-segment")
    book = reducer.apply((event,)).book
    assert book is not None
    run = PaperRun(
        "run-one",
        "synthetic:storage",
        PaperConfig((), ()),
        ClockReading(event.clock_id, 100, event.receive_wall_ns),
        1,
        0,
        instruments=(instrument,),
    )
    return run, key, book


def snapshot(run):
    return PaperSnapshot(run, run.delivery_index, run.created_at, (), (), (), (), ())


def legacy_database(path, run):
    """Create the actual old schema, not a v3 database with a lowered pragma."""
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(
            "CREATE TABLE runs (run_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, "
            "revision INTEGER NOT NULL, payload BLOB NOT NULL);"
            "CREATE TABLE commands (run_id TEXT NOT NULL REFERENCES runs(run_id), "
            "sequence INTEGER NOT NULL, payload BLOB NOT NULL, "
            "PRIMARY KEY(run_id,sequence));"
            "CREATE INDEX paper_source ON runs(source_id);"
            "CREATE TABLE archives (run_id TEXT PRIMARY KEY REFERENCES runs(run_id), "
            "revision INTEGER NOT NULL, delivery_index TEXT NOT NULL, "
            "clock_id TEXT NOT NULL, mono_ns TEXT NOT NULL, payload BLOB NOT NULL);"
            "PRAGMA user_version=2;"
        )
        db.execute(
            "INSERT INTO runs VALUES(?,?,?,?)",
            (run.run_id, run.source_id, 0, _encode(run)),
        )
        db.execute(
            "INSERT INTO archives VALUES(?,?,?,?,?,?)",
            (
                run.run_id,
                0,
                str(run.delivery_index),
                run.created_at.clock_id,
                str(run.created_at.mono_ns),
                _encode(snapshot(run)),
            ),
        )


def test_real_v2_read_only_and_migration_preserve_historical_rows(tmp_path, evidence):
    run, _, _ = evidence
    path = tmp_path / "paper.sqlite"
    legacy_database(path, run)
    before = path.read_bytes()
    reader = PaperStore(path, read_only=True)
    try:
        assert reader.list_run_summaries()[0].run_id == run.run_id
        assert reader.archived_snapshot(run.run_id).run == run
        with pytest.raises(PaperError, match="^paper_run_baseline_unavailable$"):
            reader._load(run.run_id)
    finally:
        reader.close()
    assert path.read_bytes() == before
    with closing(sqlite3.connect(path)) as db, db:
        old_runs = db.execute("SELECT * FROM runs").fetchall()
        old_archives = db.execute("SELECT * FROM archives").fetchall()
    store = PaperStore(path)
    try:
        assert store._db.execute("PRAGMA user_version").fetchone() == (3,)
        assert store._db.execute("SELECT * FROM runs").fetchall() == old_runs
        assert store._db.execute("SELECT * FROM archives").fetchall() == old_archives
        assert store._db.execute("SELECT * FROM run_baselines").fetchall() == []
        with pytest.raises(PaperError, match="^paper_run_baseline_unavailable$"):
            store._load(run.run_id)
        assert store.archived_snapshot(run.run_id).run == run
    finally:
        store.close()


@pytest.mark.parametrize("active", [False, True])
def test_explicit_empty_baseline_survives_reopen(tmp_path, evidence, active):
    run, key, _ = evidence
    baseline = ((key,) if active else (), ())
    path = tmp_path / "paper.sqlite"
    store = PaperStore(path)
    try:
        store._create(run, baseline)
    finally:
        store.close()
    store = PaperStore(path)
    try:
        assert store._load(run.run_id) == (run, (), baseline)
    finally:
        store.close()


def test_baseline_insert_failure_rolls_back_run_without_touching_archive(
    tmp_path, evidence
):
    run, key, book = evidence
    store = PaperStore(tmp_path / "paper.sqlite")
    try:
        store._create(run, ((key,), (book,)))
        assert store._archive(snapshot(run))
        archives = store._db.execute("SELECT * FROM archives").fetchall()
        store._db.execute(
            "CREATE TRIGGER fail_baseline BEFORE INSERT ON run_baselines "
            "BEGIN SELECT RAISE(ABORT, 'injected baseline failure'); END"
        )
        with pytest.raises(sqlite3.IntegrityError, match="injected baseline failure"):
            store._create(replace(run, run_id="run-two"), ((key,), ()))
        assert store.list_run_summaries()[0].run_id == run.run_id
        assert store._db.execute(
            "SELECT run_id FROM runs ORDER BY run_id"
        ).fetchall() == [(run.run_id,)]
        assert store._load(run.run_id) == (run, (), ((key,), (book,)))
        assert store._db.execute("SELECT * FROM archives").fetchall() == archives
    finally:
        store.close()


@pytest.mark.parametrize(
    "damage",
    ["swapped", "payload", "digest", "source_column", "run_identity", "run_config"],
)
def test_swapped_and_torn_evidence_fails_closed(tmp_path, evidence, damage):
    run, key, book = evidence
    store = PaperStore(tmp_path / "paper.sqlite")
    try:
        store._create(run, ((key,), (book,)))
        other = replace(run, run_id="run-two")
        store._create(other, ((key,), ()))
        assert store._archive(snapshot(run))
        archives = store._db.execute("SELECT * FROM archives").fetchall()
        with store._db:
            if damage == "swapped":
                payload, digest = store._db.execute(
                    "SELECT payload,digest FROM run_baselines WHERE run_id=?",
                    (other.run_id,),
                ).fetchone()
                store._db.execute(
                    "UPDATE run_baselines SET payload=?,digest=? WHERE run_id=?",
                    (payload, digest, run.run_id),
                )
            elif damage == "payload":
                store._db.execute(
                    "UPDATE run_baselines SET payload=? WHERE run_id=?",
                    (_encode(((key,), ())), run.run_id),
                )
            elif damage == "digest":
                store._db.execute(
                    "UPDATE run_baselines SET digest=? WHERE run_id=?",
                    ("0" * 64, run.run_id),
                )
            elif damage == "source_column":
                store._db.execute(
                    "UPDATE runs SET source_id=? WHERE run_id=?",
                    ("another-source", run.run_id),
                )
            else:
                changed = (
                    replace(run, run_id="another-run")
                    if damage == "run_identity"
                    else replace(run, config=replace(run.config, feed_latency_ns=1))
                )
                store._db.execute(
                    "UPDATE runs SET payload=? WHERE run_id=?",
                    (_encode(changed), run.run_id),
                )
        with pytest.raises(PaperError, match="^paper_run_baseline_invalid$"):
            store._load(run.run_id)
        assert store._db.execute("SELECT * FROM archives").fetchall() == archives
    finally:
        store.close()


def test_exact_lexical_evidence_survives_revision_and_archive_updates(
    tmp_path, evidence
):
    run, key, book = evidence
    path = tmp_path / "paper.sqlite"
    baseline = ((key,), (book,))
    store = PaperStore(path)
    try:
        store._create(run, baseline)
        evidence_row = store._db.execute("SELECT * FROM run_baselines").fetchone()
        assert b'"100.00"' in evidence_row[1]
        assert b'"1.000"' in evidence_row[1]
        command = PaperCommand(
            1, "cancel", "order-one", run.created_at, run.delivery_index
        )
        store._append(run, command)
        current = replace(run, revision=1)
        assert store._archive(snapshot(current))
        archives = store._db.execute("SELECT * FROM archives").fetchall()
        assert store._load(run.run_id) == (current, (command,), baseline)
        assert (
            store._db.execute("SELECT * FROM run_baselines").fetchone() == evidence_row
        )
        assert store._db.execute("SELECT * FROM archives").fetchall() == archives
    finally:
        store.close()
    store = PaperStore(path, read_only=True)
    try:
        loaded = store._load(run.run_id)[2][1][0]
        assert str(loaded.asks[0].price) == "100.00"
        assert str(loaded.asks[0].quantity) == "1.000"
        assert _encode(loaded) == _encode(book)
        assert store._db.execute("SELECT * FROM archives").fetchall() == archives
    finally:
        store.close()


@pytest.mark.parametrize("capitals", [0, 1])
@pytest.mark.parametrize("damage", ["fee_value", "fee_scale", "book_scale", "revision"])
def test_configured_baseline_roundtrips_across_decimal_contexts(
    tmp_path, evidence, capitals, damage
):
    run, key, book = evidence
    instrument = run.instruments[0]
    fee = FeeSchedule(
        Decimal("0.00000001"),
        provenance="explicit synthetic fee",
        asof_wall_ns=1,
    )
    config = replace(run.config, fees=(PaperFee(instrument.instrument_id, fee),))
    stream = StreamSpec(
        "synthetic-stream", instrument, key, "fixture-v1", "fixture-config"
    )
    path = tmp_path / "paper.sqlite"
    with closing(PaperStore(path)) as store:
        engine = PaperEngine((stream,), store, run.source_id)
        with localcontext() as context:
            context.capitals = capitals
            run_id = engine.configure(
                config, now=run.created_at, delivery_index=0, books=(book,)
            )
        run_payload = store._db.execute(
            "SELECT payload FROM runs WHERE run_id=?", (run_id,)
        ).fetchone()[0]
        evidence_row = store._db.execute(
            "SELECT payload,digest FROM run_baselines WHERE run_id=?", (run_id,)
        ).fetchone()
        assert (b'"1E-8"' if capitals else b'"1e-8"') in run_payload
        assert b'"100.00"' in evidence_row[0]
        assert b'"1.000"' in evidence_row[0]

    with closing(PaperStore(path)) as store, localcontext() as context:
        context.capitals = 1 - capitals
        loaded_run, commands, baseline = store._load(run_id)
        assert commands == ()
        assert baseline == ((key,), (book,))
        assert loaded_run.config.fees[0].schedule.rate.as_tuple() == fee.rate.as_tuple()
        assert baseline[1][0].asks[0].price.as_tuple() == Decimal("100.00").as_tuple()
        assert baseline[1][0].asks[0].quantity.as_tuple() == Decimal("1.000").as_tuple()
        assert (
            store._db.execute(
                "SELECT payload FROM runs WHERE run_id=?", (run_id,)
            ).fetchone()[0]
            == run_payload
        )
        assert (
            store._db.execute(
                "SELECT payload,digest FROM run_baselines WHERE run_id=?", (run_id,)
            ).fetchone()
            == evidence_row
        )

        with store._db:
            if damage == "book_scale":
                changed_book = replace(
                    book,
                    asks=(replace(book.asks[0], quantity=Decimal("1.00")),),
                )
                store._db.execute(
                    "UPDATE run_baselines SET payload=? WHERE run_id=?",
                    (_encode(((key,), (changed_book,))), run_id),
                )
            else:
                if damage == "revision":
                    changed_run = replace(loaded_run, revision=1)
                else:
                    changed_fee = replace(
                        fee,
                        rate=Decimal(
                            "0.00000002" if damage == "fee_value" else "0.000000010"
                        ),
                    )
                    changed_run = replace(
                        loaded_run,
                        config=replace(
                            config,
                            fees=(PaperFee(instrument.instrument_id, changed_fee),),
                        ),
                    )
                store._db.execute(
                    "UPDATE runs SET payload=? WHERE run_id=?",
                    (_encode(changed_run), run_id),
                )
                if damage == "revision":
                    # Even a matching proof cannot turn a mutable run into a
                    # valid immutable creation record.
                    store._db.execute(
                        "UPDATE run_baselines SET digest=? WHERE run_id=?",
                        (
                            _baseline_digest(
                                paper._baseline_run_payload(changed_run),
                                evidence_row[0],
                            ),
                            run_id,
                        ),
                    )
        with pytest.raises(PaperError, match="^paper_run_baseline_invalid$"):
            store._load(run_id)


def test_pre_perpetual_equivalent_run_shape_keeps_existing_proof(tmp_path, evidence):
    run, key, book = evidence
    store = PaperStore(tmp_path / "paper.sqlite")
    try:
        store._create(run, ((key,), (book,)))
        wire = json.loads(_encode(run))
        del wire["value"]["config"]["risk_models"]
        del wire["value"]["config"]["funding_models"]
        with store._db:
            store._db.execute(
                "UPDATE runs SET payload=? WHERE run_id=?",
                (json.dumps(wire).encode(), run.run_id),
            )
        assert store._load(run.run_id) == (run, (), ((key,), (book,)))
    finally:
        store.close()


@pytest.mark.parametrize(
    "damage",
    ["scope", "native_scope", "channel", "duplicate", "future_asof", "future_quality"],
)
def test_invalid_evidence_is_rejected_even_with_matching_digest(
    tmp_path, evidence, damage
):
    run, key, book = evidence
    if damage == "scope":
        invalid = ((), (book,))
    elif damage == "native_scope":
        invalid = ((replace(key, venue="another-venue"),), ())
    elif damage == "channel":
        invalid = ((replace(key, channel="trade"),), ())
    elif damage == "duplicate":
        invalid = ((key,), (book, book))
    elif damage == "future_asof":
        invalid = (
            (key,),
            (replace(book, asof=replace(book.asof, receive_mono_ns=101)),),
        )
    else:
        invalid = (
            (key,),
            (
                replace(
                    book,
                    quality=replace(book.quality, last_transport_mono_ns=101),
                ),
            ),
        )
    store = PaperStore(tmp_path / "paper.sqlite")
    try:
        with pytest.raises(PaperError, match="^paper_run_baseline_invalid$"):
            store._create(run, invalid)
        assert store.list_run_summaries() == ()
        store._create(run, ((key,), (book,)))
        payload = _encode(invalid)
        with store._db:
            store._db.execute(
                "UPDATE run_baselines SET payload=?,digest=? WHERE run_id=?",
                (payload, _baseline_digest(_encode(run), payload), run.run_id),
            )
        with pytest.raises(PaperError, match="^paper_run_baseline_invalid$"):
            store._load(run.run_id)
    finally:
        store.close()


def test_historical_ineligible_and_delayed_evidence_is_preserved(tmp_path, evidence):
    run, key, book = evidence
    run = replace(run, config=replace(run.config, feed_latency_ns=1_000))
    historical = replace(
        book,
        metadata_version="older-native-metadata",
        asof=replace(book.asof, clock_id="another-clock", receive_mono_ns=1_000),
        quality=replace(
            book.quality,
            lifecycle="stale",
            clock_id="another-clock",
            last_transport_mono_ns=1_000,
        ),
    )
    store = PaperStore(tmp_path / "paper.sqlite")
    try:
        store._create(run, ((key,), (historical,)))
        loaded_run, commands, baseline = store._load(run.run_id)
        assert commands == ()
        assert loaded_run.config.feed_latency_ns == 1_000
        assert _encode(baseline[1][0]) == _encode(historical)
    finally:
        store.close()


def test_malformed_tagged_evidence_does_not_pass_digest_validation(tmp_path, evidence):
    run, key, book = evidence
    store = PaperStore(tmp_path / "paper.sqlite")
    try:
        store._create(run, ((key,), (book,)))
        wire = json.loads(_encode(((key,), (book,))))
        wire["value"][1][0]["revision"] = 1
        payload = json.dumps(wire).encode()
        with store._db:
            store._db.execute(
                "UPDATE run_baselines SET payload=?,digest=? WHERE run_id=?",
                (payload, _baseline_digest(_encode(run), payload), run.run_id),
            )
        with pytest.raises(PaperError, match="^paper_run_baseline_invalid$"):
            store._load(run.run_id)
    finally:
        store.close()


def test_feed_delay_capacity_is_preflighted_before_publishing_run(
    tmp_path, evidence, monkeypatch
):
    run, key, book = evidence
    run = replace(run, config=replace(run.config, feed_latency_ns=1))
    monkeypatch.setattr(paper, "MAX_DELAYED_BOOK_BYTES", 1)
    store = PaperStore(tmp_path / "paper.sqlite")
    try:
        with pytest.raises(PaperError, match="^feed_latency_byte_limit$"):
            store._create(run, ((key,), (book,)))
        assert store.list_run_summaries() == ()
        assert store._db.execute("SELECT * FROM run_baselines").fetchall() == []
        # No delayed queue is allocated at zero latency; this is not a depth cap.
        immediate = replace(run, config=replace(run.config, feed_latency_ns=0))
        store._create(immediate, ((key,), (book,)))
        assert store._load(run.run_id)[2] == ((key,), (book,))
    finally:
        store.close()
