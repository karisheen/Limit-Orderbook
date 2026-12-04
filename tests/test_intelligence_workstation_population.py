"""PR9 authored inputs traverse the real codec, publications and six-lane view."""

from collections import defaultdict
from fractions import Fraction
import json
import os
import socket
import stat
import time

import pyarrow.parquet as pq
import pytest

from src.market_intelligence.catalog import Catalog, Unavailable
from src.market_intelligence.view import render_view
from src.market_intelligence.view_model import ViewQuery
from tools import pr8_population as pr8
from tools import pr9_population as pr9


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    parent = tmp_path_factory.mktemp("pr9-population")
    parent.chmod(0o700)
    root = parent / "private-catalog"

    def denied(*args, **kwargs):
        raise AssertionError("Controlled authoring cannot acquire external data")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(socket.socket, "connect", denied)
        patch.setattr("src.market_intelligence.policy.admit_space", denied)
        before = time.time_ns()
        receipt = pr9.populate(root)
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
    encoded = render_view(root, query, deadline=time.monotonic() + 10)
    assert len(encoded) <= 2 * 1024 * 1024
    result = json.loads(encoded)
    assert result["status"] == "ready", result
    return result


def _lane(view, identity):
    return next(item for item in view["lanes"] if item["id"] == identity)


def _cells(lane):
    return [
        dict(zip(lane["columns"], item["values"], strict=True)) for item in lane["rows"]
    ]


def _exact(value):
    numerator, separator, denominator = value.partition("/")
    return (
        Fraction(numerator) / Fraction(denominator)
        if separator
        else Fraction(numerator)
    )


def _payloads(root, packet):
    catalog = Catalog(root)
    with catalog.pin() as bundle:
        records = pq.read_table(
            catalog.path(bundle.facts[f"evidence:controlled-{packet}"])
        ).to_pylist()
    return [json.loads(record["payload"]) for record in records]


