"""Controlled ZIP -> convert -> catalog pin -> DuckDB -> public lane tests."""

import hashlib
import io
import json
import zipfile
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from src.market_intelligence.archive import ArchiveSpec, convert
from src.market_intelligence.archive_view import archive_lanes
from src.market_intelligence.catalog import Catalog, IntegrityError
from src.market_intelligence.view_model import ViewRequest

MINUTE = 60_000_000_000
DAY = 1440 * MINUTE
T = 1735689600000000000


def ns(text):
    return (
        int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp())
        * 1_000_000_000
    )


def prepare_archive(
    tmp_path,
    leg="spot",
    product="aggTrades",
    period="2025-01-01",
    events=None,
    batch_rows=32_768,
    **metadata,
):
    spec = ArchiveSpec(leg, product, period)
    events = events if events is not None else [(spec.start_ns, "2", False)]
    scale = 1000 if spec.source_time_unit == "us" else 1_000_000
    lines = []
    for identity, (event, quantity, maker) in enumerate(events, 1):
        time = event // scale
        if product == "aggTrades":
            line = f"{identity},100,{quantity},{identity},{identity},{time},{str(maker).lower()}"
            if leg == "spot":
                line += ",true"
        elif product == "trades":
            line = f"{identity},100,{quantity},{int(quantity) * 100},{time},{str(maker).lower()}"
            if leg == "spot":
                line += ",true"
        else:
            # Each minute: buy 1, total 3, exact quote buy 100 / total 300.
            line = (
                f"{time},100,100,100,100,3,{time + MINUTE // scale - 1},300,2,1,100,0"
            )
        lines.append(line)
    source = io.BytesIO()
    with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as packed:
        packed.writestr(spec.basename[:-4] + ".csv", "\n".join(lines) + "\n")
    checksum = (
        f"{hashlib.sha256(source.getvalue()).hexdigest()}  {spec.basename}\n".encode()
    )
    source.seek(0)
    destination = (
        tmp_path / f"{leg}-{product}-{period}-{len(list(tmp_path.iterdir()))}.parquet"
    )
    meta = convert(spec, source, checksum, destination, batch_rows=batch_rows)
    meta.update({"evidence_class": "controlled", **metadata})
    return f"archive:{leg}:{product}:{period}", destination, meta


@pytest.fixture
def catalog(tmp_path):
    result = Catalog(tmp_path / "catalog")
    result.initialize()
    return result


def publish(catalog, tmp_path, specs, **context):
    prepared = [prepare_archive(tmp_path, **spec) for spec in specs]
    with catalog.writer("controlled archive view test") as writer:
        facts = {key: writer.put(path, meta) for key, path, meta in prepared}
        return writer.publish(facts, {"evidence_class": "controlled", **context})


def view(
    catalog,
    bundle,
    *,
    start=T,
    end=T + MINUTE,
    basis="aggregate",
    resolution="minute",
    known=None,
    check=lambda: None,
    offset=0,
    limit=200,
):
    known = bundle.known_ns if known is None else known
    request = ViewRequest(known, end, start, basis, resolution, offset, limit)
    with catalog.pin(bundle.id, known_ns=known, verify_all=False) as pinned:
        return archive_lanes(catalog, pinned, request, check)


def cells(lane, scope=None):
    values = [dict(zip(lane["columns"], row["values"])) for row in lane["rows"]]
    return [value for value in values if scope is None or value.get("scope") == scope]


def test_real_parquet_exact_per_leg_subtotals_divergence_and_shared_scale(
    catalog, tmp_path
):
    bundle = publish(
        catalog,
        tmp_path,
        [
            {"leg": "spot", "events": [(T, "2", False), (T + 1_000_000, "1", True)]},
            {"leg": "um", "events": [(T, "3", True)]},
        ],
    )
    datasets, flow = view(catalog, bundle)
    spot, perp, combined = (
        cells(flow, scope)[0] for scope in ("spot", "perp", "combined")
    )
    assert (spot["buy_BTC"], spot["sell_BTC"], spot["unknown_BTC"]) == ("2", "1", "0")
    assert (
        spot["observed_CVD_BTC"],
        perp["observed_CVD_BTC"],
        combined["observed_CVD_BTC"],
    ) == ("1", "-3", "-2")
    assert combined["signed_USDT"] == "-200"
    assert combined["divergence"] == "4/3"
    assert combined["eligible_signed_BTC"] is None  # Never whole-exchange completeness.
    assert spot["clock"] == "exchange-event"
    assert "USD conversion" in flow["note"] and "USDT" in flow["unit"]
    plotted = {
        tile["series"].split(":")[0]: tile
        for tile in flow["tiles"]
        if "CVD" in tile["series"]
    }
    assert plotted["spot"]["y"] == 666 and plotted["perp"]["y"] == 0
    exact = {record["key"]: record["values"] for record in flow["rows"]}
    for tile in flow["tiles"]:
        assert tile["value"] in exact[tile["key"]]
        assert all(
            type(tile[name]) is int and 0 <= tile[name] <= 1000
            for name in ("x", "y", "magnitude")
        )
    sources = cells(datasets)
    assert {item["source_time_unit"] for item in sources} == {"us", "ms"}
    assert all(len(item["source_sha256"]) == 64 for item in sources)
    assert all(item["known_ns"] == str(bundle.known_ns) for item in sources)


