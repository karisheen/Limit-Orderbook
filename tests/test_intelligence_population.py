"""The served TEST ONLY corpus traverses the actual codec/catalog/projectors."""

from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import socket
import time

import pyarrow.parquet as pq
import pytest

from src.market_intelligence.catalog import Catalog, Unavailable
from src.market_intelligence.evidence import encode_packet
from src.market_intelligence.reconcile import reconcile_day
from src.market_intelligence.view import render_view
from src.market_intelligence.view_model import ViewQuery
from tools.pr8_population import (
    DAY,
    DEFAULT_START_NS,
    EARLIER_NS,
    END_NS,
    MINUTE_NS,
    START_NS,
    main,
    populate,
)


@pytest.fixture
def corpus(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)

    def denied(*args, **kwargs):
        raise AssertionError(
            "Controlled authoring must not access network or admit real materialization"
        )

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr("src.market_intelligence.policy.admit_space", denied)
    root = tmp_path / "controlled"
    before = time.time_ns()
    receipt = populate(root)
    after = time.time_ns()
    assert (
        before
        <= int(receipt["first_known_ns"])
        < int(receipt["second_known_ns"])
        <= after
    )
    return root, receipt


def _view(root, **changes):
    query = ViewQuery(
        generation="1",
        basis=changes.pop("basis", "aggregate"),
        resolution="minute",
        **changes,
    )
    result = json.loads(render_view(root, query, deadline=time.monotonic() + 10))
    assert result["status"] == "ready", result
    return result


def _lane(view, identity):
    return next(lane for lane in view["lanes"] if lane["id"] == identity)