def test_native_contract_cells_preserve_quotes_classes_and_summary_economics(corpus):
    root, _ = corpus
    view = _view(root)
    cohort = _lane(view, "cohort")
    cells = _cells(cohort)
    assert len(cells) == 26
    assert all(
        value is None or (isinstance(value, str) and value)
        for row in cohort["rows"]
        for value in row["values"]
    )
    market_cells = [cell for cell in cells if cell["Row kind"] == "market cell"]
    assert {cell["Cohort"] for cell in market_cells} == {
        "Long-only",
        "Short-only",
        "Mixed",
    }
    assert {cell["Contract"] for cell in market_cells} == {
        "pr9-btc-usdt",
        "pr9-eth-usdt",
        "pr9-sol-usdc",
        "pr9-btc-usdc",
        "pr9-avax-usdt",
        "pr9-link-usdt",
        "pr9-doge-usdt",
        "pr9-ada-usdt",
    }
    for quote, count in (("USDT", 6), ("USDC", 2)):
        for cohort_class in ("Long-only", "Short-only", "Mixed"):
            assert (
                len(
                    {
                        cell["Contract"]
                        for cell in market_cells
                        if cell["Quote"] == quote and cell["Cohort"] == cohort_class
                    }
                )
                == count
            )
    summaries = {
        cell["Quote"]: cell for cell in cells if cell["Row kind"] != "market cell"
    }
    assert all(
        cell[dimension] is None
        for cell in summaries.values()
        for dimension in ("Cohort", "Market", "Contract", "DEX", "Base")
    )
    assert all(
        row["reason"]
        == "Quote summary; cohort, market, contract, DEX and base dimensions are not applicable"
        for row, cell in zip(cohort["rows"], cells, strict=True)
        if cell["Row kind"] == "quote summary"
    )
    assert {
        quote: tuple(_exact(cell[field]) for field in ("Long", "Short", "Net"))
        for quote, cell in summaries.items()
    } == {
        "USDT": tuple(Fraction(value) for value in ("935.625", "451.5", "484.125")),
        "USDC": (Fraction(557), Fraction(1260), Fraction(-703)),
    }
    assert all(
        '"failed": 2' in cell["Coverage and attrition"] for cell in summaries.values()
    )
    assert all(
        '"exited": 1' in cell["Coverage and attrition"] for cell in summaries.values()
    )
    assert all(
        "confirmed_empty_cells=2" in cell["Coverage and attrition"]
        for cell in summaries.values()
    )
    for quote, summary in summaries.items():
        selected = [cell for cell in market_cells if cell["Quote"] == quote]
        for field in ("Long", "Short", "Gross", "Net"):
            assert sum(Fraction(cell[field]) for cell in selected) == Fraction(
                summary[field]
            )
    by_cell = {(cell["Cohort"], cell["Contract"]): cell for cell in market_cells}
    # Member d has no short USDT exposure but a short at another DEX in USDC:
    # its 204 USDT belongs to Mixed, not Long-only. Classification is not per quote.
    assert by_cell["Mixed", "pr9-btc-usdt"]["Long"] == "306"
    assert by_cell["Long-only", "pr9-btc-usdt"]["Long"] == "408"
    assert by_cell["Mixed", "pr9-btc-usdc"]["Short"] == "721"
    btc = [cell for cell in market_cells if cell["Market"] == "BTC"]
    assert {
        (cell["Contract"], cell["DEX"], cell["Base"], cell["Quote"]) for cell in btc
    } == {
        ("pr9-btc-usdt", '(default DEX: "")', "BTC", "USDT"),
        ("pr9-btc-usdc", "synthetic", "BTC", "USDC"),
    }
    assert _exact(by_cell["Mixed", "pr9-ada-usdt"]["Bias"]) == Fraction(1, 3)
    # Reconstruct every market cell from native source quantities and marks,
    # independently of the cohort projector and normalized display geometry.
    payloads = _payloads(root, "positions")
    valid = pr8.END_NS - 1_000_000_000
    marks = {
        (p["source"], p["dex"], p["coin"], p["contract_id"], p["base_unit"]): p
        for p in payloads
        if "price" in p and p["source_ns"] == valid
    }
    classes = dict(
        zip(
            pr9._MEMBERS[:4], ("Long-only", "Short-only", "Mixed", "Mixed"), strict=True
        )
    )
    expected = defaultdict(list)
    for p in payloads:
        if (
            "positions" not in p
            or p["source_ns"] != valid
            or p["member_id"] not in classes
        ):
            continue
        for position in p["positions"]:
            native = (
                p["source"],
                p["dex"],
                position["coin"],
                position["contract_id"],
                position["base_unit"],
            )
            mark = marks[native]
            expected[
                (p["source"], classes[p["member_id"]], *native[1:], mark["quote_unit"])
            ].append(Fraction(position["signed_size"]) * Fraction(mark["price"]))
    actual_keys = set()
    for row, cell in zip(cohort["rows"], cells, strict=True):
        assert row["source"] == "controlled / controlled"
        if cell["Row kind"] != "market cell":
            continue
        key = (
            pr8.SOURCE,
            cell["Cohort"],
            "" if cell["DEX"] == '(default DEX: "")' else cell["DEX"],
            cell["Market"],
            cell["Contract"],
            cell["Base"],
            cell["Quote"],
        )
        actual_keys.add(key)
        exposures = expected[key]
        long = sum((value for value in exposures if value > 0), Fraction())
        short = -sum((value for value in exposures if value < 0), Fraction())
        gross, net = long + short, long - short
        for field, value in (
            ("Long", long),
            ("Short", short),
            ("Gross", gross),
            ("Net", net),
            ("Bias", net / gross),
            ("Long share", long / gross),
            ("HHI", sum((abs(value) / gross) ** 2 for value in exposures)),
            ("Largest share", max(abs(value) for value in exposures) / gross),
        ):
            assert _exact(cell[field]) == value
        assert (
            cell["Long/short"] is None
            if not short
            else _exact(cell["Long/short"]) == long / short
        )
        assert int(cell["Eligible accounts"]) == len(exposures)
    assert actual_keys == set(expected)
    encoded = json.dumps(view)
    assert all(member not in encoded for member in pr9._MEMBERS)
    assert "payload_sha256" not in encoded
    assert "member_id" not in encoded
    assert "lot_id" not in encoded