@pytest.mark.parametrize(
    ("basis", "product", "rollups"),
    [
        ("aggregate", "aggTrades", False),
        ("execution", "trades", False),
        ("kline", "1m", False),
        ("aggregate", "aggTrades", True),
    ],
)
@pytest.mark.parametrize("evidence", ["controlled", "historical_archive"])
def test_archive_source_labels_follow_fact_eligibility_not_display_context(
    catalog, tmp_path, basis, product, rollups, evidence
):
    metadata = {
        "evidence_class": evidence,
        "rights_reference": "test-scoped-license",
        "rights_expires_ns": 8_000_000_000_000_000_000,
    }
    specs = [{"leg": leg, "product": product, **metadata} for leg in ("spot", "um")]
    bundle = (
        publish_with_rollups(catalog, tmp_path, specs)
        if rollups
        else publish(catalog, tmp_path, specs)
    )
    # Context may describe another operation; it cannot reclassify retained facts.
    with catalog.writer("opposite display context") as writer:
        bundle = writer.publish(
            bundle.facts,
            {
                "evidence_class": "historical_archive"
                if evidence == "controlled"
                else "controlled"
            },
        )
    datasets, flow = view(catalog, bundle, basis=basis, end=T + 2 * MINUTE)
    expected = (
        "Controlled · Binance-shaped BTCUSDT fixture (not a publisher observation)"
        if evidence == "controlled"
        else "Authorized historical · Binance Vision / BTCUSDT / validated archive rows"
    )
    for lane in (datasets, flow):
        assert lane["source"] == expected
        assert all(record["source"] == expected for record in lane["rows"])
    for item in cells(datasets):
        fact = bundle.facts[f"archive:{item['leg']}:{product}:2025-01-01"]
        assert item["source"] == fact.meta["source"] == "binance-vision"
        assert item["source_sha256"] == fact.meta["source_sha256"]
        assert item["parquet_sha256"] == fact.sha256
    assert cells(flow, "spot")[0]["signed_BTC"] == ("-1" if basis == "kline" else "2")
    assert cells(flow, "spot")[1]["signed_BTC"] is None


def test_mixed_archive_sources_are_explicit_and_per_leg_rows_stay_distinct(
    catalog, tmp_path
):
    bundle = publish(
        catalog,
        tmp_path,
        [
            {"leg": "spot"},
            {
                "leg": "um",
                "evidence_class": "historical_archive",
                "rights_reference": "test-scoped-license",
                "rights_expires_ns": 8_000_000_000_000_000_000,
            },
        ],
    )
    datasets, flow = view(catalog, bundle, end=T + DAY + MINUTE, resolution="day")
    for lane in (datasets, flow):
        assert lane["source"].startswith("Mixed · ")
        assert "not a publisher observation" in lane["source"]
        assert "Authorized historical · Binance Vision" in lane["source"]
        for record in lane["rows"]:
            item = dict(zip(lane["columns"], record["values"]))
            scope = item.get("scope", item.get("leg"))
            prefix = {
                "spot": "Controlled · ",
                "um": "Authorized historical · ",
                "perp": "Authorized historical · ",
                "combined": "Mixed · ",
            }[scope]
            assert record["source"].startswith(prefix)
    assert cells(flow, "combined")[0]["signed_BTC"] == "4"
    assert any(record["status"] == "gap" for record in datasets["rows"])