def test_archive_bytes_and_exact_cross_clock_economics_survive_pipeline(corpus):
    root, _ = corpus
    catalog = Catalog(root)
    with catalog.pin() as bundle:
        assert bundle.context["test_only"] is True
        archive = bundle.context["archive"]
        assert archive["start_ns"] == archive["active_start_ns"] == START_NS
        assert archive["active_end_ns"] == archive["quiet_start_ns"] == END_NS
        assert (
            archive["end_ns"] == archive["quiet_end_ns"] == START_NS + 1440 * MINUTE_NS
        )
        observed = bundle.context["observed"]
        assert observed["start_ns"] == START_NS
        assert observed["end_ns"] == END_NS
        assert observed["sensor_gap_start_ns"] == START_NS + 12 * MINUTE_NS
        assert observed["sensor_gap_end_ns"] == START_NS + 13 * MINUTE_NS
        assert all(
            f.meta["evidence_class"] == "controlled" for f in bundle.facts.values()
        )
        paths = {}
        for key, fact in bundle.facts.items():
            if not key.startswith("archive:"):
                continue
            meta = fact.meta
            leg, product = meta["leg"], meta["product"]
            paths[leg, product] = catalog.path(fact)
            original = root / "authored-inputs" / leg / f"BTCUSDT-{product}-{DAY}.zip"
            checksum = (
                original.with_name(original.name + ".CHECKSUM").read_text().split()
            )
            assert checksum == [
                hashlib.sha256(original.read_bytes()).hexdigest(),
                original.name,
            ]
            assert meta["source_time_unit"] == ("us" if leg == "spot" else "ms")
            assert meta["selection_start_ns"] == START_NS
            assert meta["selection_end_ns"] == START_NS + 86400 * 1_000_000_000
        report = reconcile_day(DAY, paths)
        for leg in ("spot", "um"):
            result = report["legs"][leg]
            assert result["raw_rows"] == 60
            assert result["aggregate_rows"] == 30
            assert result["bar_rows"] == 1440
            assert result["economic_coverage"] == "qualified"
            assert result["observed_aggregate_minutes"] == 30
            assert result["observed_raw_minutes"] == 30
            assert result["groups_crossing_raw_minutes"] == 1
            assert result["members_moved_by_aggregate_clock"] == 1
            assert result["moved_base"] == "2.00000000"
            assert result["crossed_group_base"] == "4.00000000"
            assert result["raw_native_time_vs_bars"]["different_economic_bins"] == 0
            assert (
                result["assigned_on_aggregate_time_vs_aggregates"][
                    "different_economic_bins"
                ]
                == 0
            )
            assert result["aggregate_vs_bars"]["different_economic_bins"] == 2
            comparison = result["raw_native_time_vs_bars"]
            assert (
                comparison["left_total_base"]
                == comparison["right_total_base"]
                == "120.00000000"
            )
            assert (
                comparison["left_buy_base"]
                == comparison["right_buy_base"]
                == ("56.00000000" if leg == "spot" else "64.00000000")
            )
            assert comparison["right_only"] == 1410
            assert comparison["right_only_nonzero_bins"] == 0
            bars = pq.read_table(paths[leg, "1m"]).to_pylist()
            trades = pq.read_table(paths[leg, "trades"]).to_pylist()
            aggregates = pq.read_table(paths[leg, "aggTrades"]).to_pylist()
            assert len(bars) == 1440
            assert len(trades) == 60
            assert len(aggregates) == 30
            assert all(
                START_NS <= trade["event_ns"] < END_NS
                for product in (trades, aggregates)
                for trade in product
            )
            assert [trade["id"] for trade in trades[2:4]] == [102, 103]
            assert [trade["event_ns"] for trade in trades[2:4]] == [
                START_NS + MINUTE_NS - 1_000_000,
                START_NS + MINUTE_NS + 1_000_000,
            ]
            assert (aggregates[1]["first_id"], aggregates[1]["last_id"]) == (102, 103)
            assert aggregates[1]["event_ns"] == trades[3]["event_ns"]
            active = [[] for _ in range(30)]
            for trade in trades:
                active[(trade["event_ns"] - START_NS) // MINUTE_NS].append(trade)
            factor = 1000 if leg == "spot" else 1_000_000
            last_close = Decimal(104 if leg == "spot" else 106)
            assert bars[29]["close"] == last_close
            assert bars[29]["trade_count"] == 2
            assert bars[30]["event_ns"] == END_NS
            assert sum(bar["volume"] for bar in bars) == Decimal(120)
            assert sum(bar["quote_volume"] for bar in bars) == Decimal(
                12240 if leg == "spot" else 12480
            )
            assert sum(bar["buy_quote_volume"] for bar in bars) == Decimal(
                5720 if leg == "spot" else 6648
            )
            for minute, bar in enumerate(bars):
                opening = START_NS + minute * MINUTE_NS
                assert bar["event_ns"] == opening
                assert bar["source_time"] == opening // factor
                assert bar["close_ns"] == opening + MINUTE_NS - factor
                assert bar["source_close_time"] == (opening + MINUTE_NS) // factor - 1
                if minute < 30:
                    members = active[minute]
                    prices = [trade["price"] for trade in members]
                    assert [bar[name] for name in ("open", "high", "low", "close")] == [
                        prices[0],
                        max(prices),
                        min(prices),
                        prices[-1],
                    ]
                    assert bar["trade_count"] == len(members)
                    assert bar["volume"] == sum(trade["quantity"] for trade in members)
                    assert bar["quote_volume"] == sum(
                        trade["notional"] for trade in members
                    )
                    assert bar["buy_volume"] == sum(
                        trade["quantity"]
                        for trade in members
                        if not trade["buyer_maker"]
                    )
                    assert bar["buy_quote_volume"] == sum(
                        trade["notional"]
                        for trade in members
                        if not trade["buyer_maker"]
                    )
                else:
                    assert all(
                        bar[name] == last_close
                        for name in ("open", "high", "low", "close")
                    )
                    assert all(
                        bar[name] == 0
                        for name in (
                            "volume",
                            "quote_volume",
                            "trade_count",
                            "buy_volume",
                            "buy_quote_volume",
                        )
                    )
        assert report["paired"]["opposite_signed_increment_bins"] > 0


def test_actual_view_populates_six_lanes_and_never_exposes_household_identifiers(
    corpus,
):
    root, _ = corpus
    view = _view(root)
    assert view["evidence"] == "controlled"
    assert view["start_ns"] == str(DEFAULT_START_NS)
    assert view["valid_ns"] == str(END_NS)
    assert {lane["id"] for lane in view["lanes"]} == {
        "datasets",
        "flow",
        "cohort",
        "forced",
        "thresholds",
        "zones",
    }
    for lane in view["lanes"]:
        assert lane["status"] in ("ready", "partial"), lane
        assert lane["rows"], lane
        assert len(lane["rows"]) <= 60
    flow = _lane(view, "flow")
    assert flow["total"] <= 60
    for identity in ("flow", "thresholds", "zones"):
        assert any(
            tile["value"] is not None for tile in _lane(view, identity)["tiles"]
        ), identity
    assert len({tile["x"] for tile in _lane(view, "zones")["tiles"]}) >= 2
    encoded = json.dumps(view)
    assert "protocol-a" not in encoded
    assert "protocol-b" not in encoded
    assert "0xdfc24" not in encoded
    assert "controlled" in encoded
    cohort = _lane(view, "cohort")
    cells = dict(zip(cohort["columns"], cohort["rows"][0]["values"]))
    assert cells["Long"] == "510"
    assert cells["Short"] == "204"
    assert cells["Net"] == "306"
    assert '"failed": 1' in cells["Coverage and attrition"]
    assert '"exited": 1' in cells["Coverage and attrition"]


def test_hypothetical_lots_discriminate_price_time_and_conserve_each_side(corpus):
    root, _ = corpus
    # Independent cut identities, known lot sizes, unknown mass and signed
    # snapshot impulses (not inferred trades or liquidations).
    expected_cuts = {
        0: ((1, 2, 5), 2, None),
        5: ((2, 3, 3), 2, (1, 1, -2, 0)),
        10: ((3, 1, 4), 2, (1, -2, 1, 0)),
        15: ((2, 1, 4), 3, (-1, 0, 0, 1)),
        20: ((1, 2, 3), 4, (-1, 1, -1, 1)),
        25: ((1, 3, 2), 4, (0, 1, -1, 0)),
    }
    catalog = Catalog(root)
    with catalog.pin() as bundle:
        records = pq.read_table(
            catalog.path(bundle.facts["evidence:controlled-scenarios"])
        ).to_pylist()
    payloads = [json.loads(record["payload"]) for record in records]
    assert len(records) == 12
    assert {(record["key"], record["valid_ns"]) for record in records} == {
        (f"controlled-{name}-reserve-{minute}", START_NS + minute * MINUTE_NS)
        for name in ("low", "high")
        for minute in (0, 5, 10, 15, 20, 25)
    }
    assert {(p["scenario_id"], p["cutoff_ns"]) for p in payloads} == {
        (f"controlled-{name}-reserve", START_NS + minute * MINUTE_NS)
        for name in ("low", "high")
        for minute in (0, 5, 10, 15, 20, 25)
    }
    previous_sizes = {}
    private_ids = {lot["lot_id"] for p in payloads for lot in p["lots"]}
    for p in payloads:
        assert len({lot["lot_id"] for lot in p["lots"]}) == len(p["lots"])
        assert p["oi_base"] == "10"
        minute = (p["cutoff_ns"] - START_NS) // MINUTE_NS
        sizes, unknown, _ = expected_cuts[minute]
        for side in ("long", "short"):
            lots = [lot for lot in p["lots"] if lot["side"] == side]
            assert sum(Fraction(lot["size_base"]) for lot in lots) == 10
            assert {lot["entry"] for lot in lots} == {"98", "100", "102", None}
            assert all(lot["created_ns"] <= p["cutoff_ns"] for lot in lots)
            by_entry = {lot["entry"]: Fraction(lot["size_base"]) for lot in lots}
            assert by_entry == dict(zip(("98", "100", "102", None), (*sizes, unknown)))
            previous_sizes[p["scenario_id"], side, minute] = tuple(
                by_entry[entry] for entry in ("98", "100", "102", None)
            )
        assert p["known_ns"] == p["mark"]["known_ns"] == p["cutoff_ns"]
        assert p["schedule"]["version"] == "controlled-two-tiers-v1"
        assert any("explicitly hypothetical" in text for text in p["assumptions"])
    for name in ("low", "high"):
        for side in ("long", "short"):
            for minute, (_, _, impulse) in expected_cuts.items():
                if impulse is None:
                    continue
                current = previous_sizes[f"controlled-{name}-reserve", side, minute]
                prior = previous_sizes[f"controlled-{name}-reserve", side, minute - 5]
                assert (
                    tuple(now - before for now, before in zip(current, prior))
                    == impulse
                )
                assert sum(impulse) == 0

    profiles = {}
    expected_bins = {}
    for minute, (sizes, unknown, _) in expected_cuts.items():
        step = minute // 5
        cut = START_NS + minute * MINUTE_NS
        view = _view(root, start_ns=cut, valid_ns=cut + 5 * MINUTE_NS - 1)
        zones = _lane(view, "zones")
        assert zones["omitted"] == 0
        cells = [dict(zip(zones["columns"], item["values"])) for item in zones["rows"]]
        bins = [cell for cell in cells if cell["Price low"] is not None]
        assert len(bins) == len(zones["tiles"]) == 12
        assert len({tile["y"] for tile in zones["tiles"]}) >= 3
        encoded = json.dumps(view)
        assert all(lot_id not in encoded for lot_id in private_ids)
        assert "synthetic_lot_id" not in encoded
        assert "collateral_quote" not in encoded
        for alternative, name in enumerate(("low", "high")):
            for side in ("long", "short"):
                selected = [
                    cell
                    for cell in cells
                    if f"controlled-{name}-reserve:" in cell["Series"]
                    and cell["Side"] == side
                ]
                located = [cell for cell in selected if cell["Price low"] is not None]
                partition = {
                    cell["State"]: Fraction(cell["Base size"])
                    for cell in selected
                    if cell["Price low"] is None
                }
                assert sum(partition.values()) == 10
                assert partition["located"] == sum(sizes)
                assert partition["unknown_entry_or_collateral"] == unknown
                assert sum(Fraction(cell["Base size"]) for cell in located) == sum(
                    sizes
                )
                assert len({cell["Price low"] for cell in located}) == 3
                assert len({cell["Base size"] for cell in located}) >= 2
                # Independent isolated-linear roots: all these authored lot
                # notionals stay below the unchanged 800-USDT tier boundary.
                expected = {}
                rate = Fraction(8 if alternative else 6, 1000)
                for size, entry, reserve in zip(sizes, (98, 100, 102), (5, 12, 22)):
                    collateral_per_base = reserve + step + 4 * alternative
                    root_price = (
                        Fraction(entry - collateral_per_base) / (1 - rate)
                        if side == "long"
                        else Fraction(entry + collateral_per_base) / (1 + rate)
                    )
                    low = (root_price // 5) * 5
                    expected[(str(low), str(low + 5))] = str(size)
                actual = {
                    (cell["Price low"], cell["Price high"]): cell["Base size"]
                    for cell in located
                }
                assert actual == expected
                expected_bins[name, side, str(cut)] = expected
                assert all(cell["Time start ns"] == str(cut) for cell in selected)
                assert all(cell["Mark"] == str(100 + step // 2) for cell in selected)
                assert all(
                    cell["Schedule"] == "controlled-two-tiers-v1" for cell in selected
                )
                profiles.setdefault((name, side), []).append(actual)
    assert all(
        len({tuple(sorted(p.items())) for p in values}) == 6
        for values in profiles.values()
    )
    for query, minutes in (
        ({}, (10, 15, 20, 25)),
        ({"start_ns": START_NS, "limit": 240}, (0, 5, 10, 15, 20, 25)),
    ):
        first = _lane(_view(root, **query), "zones")
        limit = query.get("limit", 60)
        rows = []
        tiles = []
        for offset in range(0, first["total"], limit):
            page = (
                first
                if offset == 0
                else _lane(_view(root, **query, offset=offset), "zones")
            )
            assert len(page["rows"]) == min(limit, first["total"] - offset)
            assert len(page["rows"]) <= 240
            assert page["total"] == first["total"]
            assert page["omitted"] == page["total"] - len(page["rows"])
            assert {tile["key"] for tile in page["tiles"]} <= {
                row["key"] for row in page["rows"]
            }
            rows.extend(page["rows"])
            tiles.extend(page["tiles"])
        assert len(rows) == len({row["key"] for row in rows}) == first["total"]
        assert len(tiles) == len({tile["key"] for tile in tiles}) == 12 * len(minutes)
        cells = [dict(zip(first["columns"], row["values"])) for row in rows]
        assert {cell["Time start ns"] for cell in cells} == {
            str(START_NS + minute * MINUTE_NS) for minute in minutes
        }
        for minute in minutes:
            cut = str(START_NS + minute * MINUTE_NS)
            for name in ("low", "high"):
                for side in ("long", "short"):
                    actual = {
                        (cell["Price low"], cell["Price high"]): cell["Base size"]
                        for cell in cells
                        if cell["Time start ns"] == cut
                        and f"controlled-{name}-reserve:" in cell["Series"]
                        and cell["Side"] == side
                        and cell["Price low"] is not None
                    }
                    assert actual == expected_bins[name, side, cut]
        assert all(
            int(row["valid_ns"]) <= END_NS
            for row in rows
            if row["valid_ns"] is not None
        )


@pytest.mark.parametrize("missing", ["population", "mark"])
def test_missing_scenario_inputs_stay_missing_without_fabricated_bins(corpus, missing):
    root, receipt = corpus
    catalog = Catalog(root)
    with catalog.pin() as bundle:
        facts = dict(bundle.facts)
        records = pq.read_table(
            catalog.path(facts["evidence:controlled-scenarios"])
        ).to_pylist()
        context = dict(bundle.context)
    del facts["evidence:controlled-scenarios"]
    known = time.time_ns()
    with catalog.writer("controlled-missing-scenario") as writer:
        if missing == "mark":
            for record in records:
                record["payload"] = json.loads(record["payload"])
                record["payload"]["mark"] = None
                record["known_ns"] = known
            buffer, meta = encode_packet(
                "controlled-scenarios",
                records,
                source="controlled",
                evidence_class="controlled",
                rights_reference="authored-controlled-fixture",
                expires_ns=known + 60_000_000_000,
            )
            staged = root / "authored-inputs" / "missing-mark.parquet"
            staged.write_bytes(memoryview(buffer))
            facts["evidence:controlled-scenarios"] = writer.put(staged, meta)
        writer.publish(facts, context)
    zones = _lane(
        _view(root, start_ns=DEFAULT_START_NS, valid_ns=EARLIER_NS - 1), "zones"
    )
    assert zones["tiles"] == []
    if missing == "population":
        assert zones["status"] == "unavailable"
        assert zones["rows"] == []
    else:
        cells = [dict(zip(zones["columns"], item["values"])) for item in zones["rows"]]
        partitions = {}
        for cell in cells:
            assert cell["Price low"] is None
            assert cell["Mark"] is None
            if cell["Base size"] is not None:
                partitions.setdefault((cell["Series"], cell["Side"]), {})[
                    cell["State"]
                ] = Fraction(cell["Base size"])
        assert len(partitions) == 4
        for partition in partitions.values():
            assert sum(partition.values()) == 10
            assert partition["missing_mark"] == 8
            assert partition["unknown_entry_or_collateral"] == 2
            assert partition["located"] == 0
    assert _lane(_view(root, bundle=receipt["second_bundle"]), "zones")["tiles"]


def test_revision_pins_historical_valid_state_and_rollback_are_real_publications(
    corpus,
):
    root, receipt = corpus
    catalog = Catalog(root)
    old = _view(root, known_ns=int(receipt["first_known_ns"]))
    current = _view(root)
    assert old["bundle"] == receipt["first_bundle"]
    assert current["bundle"] == receipt["second_bundle"]
    assert _lane(old, "cohort")["rows"][0]["values"][1] == "408"
    assert _lane(current, "cohort")["rows"][0]["values"][1] == "510"
    earlier = _view(root, valid_ns=EARLIER_NS)
    assert _lane(earlier, "cohort")["rows"][0]["values"][1:3] == ["300", "200"]
    with pytest.raises(Unavailable):
        with catalog.pin(receipt["second_bundle"], int(receipt["first_known_ns"])):
            pass
    rollback = catalog.rollback(
        receipt["first_bundle"], reason="controlled qualification rollback"
    )
    assert rollback.known_ns > int(receipt["second_known_ns"])
    restored = _view(root)
    assert restored["bundle"] == rollback.id
    assert _lane(restored, "cohort")["rows"][0]["values"][1] == "408"
    assert (
        _view(root, bundle=receipt["second_bundle"])["bundle"]
        == receipt["second_bundle"]
    )


def test_sensor_gap_is_missing_not_zero_and_input_actor_scope_is_fixed(corpus):
    root, _ = corpus
    catalog = Catalog(root)
    with catalog.pin() as bundle:
        actors = set()
        for key, fact in bundle.facts.items():
            if not key.startswith("evidence:"):
                continue
            for record in pq.read_table(catalog.path(fact)).to_pylist():
                payload = json.loads(record["payload"])
                if "member_id" in payload:
                    actors.add(payload["member_id"])
                if record["kind"] == "scenario":
                    for side in ("long", "short"):
                        assert (
                            sum(
                                int(lot["size_base"])
                                for lot in payload["lots"]
                                if lot["side"] == side
                            )
                            == 10
                        )
        assert actors == {f"protocol-{letter}" for letter in "abcde"}
    observed = _view(root, basis="observed")
    flow = _lane(observed, "flow")
    gap = next(
        row
        for row in flow["rows"]
        if row["key"] == f"observed:bybit-perp:{START_NS + 12 * MINUTE_NS}"
    )
    assert gap["reason"]
    assert gap["values"][4] is None
    assert gap["values"][5] is None


@pytest.mark.parametrize("start", [START_NS - MINUTE_NS, END_NS])
def test_quiet_archive_does_not_certify_unknown_live_support(corpus, start):
    root, _ = corpus
    flow = _lane(
        _view(root, basis="observed", start_ns=start, valid_ns=start + MINUTE_NS),
        "flow",
    )
    assert flow["status"] == "unavailable"
    assert flow["rows"] == []
    assert flow["tiles"] == []
    boundary = _lane(
        _view(
            root,
            basis="observed",
            start_ns=min(start, END_NS - MINUTE_NS),
            valid_ns=max(start + MINUTE_NS, START_NS + MINUTE_NS),
        ),
        "flow",
    )
    assert boundary["status"] == "partial"
    unknown = [row for row in boundary["rows"] if row["values"][1] == str(start)]
    assert unknown
    for row in unknown:
        cells = dict(zip(boundary["columns"], row["values"], strict=True))
        assert cells["observed_members"] == "0"
        assert cells["full_net_BTC"] is None
        assert cells["CVD_BTC"] is None
        assert cells["divergence"] is None
        assert row["reason"]
    catalog = Catalog(root)
    with catalog.pin() as bundle:
        fact = bundle.facts["evidence:controlled-sensors"]
        records = pq.read_table(catalog.path(fact)).to_pylist()
        for record in records:
            assert START_NS <= record["valid_ns"] < END_NS
            payload = json.loads(record["payload"])
            if record["kind"] == "flow_coverage":
                assert START_NS <= payload["start_ns"] < payload["end_ns"] <= END_NS


def test_refuses_shared_existing_git_and_external_inputs_without_writes(tmp_path):
    tmp_path.chmod(0o700)
    existing = tmp_path / "existing"
    existing.mkdir()
    with pytest.raises(ValueError, match="absent"):
        populate(existing)
    assert not list(existing.iterdir())
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    with pytest.raises(ValueError, match="private"):
        populate(shared / "absent")
    assert not (shared / "absent").exists()
    assert not list(shared.iterdir())
    checkout = tmp_path / "checkout"
    checkout.mkdir(mode=0o700)
    (checkout / ".git").mkdir()
    with pytest.raises(ValueError, match="Git"):
        populate(checkout / "absent")
    assert not (checkout / "absent").exists()
    assert set(checkout.iterdir()) == {checkout / ".git"}
    assert not list((checkout / ".git").iterdir())
    with pytest.raises(SystemExit) as error:
        main(
            [
                "--root",
                str(tmp_path / "unused"),
                "--input",
                "https://example.invalid/data",
            ]
        )
    assert error.value.code == 2
    assert not (tmp_path / "unused").exists()


def test_repeated_authoring_preserves_archive_bytes_and_economics(corpus, tmp_path):
    first_root, _ = corpus
    second_root = tmp_path / "second-controlled"
    populate(second_root)
    for leg in ("spot", "um"):
        for product in ("aggTrades", "trades", "1m"):
            relative = f"authored-inputs/{leg}/BTCUSDT-{product}-{DAY}.zip"
            assert (first_root / relative).read_bytes() == (
                second_root / relative
            ).read_bytes()
    first = _lane(_view(first_root), "cohort")["rows"][0]["values"]
    second = _lane(_view(second_root), "cohort")["rows"][0]["values"]
    assert first == second


def test_native_forced_roles_remain_distinct_after_public_projection(corpus):
    root, _ = corpus
    forced = _lane(_view(root), "forced")
    cells = [dict(zip(forced["columns"], row["values"])) for row in forced["rows"]]
    quantities = {
        (cell["Role"], cell["Value"]) for cell in cells if cell["Kind"] == "quantity"
    }
    prices = {
        (cell["Role"], cell["Value"]) for cell in cells if cell["Kind"] == "price"
    }
    assert {("original", "10"), ("last", "5/4"), ("accumulated", "15/4")} <= quantities
    assert {
        ("order", "100"),
        ("average_execution", "199/2"),
        ("bankruptcy", "94"),
        ("bankruptcy", "108"),
    } <= prices
    assert any(cell["Side semantics"] == "closing_order" for cell in cells)
    assert any(cell["Side semantics"] == "position" for cell in cells)