def test_actual_publications_and_historical_class_changes_are_not_painted(corpus):
    root, receipt = corpus
    first = _view(root, known_ns=int(receipt["first_known_ns"]))
    current = _view(root)
    historical = _view(root, valid_ns=pr8.EARLIER_NS)
    historical_first = _view(
        root, valid_ns=pr8.EARLIER_NS, known_ns=int(receipt["first_known_ns"])
    )
    assert first["bundle"] == receipt["first_bundle"]
    assert current["bundle"] == receipt["second_bundle"]
    first_usdt = next(
        cell
        for cell in _cells(_lane(first, "cohort"))
        if cell["Quote"] == "USDT" and cell["Row kind"] != "market cell"
    )
    current_usdt = next(
        cell
        for cell in _cells(_lane(current, "cohort"))
        if cell["Quote"] == "USDT" and cell["Row kind"] != "market cell"
    )
    assert first_usdt["Long"] == "833.625"
    assert current_usdt["Long"] == "935.625"
    earlier_cells = _cells(_lane(historical, "cohort"))
    assert earlier_cells == _cells(_lane(historical_first, "cohort"))
    earlier_usdt = next(
        cell
        for cell in earlier_cells
        if cell["Quote"] == "USDT" and cell["Row kind"] != "market cell"
    )
    assert (_exact(earlier_usdt["Long"]), _exact(earlier_usdt["Short"])) == (
        Fraction("859.4375"),
        Fraction("419.25"),
    )
    earlier_mixed = next(
        cell
        for cell in earlier_cells
        if cell["Cohort"] == "Mixed" and cell["Contract"] == "pr9-btc-usdt"
    )
    assert earlier_mixed["Long"] == "100"
    with pytest.raises(Unavailable):
        with Catalog(root).pin(
            receipt["second_bundle"], int(receipt["first_known_ns"])
        ):
            pass
    assert (
        _view(root, bundle=receipt["first_bundle"])["bundle"] == receipt["first_bundle"]
    )


def test_first_page_links_real_time_price_bins_with_nonuniform_mass(corpus):
    root, _ = corpus
    view = _view(root)
    assert {item["id"] for item in view["lanes"]} == {
        "datasets",
        "flow",
        "cohort",
        "forced",
        "thresholds",
        "zones",
    }
    for identity, mass_field in (("forced", "Value"), ("zones", "Base size")):
        lane = _lane(view, identity)
        assert len(lane["rows"]) <= 60
        assert lane["omitted"] == lane["total"] - len(lane["rows"]) > 0
        by_key = {
            item["key"]: cell
            for item, cell in zip(lane["rows"], _cells(lane), strict=True)
        }
        linked = [by_key[tile["key"]] for tile in lane["tiles"]]
        assert len({cell["Time start ns"] for cell in linked}) >= 3
        assert len({cell["Price low"] for cell in linked}) >= 4
        assert len({cell[mass_field] for cell in linked}) >= 3
        for tile in lane["tiles"]:
            assert tile["value"] == by_key[tile["key"]][mass_field]
            assert 0 <= tile["x0"] <= tile["x1"] <= 1000
            assert 0 <= tile["y0"] <= tile["y1"] <= 1000
    zones = _lane(view, "zones")
    zone_cells = {
        row["key"]: cell for row, cell in zip(zones["rows"], _cells(zones), strict=True)
    }
    primary_by_side = {"long": defaultdict(list), "short": defaultdict(list)}
    for tile in zones["tiles"]:
        cell = zone_cells[tile["key"]]
        if cell["Series"].startswith("controlled:pr9-disjoint-inventory:"):
            primary_by_side[cell["Side"]][int(cell["Time start ns"])].append(cell)
    expected_cuts = {
        pr8.START_NS + minute * pr8.MINUTE_NS for minute in (10, 15, 20, 25)
    }
    for by_cut in primary_by_side.values():
        assert set(by_cut) == expected_cuts
        for cells in by_cut.values():
            bands = sorted(
                (Fraction(cell["Price low"]), Fraction(cell["Price high"]))
                for cell in cells
            )
            assert len(bands) == len(set(bands)) >= 4
            assert all(right[0] - left[1] >= 2 for left, right in zip(bands, bands[1:]))
            assert len({Fraction(cell["Base size"]) for cell in cells}) == len(bands)
    thresholds = _lane(_view(root, limit=240), "thresholds")
    assert (
        len(
            {
                cell["Price unit"]
                for cell in _cells(thresholds)
                if cell["Price low"] is not None
            }
        )
        >= 3
    )
    assert any(
        cell["State"] == "null_threshold" and cell["Base size"] == "3"
        for cell in _cells(thresholds)
    )