@pytest.mark.parametrize("evidence", [None, "historical_archive"])
def test_controlled_context_cannot_admit_unclassified_or_unauthorized_archive(
    catalog, tmp_path, evidence
):
    bundle = publish(catalog, tmp_path, [{"evidence_class": evidence}])
    if evidence is None:
        with catalog.writer("unclassified archive") as writer:
            facts = {}
            for key, fact in bundle.facts.items():
                metadata = dict(fact.meta)
                del metadata["evidence_class"]
                facts[key] = writer.put(catalog.path(fact), metadata)
            bundle = writer.publish(facts, bundle.context)
    with pytest.raises(IntegrityError, match="rights missing or expired"):
        view(catalog, bundle)


def test_controlled_context_cannot_classify_an_unclassified_rollup(catalog, tmp_path):
    bundle = publish_with_rollups(catalog, tmp_path, [{}])
    with catalog.writer("unclassified rollup") as writer:
        facts = dict(bundle.facts)
        key = "rollup:spot:aggTrades:2025-01-01"
        original = facts[key]
        metadata = dict(original.meta)
        del metadata["evidence_class"]
        facts[key] = writer.put(catalog.path(original), metadata)
        bundle = writer.publish(facts, bundle.context)
    with pytest.raises(IntegrityError, match="rollup evidence class differs"):
        view(catalog, bundle)


def test_missing_native_bin_breaks_cvd_without_zero_filling(catalog, tmp_path):
    bundle = publish(
        catalog, tmp_path, [{"events": [(T, "2", False), (T + 2 * MINUTE, "7", False)]}]
    )
    _, flow = view(catalog, bundle, end=T + 3 * MINUTE)
    spot = cells(flow, "spot")
    assert [item["signed_BTC"] for item in spot] == ["2", None, "7"]
    assert [item["observed_CVD_BTC"] for item in spot] == ["2", None, "7"]
    assert spot[0]["segment"] != spot[2]["segment"]
    assert all(item["observed_CVD_BTC"] is None for item in cells(flow, "combined"))
    assert len([tile for tile in flow["tiles"] if "CVD" in tile["series"]]) == 2


def test_basis_switches_never_double_count_and_kline_valid_cut_is_indivisible(
    catalog, tmp_path
):
    bundle = publish(
        catalog,
        tmp_path,
        [
            {"product": "aggTrades", "events": [(T, "2", False)]},
            {"product": "trades", "events": [(T, "5", False)]},
            {"product": "1m"},
        ],
    )
    for basis, expected in (("aggregate", "2"), ("execution", "5"), ("kline", "-1")):
        _, flow = view(catalog, bundle, basis=basis)
        assert cells(flow, "spot")[0]["signed_BTC"] == expected
    _, complete = view(catalog, bundle, basis="kline")
    assert cells(complete, "spot")[0]["eligible_CVD_BTC"] == "-1"
    _, incomplete = view(catalog, bundle, basis="kline", end=T + MINUTE - 1)
    assert cells(incomplete, "spot")[0]["signed_BTC"] is None


def test_half_open_filters_and_selection_context_bounds(catalog, tmp_path):
    bundle = publish(
        catalog,
        tmp_path,
        [
            {
                "events": [
                    (T, "2", False),
                    (T + MINUTE, "5", False),
                    (T + 2 * MINUTE, "9", False),
                ],
                "selection_start_ns": T + MINUTE,
                "selection_end_ns": T + 2 * MINUTE,
            }
        ],
        archive={"start_ns": T, "end_ns": T + 3 * MINUTE},
    )
    datasets, flow = view(catalog, bundle, end=T + 3 * MINUTE)
    assert [item["signed_BTC"] for item in cells(flow, "spot")] == [None, "5", None]
    missing = [
        item
        for item in cells(datasets)
        if item["coverage"] == "missing selected archive interval"
    ]
    assert any(
        item["active_start_ns"] == str(T) and item["active_end_ns"] == str(T + MINUTE)
        for item in missing
    )
    clipped = replace(
        bundle,
        context={
            "evidence_class": "controlled",
            "archive": {"start_ns": T, "end_ns": T + MINUTE},
        },
    )
    request = ViewRequest(bundle.known_ns, T + 3 * MINUTE, T, "aggregate", "minute")
    with catalog.pin(bundle.id, verify_all=False):
        _, flow = archive_lanes(catalog, clipped, request, lambda: None)
    assert [item["signed_BTC"] for item in cells(flow, "spot")] == [None, "5", None]


def test_daily_precedence_monthly_overlap_and_exact_annual_observed_total(
    catalog, tmp_path
):
    feb = ns("2025-02-01")
    bundle = publish(
        catalog,
        tmp_path,
        [
            {"period": "2025-01", "events": [(T, "2", False), (T + DAY, "3", False)]},
            {"period": "2025-01-01", "events": [(T, "7", False)]},
            {"period": "2025-02-01", "events": [(feb, "11", True)]},
        ],
    )
    datasets, flow = view(catalog, bundle, end=ns("2026-01-01"), resolution="year")
    spot = cells(flow, "spot")[0]
    assert (
        spot["buy_BTC"],
        spot["sell_BTC"],
        spot["signed_BTC"],
        spot["observed_CVD_BTC"],
    ) == ("10", "11", "-1", "-1")
    assert spot["eligible_signed_BTC"] is None
    assert spot["start_ns"] == str(T) and spot["end_ns"] == str(ns("2026-01-01"))
    assert any(
        item["coverage"] == "missing selected archive interval"
        for item in cells(datasets)
    )


@pytest.mark.parametrize(
    "resolution,start,end,expected_start,expected_end",
    [
        ("hour", T + MINUTE, T + 2 * MINUTE, T, T + 60 * MINUTE),
        ("day", T + MINUTE, T + 2 * MINUTE, T, T + DAY),
        ("week", T, T + MINUTE, ns("2024-12-30"), ns("2025-01-06")),
        ("year", ns("2024-02-29"), ns("2024-03-01"), ns("2024-01-01"), T),
    ],
)
def test_true_calendar_bins_with_explicit_partial_edges(
    catalog, tmp_path, resolution, start, end, expected_start, expected_end
):
    period = (
        datetime.fromtimestamp(start // 1_000_000_000, timezone.utc).date().isoformat()
    )
    bundle = publish(
        catalog, tmp_path, [{"period": period, "events": [(start, "2", False)]}]
    )
    _, flow = view(catalog, bundle, start=start, end=end, resolution=resolution)
    spot = cells(flow, "spot")[0]
    assert (spot["start_ns"], spot["end_ns"]) == (
        str(expected_start),
        str(expected_end),
    )
    assert spot["coverage"] == "partial" and spot["signed_BTC"] == "2"
    assert spot["start_utc"].endswith("Z")


def test_pinned_revision_asof_and_source_timestamp_era(catalog, tmp_path):
    start = ns("2024-12-31")
    old = publish(
        catalog, tmp_path, [{"period": "2024-12-31", "events": [(start, "2", False)]}]
    )
    new = publish(
        catalog, tmp_path, [{"period": "2024-12-31", "events": [(start, "9", False)]}]
    )
    datasets, previous = view(catalog, old, start=start, end=start + MINUTE)
    _, current = view(catalog, new, start=start, end=start + MINUTE)
    assert cells(previous, "spot")[0]["signed_BTC"] == "2"
    assert cells(current, "spot")[0]["signed_BTC"] == "9"
    assert cells(datasets)[0]["source_time_unit"] == "ms"
    with catalog.pin(known_ns=old.known_ns, verify_all=False) as historical:
        assert historical.id == old.id


def test_minute_only_verifies_selected_partition_and_annual_scan_is_bounded(
    catalog, tmp_path, monkeypatch
):
    bundle = publish(
        catalog,
        tmp_path,
        [
            {"period": "2025-01-01"},
            {"period": "2025-12-31"},
        ],
    )
    visited = []
    real_path = catalog.path

    def path(fact, **options):
        visited.append(fact.meta["period"])
        assert options["timeout"] <= 10 and callable(options["cancel"])
        return real_path(fact, **options)

    monkeypatch.setattr(catalog, "path", path)
    _, flow = view(catalog, bundle)
    assert cells(flow, "spot")[0]["signed_BTC"] == "2"
    assert visited == ["2025-01-01"]
    monkeypatch.setattr("src.market_intelligence.archive_view._MAX_ROWS", 1)
    _, bounded = view(catalog, bundle, end=ns("2026-01-01"), resolution="year")
    assert bounded["status"] == "resource_limit" and not bounded["rows"]
    assert "annual totals withheld" in bounded["note"]


def test_corrupt_selected_bytes_and_cancellation_fail_closed(catalog, tmp_path):
    bundle = publish(catalog, tmp_path, [{}])
    fact = next(iter(bundle.facts.values()))
    path = catalog.path(fact)
    path.write_bytes(b"not parquet")
    with pytest.raises(IntegrityError):
        view(catalog, bundle)

    def cancelled():
        raise TimeoutError("cancelled projection")

    with pytest.raises(TimeoutError, match="cancelled"):
        view(catalog, bundle, check=cancelled)


def test_pagination_preserves_exact_tile_links(catalog, tmp_path):
    bundle = publish(
        catalog, tmp_path, [{"events": [(T, "2", False), (T + MINUTE, "3", False)]}]
    )
    _, flow = view(catalog, bundle, end=T + 2 * MINUTE, offset=2, limit=2)
    assert flow["total"] == 6 and flow["omitted"] == 4
    returned = {item["key"] for item in flow["rows"]}
    assert all(tile["key"] in returned for tile in flow["tiles"])


def test_fact_known_frontier_is_inclusive_and_cannot_be_backdated(catalog, tmp_path):
    future = 8_000_000_000_000_000_000
    bundle = publish(catalog, tmp_path, [{"known_ns": future}])
    _, before = view(catalog, bundle, known=future - 1)
    assert cells(before, "spot")[0]["signed_BTC"] is None
    datasets, admitted = view(catalog, bundle, known=future)
    assert cells(admitted, "spot")[0]["signed_BTC"] == "2"
    assert all(record["known_ns"] == str(future) for record in admitted["rows"])
    assert cells(datasets)[0]["known_ns"] == str(future)


@pytest.mark.parametrize("rollups", [False, True])
def test_content_frontiers_are_stable_across_unrelated_publish_correction_and_rollback(
    catalog, tmp_path, monkeypatch, rollups
):
    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 100)
    make = publish_with_rollups if rollups else publish
    original = make(catalog, tmp_path, [{"leg": "spot"}, {"leg": "um"}])
    cut = 1000
    historical = json.dumps(view(catalog, original), sort_keys=True)
    baseline = view(catalog, original, known=cut)

    key, path, metadata = prepare_archive(tmp_path, product="trades")
    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 200)
    with catalog.writer("unrelated stream") as writer:
        facts = {**original.facts, key: writer.put(path, metadata)}
        unrelated = writer.publish(facts, original.context)
    assert view(catalog, unrelated, known=cut) == baseline

    key, path, metadata = prepare_archive(
        tmp_path, events=[(T, "9", False)], known_ns=1, metadata_known_ns=2
    )
    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 300)
    with catalog.writer("retroactive correction") as writer:
        facts = {**unrelated.facts, key: writer.put(path, metadata)}
        corrected = writer.publish(facts, unrelated.context)
    datasets, flow = view(catalog, corrected, known=cut)
    assert {value["leg"]: value["known_ns"] for value in cells(datasets)} == {
        "spot": "300",
        "um": "100",
    }
    assert {record["values"][2]: record["known_ns"] for record in flow["rows"]} == {
        "spot": "300",
        "perp": "100",
        "combined": "300",
    }
    assert cells(flow, "spot")[0]["signed_BTC"] == "9"
    assert json.dumps(view(catalog, original), sort_keys=True) == historical
    assert view(catalog, original, known=cut) == baseline

    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 400)
    restored = catalog.rollback(original.id, reason="reject correction")
    assert restored.id != original.id and restored.known_ns == 400
    assert view(catalog, restored, known=cut) == baseline
    assert json.dumps(view(catalog, original), sort_keys=True) == historical