def test_same_time_scenario_alternatives_solve_separately_and_retain_unknown_mass(
    corpus,
):
    root, _ = corpus
    payloads = _payloads(root, "scenarios")
    scenarios = {p["scenario_id"] for p in payloads}
    assert scenarios == {"pr9-disjoint-inventory", "pr9-reserve-alternative"}
    cuts = {
        scenario: {p["cutoff_ns"] for p in payloads if p["scenario_id"] == scenario}
        for scenario in scenarios
    }
    assert len(cuts["pr9-disjoint-inventory"]) == 6
    assert cuts["pr9-disjoint-inventory"] == cuts["pr9-reserve-alternative"]
    for cut in cuts["pr9-disjoint-inventory"]:
        alternatives = [p for p in payloads if p["cutoff_ns"] == cut]
        assert alternatives[0]["assumptions"] != alternatives[1]["assumptions"]
        assert alternatives[0]["lots"] != alternatives[1]["lots"]
    for p in payloads:
        cut = p["cutoff_ns"]
        lane = _lane(
            _view(root, start_ns=cut, valid_ns=cut + 5 * pr8.MINUTE_NS - 1, limit=240),
            "zones",
        )
        cells = [
            cell
            for cell in _cells(lane)
            if cell["Series"].startswith(f"controlled:{p['scenario_id']}:")
        ]
        assert cells
        for row, cell in zip(lane["rows"], _cells(lane), strict=True):
            if cell["Series"] == "Alternative range (not additive)":
                assert row["source"] == "Versioned scenario alternatives"
                assert cell["Base size"] is None
            else:
                assert row["source"] == "controlled / controlled / hypothetical"
        assert lane["omitted"] == 0
        by_key = {
            row["key"]: cell
            for row, cell in zip(lane["rows"], _cells(lane), strict=True)
        }
        for side in ("long", "short"):
            lots = [lot for lot in p["lots"] if lot["side"] == side]
            assert sum(Fraction(lot["size_base"]) for lot in lots) == 20
            assert len({lot["lot_id"] for lot in lots}) == len(lots)
            expected_bins = defaultdict(Fraction)
            unknown = Fraction(0)
            for lot in lots:
                size = Fraction(lot["size_base"])
                if lot["entry"] is None:
                    unknown += size
                    continue
                if lot["margin_mode"] != "isolated":
                    continue
                entry = Fraction(lot["entry"])
                collateral_per_base = Fraction(lot["collateral_quote"]) / size
                # Authored lots remain below the first 800-USDT tier. Independent
                # equity=maintenance+reserve roots, not geometry-derived values.
                rate = Fraction(5, 1000) + Fraction(lot["closing_reserve_rate"])
                threshold = (
                    (entry - collateral_per_base) / (1 - rate)
                    if side == "long"
                    else (entry + collateral_per_base) / (1 + rate)
                )
                low = threshold // 2 * 2
                expected_bins[str(low), str(low + 2)] += size
            assert len(expected_bins) >= 4
            if p["scenario_id"] == "pr9-disjoint-inventory":
                assert len(set(expected_bins.values())) == len(expected_bins)
            selected = [cell for cell in cells if cell["Side"] == side]
            actual_bins = {
                (cell["Price low"], cell["Price high"]): Fraction(cell["Base size"])
                for cell in selected
                if cell["Price low"] is not None
            }
            assert actual_bins == expected_bins
            selected_tiles = [
                tile
                for tile in lane["tiles"]
                if by_key[tile["key"]]["Series"].startswith(
                    f"controlled:{p['scenario_id']}:"
                )
                and by_key[tile["key"]]["Side"] == side
            ]
            tile_bins = {
                (
                    by_key[tile["key"]]["Price low"],
                    by_key[tile["key"]]["Price high"],
                ): Fraction(tile["value"])
                for tile in selected_tiles
            }
            assert len(selected_tiles) == len(tile_bins) == len(expected_bins)
            assert tile_bins == expected_bins
            partition = {
                cell["State"]: Fraction(cell["Base size"])
                for cell in selected
                if cell["Price low"] is None and cell["Base size"] is not None
            }
            assert sum(partition.values()) == 20
            assert partition["unknown_entry_or_collateral"] == unknown
            assert partition["unsupported_margin"] == 1
            assert partition["located"] == sum(expected_bins.values())
            assert sum(Fraction(tile["value"]) for tile in selected_tiles) == (
                20
                - partition["unknown_entry_or_collateral"]
                - partition["unsupported_margin"]
            )
            assert len(expected_bins) < sum(
                lot["entry"] is not None and lot["margin_mode"] == "isolated"
                for lot in lots
            )
        encoded = json.dumps(lane)
        assert all(lot["lot_id"] not in encoded for lot in p["lots"])