def test_later_metadata_frontier_is_per_file_and_per_leg(
    catalog, tmp_path, monkeypatch
):
    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 100)
    original = publish(catalog, tmp_path, [{"leg": "spot"}, {"leg": "um"}])
    key = "archive:spot:aggTrades:2025-01-01"
    source = original.facts[key]
    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 200)
    with catalog.writer("later metadata knowledge") as writer:
        metadata = replace(source, meta={**source.meta, "metadata_known_ns": 300})
        updated = writer.publish({**original.facts, key: metadata}, original.context)
    _, before = view(catalog, updated, known=299)
    assert cells(before, "spot")[0]["signed_BTC"] is None
    datasets, flow = view(catalog, updated, known=300)
    assert {value["leg"]: value["known_ns"] for value in cells(datasets)} == {
        "spot": "300",
        "um": "100",
    }
    assert {record["values"][2]: record["known_ns"] for record in flow["rows"]} == {
        "spot": "300",
        "perp": "100",
        "combined": "300",
    }
    assert cells(view(catalog, original)[0])[0]["known_ns"] == "100"


def test_later_rollup_frontier_does_not_restamp_parent_or_other_leg(
    catalog, tmp_path, monkeypatch
):
    from src.market_intelligence.rollups import build_rollup

    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 100)
    original = publish(catalog, tmp_path, [{"leg": "spot"}, {"leg": "um"}])
    baseline = view(catalog, original, known=1000)
    source = original.facts["archive:spot:aggTrades:2025-01-01"]
    destination = tmp_path / "later-rollup.parquet"
    with catalog.pin(original.id):
        metadata = build_rollup(
            catalog.path(source), source.meta, destination, lambda: None
        )
    metadata["evidence_class"] = "controlled"
    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 200)
    with catalog.writer("later derived companion") as writer:
        facts = {
            **original.facts,
            "rollup:spot:aggTrades:2025-01-01": writer.put(destination, metadata),
        }
        updated = writer.publish(facts, original.context)
    datasets, flow = view(catalog, updated, known=1000)
    assert datasets == baseline[0]
    assert cells(flow) == cells(baseline[1])
    assert {record["values"][2]: record["known_ns"] for record in flow["rows"]} == {
        "spot": "200",
        "perp": "100",
        "combined": "200",
    }
    monkeypatch.setattr("src.market_intelligence.catalog.time.time_ns", lambda: 300)
    with catalog.writer("unrelated publication context") as writer:
        unrelated = writer.publish(updated.facts, {**updated.context, "other": True})
    assert view(catalog, unrelated, known=1000) == [datasets, flow]


def test_real_rights_expiry_uses_actual_time_not_historical_cut(
    catalog, tmp_path, monkeypatch
):
    bundle = publish(
        catalog,
        tmp_path,
        [
            {
                "evidence_class": "historical_archive",
                "rights_reference": "test-scoped-license",
                "rights_expires_ns": 8_000_000_000_000_000_000,
            }
        ],
    )
    monkeypatch.setattr(
        "src.market_intelligence.archive_view.time_ns",
        lambda: 8_000_000_000_000_000_000,
    )
    with pytest.raises(IntegrityError, match="rights missing or expired"):
        view(catalog, bundle)


def test_empty_days_inside_monthly_file_are_explicit_not_annual_coverage(
    catalog, tmp_path
):
    bundle = publish(
        catalog, tmp_path, [{"period": "2025-01", "events": [(T, "2", False)]}]
    )
    datasets, flow = view(catalog, bundle, end=ns("2025-02-01"), resolution="year")
    gaps = [
        record
        for record in cells(datasets)
        if record["leg"] == "spot"
        and record["coverage"] == "missing selected archive interval"
    ]
    assert [
        (record["active_start_ns"], record["active_end_ns"]) for record in gaps
    ] == [
        (str(T + DAY), str(ns("2025-02-01"))),
    ]
    observed = cells(flow, "spot")[0]
    assert observed["signed_BTC"] == "2" and observed["eligible_signed_BTC"] is None


def test_single_minute_prunes_other_monthly_row_groups(catalog, tmp_path, monkeypatch):
    bundle = publish(
        catalog,
        tmp_path,
        [
            {
                "period": "2025-01",
                "events": [(T, "2", False), (T + 30 * DAY, "9", False)],
                "batch_rows": 1,
            }
        ],
    )
    # The converter writes one row/group here. A whole-file row budget would
    # reject this minute; the selected row-group budget admits exactly one.
    monkeypatch.setattr("src.market_intelligence.archive_view._MAX_ROWS", 1)
    _, flow = view(catalog, bundle)
    assert flow["status"] == "partial"
    assert cells(flow, "spot")[0]["signed_BTC"] == "2"
    _, year = view(catalog, bundle, end=ns("2026-01-01"), resolution="year")
    assert year["status"] == "resource_limit"


def test_narrow_other_stream_update_does_not_clip_retained_aggregates(
    catalog, tmp_path
):
    bundle = publish(
        catalog,
        tmp_path,
        [
            {
                "leg": "spot",
                "events": [(T, "2", False), (T + MINUTE, "3", False)],
                "selection_start_ns": T,
                "selection_end_ns": T + DAY,
            },
            {
                "leg": "um",
                "events": [(T, "7", True), (T + MINUTE, "11", True)],
                "selection_start_ns": T,
                "selection_end_ns": T + DAY,
            },
            {
                "leg": "spot",
                "product": "trades",
                "events": [(T + MINUTE, "13", False)],
                "selection_start_ns": T + MINUTE,
                "selection_end_ns": T + 2 * MINUTE,
            },
        ],
        archive={
            "start_ns": T + MINUTE,
            "end_ns": T + 2 * MINUTE,
            "coverage": {
                "spot:aggTrades": {"start_ns": T, "end_ns": T + DAY},
                "um:aggTrades": {"start_ns": T, "end_ns": T + DAY},
                "spot:trades": {"start_ns": T + MINUTE, "end_ns": T + 2 * MINUTE},
            },
        },
    )
    _, aggregates = view(catalog, bundle, end=T + 2 * MINUTE)
    assert [value["signed_BTC"] for value in cells(aggregates, "spot")] == ["2", "3"]
    assert [value["signed_BTC"] for value in cells(aggregates, "perp")] == ["-7", "-11"]
    _, executions = view(catalog, bundle, end=T + 2 * MINUTE, basis="execution")
    assert [value["signed_BTC"] for value in cells(executions, "spot")] == [None, "13"]