def test_native_forced_counts_and_roles_survive_paging(corpus):
    root, _ = corpus
    first = _lane(_view(root, start_ns=pr8.START_NS), "forced")
    rows = []
    tiles = []
    for offset in range(0, first["total"], 60):
        page = (
            first
            if offset == 0
            else _lane(_view(root, start_ns=pr8.START_NS, offset=offset), "forced")
        )
        assert page["total"] == first["total"]
        assert {tile["key"] for tile in page["tiles"]} <= {
            row["key"] for row in page["rows"]
        }
        rows.extend(page["rows"])
        tiles.extend(page["tiles"])
    assert len({row["key"] for row in rows}) == first["total"]
    assert len({tile["key"] for tile in tiles}) == len(tiles)
    cells = [dict(zip(first["columns"], row["values"], strict=True)) for row in rows]
    bins = [cell for cell in cells if cell["Kind"] == "report-count histogram"]
    for index, minute in enumerate((0, 2, 4, 6, 8, 10, 12, 14, 18, 22, 26, 29)):
        selected = [
            cell
            for cell in bins
            if cell["Time start ns"] == str(pr8.START_NS + minute * pr8.MINUTE_NS)
        ]
        assert {cell["Role"] for cell in selected} == {
            "order",
            "average_execution",
            "bankruptcy",
        }
        assert all(cell["Value"] == str(1 + index % 3) for cell in selected)
    assert {cell["Role"] for cell in cells if cell["Kind"] == "quantity"} >= {
        "original",
        "last",
        "accumulated",
    }
    assert {cell["Side semantics"] for cell in cells} >= {"closing_order", "position"}


def test_pr8_archive_and_multivenue_flow_are_reused_without_changing_pr8(corpus):
    root, _ = corpus
    legacy_root = root.parent / "legacy-catalog"
    pr8.populate(legacy_root)
    for leg in ("spot", "um"):
        for product in ("aggTrades", "trades", "1m"):
            relative = f"authored-inputs/{leg}/BTCUSDT-{product}-{pr8.DAY}.zip"
            assert (root / relative).read_bytes() == (
                legacy_root / relative
            ).read_bytes()
    legacy = _view(legacy_root)
    assert _lane(legacy, "cohort")["rows"][0]["values"][1:5] == [
        "510",
        "204",
        "714",
        "306",
    ]
    for basis in ("aggregate", "observed"):
        assert _cells(_lane(_view(root, basis=basis), "flow")) == _cells(
            _lane(_view(legacy_root, basis=basis), "flow")
        )
    for path in (root, *root.rglob("*")):
        assert not stat.S_IMODE(path.stat().st_mode) & 0o077
    receipt_path = root / "controlled-receipt.json"
    assert json.loads(receipt_path.read_text())["test_only"] is True


def test_pr9_cli_refuses_external_inputs_and_unsafe_roots(tmp_path, capsys):
    tmp_path.chmod(0o700)
    existing = tmp_path / "existing"
    existing.mkdir()
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    checkout = tmp_path / "checkout"
    checkout.mkdir(mode=0o700)
    (checkout / ".git").mkdir()
    for root in (existing, shared / "absent", checkout / "absent"):
        previous = os.umask(0o077)
        os.umask(previous)
        with pytest.raises(ValueError):
            pr9.populate(root)
        restored = os.umask(previous)
        assert restored == previous
    assert not list(existing.iterdir())
    assert not list(shared.iterdir())
    assert not (checkout / "absent").exists()
    with pytest.raises(SystemExit) as error:
        pr9.main(
            [
                "--root",
                str(tmp_path / "unused"),
                "--input",
                "https://example.invalid/data",
            ]
        )
    assert error.value.code == 2
    assert not (tmp_path / "unused").exists()
    capsys.readouterr()
    assert pr9.main(["--root", str(tmp_path / "cli-catalog")]) == 0
    output = capsys.readouterr().out
    assert "TEST ONLY" in output
    assert str(tmp_path) not in output
    assert "bundle" not in output
    assert "known_ns" not in output


def test_pr9_cli_reports_invalid_authored_evidence_without_private_details(
    tmp_path, monkeypatch, capsys
):
    tmp_path.chmod(0o700)
    original = pr9._scenario_records

    def invalid_records(known):
        records = original(known)
        records[0]["payload"]["assumptions"] = ["invalid entry/collateral label"]
        return records

    monkeypatch.setattr(pr9, "_scenario_records", invalid_records)
    with pytest.raises(SystemExit) as error:
        pr9.main(["--root", str(tmp_path / "invalid-catalog")])
    assert error.value.code == 2
    output = capsys.readouterr()
    assert "authored evidence failed validation" in output.err
    assert "private owned parent" not in output.err
    assert str(tmp_path) not in output.err
    assert "entry/collateral" not in output.err
    assert not output.out