def test_full_day_minute_request_pages_rows_and_tiles(catalog, tmp_path):
    bundle = publish(
        catalog,
        tmp_path,
        [
            {
                "events": [(T + index * MINUTE, "2", False) for index in range(1440)],
            }
        ],
    )
    _, flow = view(catalog, bundle, end=T + DAY, offset=4317, limit=3)
    assert flow["total"] == 4320 and flow["omitted"] == 4317
    assert cells(flow, "spot")[0]["observed_CVD_BTC"] == "2880"
    assert {tile["key"] for tile in flow["tiles"]} <= {
        record["key"] for record in flow["rows"]
    }


def publish_with_rollups(catalog, tmp_path, specs):
    from src.market_intelligence.rollups import build_rollup

    prepared = []
    for index, spec in enumerate(specs):
        key, parent_path, parent_meta = prepare_archive(tmp_path, **spec)
        prepared.append((key, parent_path, parent_meta))
        destination = tmp_path / f"rollup-{index}.parquet"
        metadata = build_rollup(parent_path, parent_meta, destination, lambda: None)
        for name in (
            "evidence_class",
            "selection_start_ns",
            "selection_end_ns",
            "rights_reference",
            "rights_expires_ns",
        ):
            if name in parent_meta:
                metadata[name] = parent_meta[name]
        prepared.append((key.replace("archive:", "rollup:", 1), destination, metadata))
    with catalog.writer("controlled parent-bound rollup") as writer:
        facts = {key: writer.put(path, meta) for key, path, meta in prepared}
        return writer.publish(facts, {"evidence_class": "controlled"})


@pytest.mark.parametrize(
    "resolution,end",
    [
        ("day", ns("2025-02-01")),
        ("week", ns("2025-02-01")),
        ("year", ns("2026-01-01")),
    ],
)
def test_registered_rollups_answer_bounded_calendar_totals_with_missing_days(
    catalog,
    tmp_path,
    monkeypatch,
    resolution,
    end,
):
    bundle = publish_with_rollups(
        catalog,
        tmp_path,
        [
            {
                "period": "2025-01",
                "events": [(T, "2", False), (T + 2 * DAY, "5", False)],
            }
        ],
    )
    real_path = catalog.path
    selected = []

    def rollup_only(fact, **options):
        selected.append(fact.meta.get("key"))
        assert fact.meta.get("parent_sha256") is not None
        return real_path(fact, **options)

    monkeypatch.setattr(catalog, "path", rollup_only)
    monkeypatch.setattr("src.market_intelligence.archive_view._MAX_ROWS", 0)
    datasets, flow = view(catalog, bundle, end=end, resolution=resolution)
    assert flow["status"] == "partial"
    assert (
        sum(
            int(value["signed_BTC"])
            for value in cells(flow, "spot")
            if value["signed_BTC"] is not None
        )
        == 7
    )
    assert all(value["eligible_signed_BTC"] is None for value in cells(flow, "spot"))
    assert any(
        value["coverage"] == "missing selected archive interval"
        for value in cells(datasets)
    )
    assert selected == ["rollup:spot:aggTrades:2025-01"]


@pytest.mark.parametrize("resolution", ["minute", "hour"])
def test_minute_rollups_avoid_monthly_parent_scan_and_preserve_gaps(
    catalog,
    tmp_path,
    monkeypatch,
    resolution,
):
    bundle = publish_with_rollups(
        catalog,
        tmp_path,
        [
            {
                "period": "2025-01",
                "events": [(T, "2", False), (T + 2 * MINUTE, "5", False)],
            }
        ],
    )
    monkeypatch.setattr("src.market_intelligence.archive_view._MAX_ROWS", 0)
    _, flow = view(catalog, bundle, end=T + 3 * MINUTE, resolution=resolution)
    if resolution == "minute":
        assert [value["signed_BTC"] for value in cells(flow, "spot")] == [
            "2",
            None,
            "5",
        ]
        assert [value["observed_CVD_BTC"] for value in cells(flow, "spot")] == [
            "2",
            None,
            "5",
        ]
    else:
        assert cells(flow, "spot")[0]["signed_BTC"] == "7"
        assert cells(flow, "spot")[0]["coverage"] == "partial"


def test_rollup_and_partial_edge_raw_scans_never_overlap(catalog, tmp_path):
    bundle = publish_with_rollups(
        catalog,
        tmp_path,
        [
            {
                "events": [
                    (T, "2", False),
                    (T + MINUTE, "3", False),
                    (T + 2 * MINUTE, "5", False),
                    (T + 2 * MINUTE + 1_000_000, "11", False),
                ],
            }
        ],
    )
    _, flow = view(catalog, bundle, start=T + 1, end=T + 2 * MINUTE + 1)
    assert [value["signed_BTC"] for value in cells(flow, "spot")] == [None, "3", "5"]


def test_rollup_daily_precedence_never_double_counts_monthly_rows(
    catalog, tmp_path, monkeypatch
):
    bundle = publish_with_rollups(
        catalog,
        tmp_path,
        [
            {"period": "2025-01", "events": [(T, "2", False), (T + DAY, "3", False)]},
            {"period": "2025-01-01", "events": [(T, "7", False)]},
        ],
    )
    monkeypatch.setattr("src.market_intelligence.archive_view._MAX_ROWS", 0)
    _, flow = view(catalog, bundle, end=ns("2026-01-01"), resolution="year")
    assert cells(flow, "spot")[0]["signed_BTC"] == "10"


def test_stale_rollup_never_answers_for_revised_parent(catalog, tmp_path, monkeypatch):
    original = publish_with_rollups(catalog, tmp_path, [{}])
    key, path, meta = prepare_archive(tmp_path, events=[(T, "9", False)])
    with catalog.writer("replace selected source only") as writer:
        facts = dict(original.facts)
        facts[key] = writer.put(path, meta)
        current = writer.publish(facts, original.context)
    monkeypatch.setattr("src.market_intelligence.archive_view._MAX_ROWS", 0)
    _, flow = view(catalog, current, end=T + DAY, resolution="day")
    assert flow["status"] == "resource_limit" and not flow["rows"]


def test_rollup_source_checksum_binding_is_required(catalog, tmp_path):
    bundle = publish_with_rollups(catalog, tmp_path, [{}])
    with catalog.writer("controlled wrong lineage") as writer:
        facts = dict(bundle.facts)
        key = "rollup:spot:aggTrades:2025-01-01"
        original = facts[key]
        facts[key] = writer.put(
            catalog.path(original),
            {
                **original.meta,
                "checksum_sha256": "0" * 64,
            },
        )
        wrong = writer.publish(facts, bundle.context)
    with pytest.raises(IntegrityError, match="selected archive identity"):
        view(catalog, wrong, end=T + DAY, resolution="day")


@pytest.mark.parametrize(
    "resolution,start,end",
    [
        ("week", ns("2024-12-30"), ns("2025-01-06")),
        ("year", T, ns("2026-01-01")),
    ],
)
def test_complete_kline_days_do_not_certify_missing_week_or_year(
    catalog,
    tmp_path,
    monkeypatch,
    resolution,
    start,
    end,
):
    bundle = publish_with_rollups(
        catalog,
        tmp_path,
        [
            {
                "product": "1m",
                "period": period,
                "events": [(day + index * MINUTE, "3", False) for index in range(1440)],
            }
            for period, day in (("2025-01-01", T), ("2025-01-03", T + 2 * DAY))
        ],
    )
    monkeypatch.setattr("src.market_intelligence.archive_view._MAX_ROWS", 0)
    datasets, flow = view(
        catalog, bundle, start=start, end=end, resolution=resolution, basis="kline"
    )
    observed = cells(flow, "spot")[0]
    assert observed["signed_BTC"] == "-2880"
    assert observed["eligible_signed_BTC"] is None
    assert observed["eligible_CVD_BTC"] is None
    assert any(
        value["active_start_ns"] == str(T + DAY)
        and value["active_end_ns"] == str(T + 2 * DAY)
        for value in cells(datasets)
        if value["coverage"] == "missing selected archive interval"
    )
