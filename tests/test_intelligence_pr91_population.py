"""PR9.1 controlled source facts cross the real publication and projection boundary."""

from collections import defaultdict
from fractions import Fraction
import json
import socket
import stat
import time

import pyarrow.parquet as pq
import pytest

from src.market_intelligence.catalog import Catalog
from src.market_intelligence.view import render_view
from src.market_intelligence.view_model import ViewQuery
from tools import pr8_population as pr8
from tools import pr91_population as pr91


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    parent = tmp_path_factory.mktemp("pr91-catalog")
    parent.chmod(0o700)
    root = parent / "private"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            socket.socket,
            "connect",
            lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("no network")),
        )
        start = time.time_ns()
        receipt = pr91.populate(root)
        end = time.time_ns()
    assert (
        start <= int(receipt["first_known_ns"]) < int(receipt["second_known_ns"]) <= end
    )
    assert all(
        not stat.S_IMODE(path.stat().st_mode) & 0o077
        for path in (root, *root.rglob("*"))
    )
    return root, receipt


def _packet(root, kind, bundle=None):
    catalog = Catalog(root)
    with catalog.pin(bundle) as pinned:
        fact = pinned.facts[f"evidence:controlled-{kind}"]
        assert fact.size < 1_048_576
        records = pq.read_table(catalog.path(fact)).to_pylist()
    assert len(records) < 512
    return [{**r, "payload": json.loads(r["payload"])} for r in records]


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


def _lane(view, name):
    return next(lane for lane in view["lanes"] if lane["id"] == name)


def _cells(lane):
    return [
        dict(zip(lane["columns"], row["values"], strict=True)) for row in lane["rows"]
    ]


def _fraction(value):
    return Fraction(value)


def test_native_contract_classification_exact_revisions_and_no_individual_leak(corpus):
    root, receipt = corpus
    first = _view(root, known_ns=int(receipt["first_known_ns"]))
    assert len(_packet(root, "forced")) == 48
    current = _view(root)
    earlier = _view(root, valid_ns=pr8.EARLIER_NS)
    assert first["bundle"] == receipt["first_bundle"]
    assert current["bundle"] == receipt["second_bundle"]
    assert _cells(_lane(earlier, "cohort")) == _cells(
        _lane(
            _view(
                root, valid_ns=pr8.EARLIER_NS, known_ns=int(receipt["first_known_ns"])
            ),
            "cohort",
        )
    )
    cells = _cells(_lane(current, "cohort"))
    markets = [cell for cell in cells if cell["Row kind"] == "market cell"]
    summaries = {
        cell["Quote"]: cell for cell in cells if cell["Row kind"] == "quote summary"
    }
    assert set(summaries) == {"USDT", "USDC"}
    assert {cell["Contract"] for cell in markets} == {
        market[2] for market in pr91._MARKETS
    }
    assert {cell["Cohort"] for cell in markets} == {"Long-only", "Short-only", "Mixed"}
    assert ("Long-only", "pr91-link-usdt") not in {
        (c["Cohort"], c["Contract"]) for c in markets
    }
    assert ("Short-only", "pr91-ada-usdt") not in {
        (c["Cohort"], c["Contract"]) for c in markets
    }
    assert all(
        cell["DEX"] == (market[0] or '(default DEX: "")') and cell["Quote"] == market[3]
        for cell in markets
        for market in pr91._MARKETS
        if cell["Contract"] == market[2]
    )
    # Independently recompute complete eligible members' signed native quantities;
    # missing/failed states and an exited account never become zero or a partial value.
    payloads = [r["payload"] for r in _packet(root, "positions")]
    marks = {
        (p["dex"], p["contract_id"]): Fraction(p["price"])
        for p in payloads
        if "price" in p and p["source_ns"] == pr8.END_NS - 1_000_000_000
    }
    accounts = {p["member_id"]: [] for p in payloads if "member_id" in p}
    for p in payloads:
        if p.get("source_ns") == pr8.END_NS - 1_000_000_000 and "positions" in p:
            accounts[p["member_id"]].append(p)
    exited = {p["member_id"] for p in payloads if p.get("state") == "exited"}
    confirmed_empty = sum(
        state["status"] == "ok" and not state["positions"]
        for member, states in accounts.items()
        if member not in exited
        for state in states
    )
    expected = defaultdict(lambda: [Fraction(0), Fraction(0)])
    for member, dex_states in accounts.items():
        if (
            len(dex_states) != 2
            or any(p["status"] != "ok" for p in dex_states)
            or member in exited
        ):
            continue
        signs = {
            1 if Fraction(position["signed_size"]) > 0 else -1
            for state in dex_states
            for position in state["positions"]
            if Fraction(position["signed_size"])
        }
        if not signs:
            continue
        label = (
            "Mixed" if len(signs) == 2 else "Long-only" if 1 in signs else "Short-only"
        )
        for state in dex_states:
            for position in state["positions"]:
                size = Fraction(position["signed_size"])
                if not size:
                    continue
                market = next(
                    m
                    for m in pr91._MARKETS
                    if m[0] == state["dex"] and m[2] == position["contract_id"]
                )
                value = abs(size) * marks[(state["dex"], position["contract_id"])]
                expected[label, market[2], market[3]][0 if size > 0 else 1] += value
    assert {
        (c["Cohort"], c["Contract"], c["Quote"]): (
            _fraction(c["Long"]),
            _fraction(c["Short"]),
        )
        for c in markets
    } == {key: tuple(values) for key, values in expected.items()}
    for quote, summary in summaries.items():
        partition = [c for c in markets if c["Quote"] == quote]
        for field in ("Long", "Short", "Gross", "Net"):
            assert _fraction(summary[field]) == sum(
                (_fraction(c[field]) for c in partition), Fraction()
            )
        assert '"failed": 2' in summary["Coverage and attrition"]
        assert '"exited": 1' in summary["Coverage and attrition"]
        assert '"absent": 1' in summary["Coverage and attrition"]
        # An empty result can be confirmed on one namespace even when its
        # sibling is missing. Such an account still contributes no inventory.
        assert (
            f"confirmed_empty_cells={confirmed_empty};"
            in summary["Coverage and attrition"]
        )
    first_summary = next(
        c
        for c in _cells(_lane(first, "cohort"))
        if c["Quote"] == "USDT" and c["Row kind"] == "quote summary"
    )
    assert (
        _fraction(summaries["USDT"]["Long"]) - _fraction(first_summary["Long"]) == 4200
    )
    assert summaries["USDT"]["Short"] == first_summary["Short"]
    assert all(member not in json.dumps(current) for member in pr91._MEMBERS)
    assert "lot_id" not in json.dumps(current)


def test_twenty_authored_cuts_native_solver_both_alternatives_and_page_selection(
    corpus,
):
    root, _ = corpus
    payloads = [r["payload"] for r in _packet(root, "scenarios")]
    assert len(payloads) == 40
    cuts = {p["scenario_id"]: {p["cutoff_ns"] for p in payloads} for p in payloads}
    assert set(cuts) == {"pr91-base-sensitivity", "pr91-reserve-sensitivity"}
    assert len(next(iter(cuts.values()))) == 20
    assert cuts["pr91-base-sensitivity"] == cuts["pr91-reserve-sensitivity"]
    assert pr8.START_NS + 12 * pr8.MINUTE_NS not in next(iter(cuts.values()))
    for p in payloads:
        assert p["mark"]["event_ns"] == p["cutoff_ns"]
        for side in ("long", "short"):
            lots = [lot for lot in p["lots"] if lot["side"] == side]
            assert len(lots) == len({lot["lot_id"] for lot in lots}) == 11
            assert sum(map(lambda lot: Fraction(lot["size_base"]), lots)) == 40
            assert (
                sum(Fraction(lot["size_base"]) for lot in lots if lot["entry"] is None)
                > 0
            )
    default = _lane(_view(root), "zones")
    page = {
        row["key"]: cell
        for row, cell in zip(default["rows"], _cells(default), strict=True)
    }
    linked = [page[tile["key"]] for tile in default["tiles"]]
    assert len({cell["Time start ns"] for cell in linked}) >= 3
    assert len({cell["Price low"] for cell in linked}) >= 8
    assert len({cell["Base size"] for cell in linked}) >= 4
    assert all(
        tile["value"] == page[tile["key"]]["Base size"] for tile in default["tiles"]
    )
    for minute in (11, 29):
        cut = pr8.START_NS + minute * pr8.MINUTE_NS
        lane = _lane(
            _view(root, start_ns=cut, valid_ns=cut + pr8.MINUTE_NS, limit=180), "zones"
        )
        assert lane["omitted"] == 0
        cells = _cells(lane)
        lookup = {r["key"]: c for r, c in zip(lane["rows"], cells, strict=True)}
        assert (
            len([c for c in cells if c["Series"] == "Alternative range (not additive)"])
            == 2
        )
        for p in (p for p in payloads if p["cutoff_ns"] == cut):
            for side in ("long", "short"):
                expected = defaultdict(Fraction)
                for lot in p["lots"]:
                    if (
                        lot["side"] != side
                        or lot["entry"] is None
                        or lot["margin_mode"] != "isolated"
                    ):
                        continue
                    size = Fraction(lot["size_base"])
                    entry = Fraction(lot["entry"])
                    reserve = Fraction(lot["collateral_quote"]) / size
                    rate = Fraction("0.005") + Fraction(lot["closing_reserve_rate"])
                    threshold = (
                        (entry - reserve) / (1 - rate)
                        if side == "long"
                        else (entry + reserve) / (1 + rate)
                    )
                    low = threshold // 2 * 2
                    expected[str(low), str(low + 2)] += size
                assert len(expected) >= 8
                selected = [
                    c
                    for c in cells
                    if c["Series"].startswith(f"controlled:{p['scenario_id']}:")
                    and c["Side"] == side
                ]
                actual = {
                    (c["Price low"], c["Price high"]): Fraction(c["Base size"])
                    for c in selected
                    if c["Price low"] is not None
                }
                assert actual == expected
                partition = {
                    c["State"]: Fraction(c["Base size"])
                    for c in selected
                    if c["Price low"] is None and c["Base size"] is not None
                }
                assert partition["located"] == sum(expected.values())
                assert partition["unsupported_margin"] == 3
                assert sum(partition.values()) == 40
                tiles = [
                    tile
                    for tile in lane["tiles"]
                    if lookup[tile["key"]]["Series"].startswith(
                        f"controlled:{p['scenario_id']}:"
                    )
                    and lookup[tile["key"]]["Side"] == side
                ]
                assert {
                    (
                        lookup[t["key"]]["Price low"],
                        lookup[t["key"]]["Price high"],
                    ): Fraction(t["value"])
                    for t in tiles
                } == expected
        assert all(
            lot["lot_id"] not in json.dumps(lane) for p in payloads for lot in p["lots"]
        )


def test_authored_public_prints_conserve_venue_totals_and_do_not_fill_gaps(corpus):
    root, receipt = corpus
    records = _packet(root, "sensors")
    assert len(records) == 120 + 2 * 118
    start = pr8.START_NS + 10 * pr8.MINUTE_NS
    end = pr8.START_NS + 20 * pr8.MINUTE_NS
    view = _view(root, basis="observed", start_ns=start, valid_ns=end, limit=120)
    lane = _lane(view, "flow")
    cells = {(c["scope"], int(c["start_ns"])): c for c in _cells(lane)}
    assert lane["omitted"] == 0 and len(cells) == 90
    source = defaultdict(Fraction)
    for record in records:
        p = record["payload"]
        if record["kind"] != "print" or not start <= record["valid_ns"] < end:
            continue
        assert p["received_ns"] == record["valid_ns"] + 1_000_000
        assert int(record["known_ns"]) <= int(receipt["first_known_ns"])
        message = p["message"]
        if p["venue"] == "binance":
            direction = -1 if message["m"] else 1
            size = Fraction(message["q"])
            event = message["T"] * 1_000_000
        else:
            trade = message["data"][0]
            direction = -1 if trade["S"] == "Sell" else 1
            size = Fraction(trade["v"])
            event = trade["T"] * 1_000_000
        assert event == record["valid_ns"]
        bucket = event // pr8.MINUTE_NS * pr8.MINUTE_NS
        source[f"{p['venue']}-{p['leg']}", bucket] += direction * size
    assert source["binance-spot", start] == -9
    assert source["binance-perp", start] == 3
    assert source["bybit-spot", start] == 3
    assert source["bybit-perp", start] == 21
    for minute in range(10, 20):
        bucket = pr8.START_NS + minute * pr8.MINUTE_NS
        for venue in ("binance", "bybit"):
            for leg in ("spot", "perp"):
                member = f"{venue}-{leg}"
                cell = cells[member, bucket]
                if (venue, leg, minute) in {
                    ("bybit", "perp", 12),
                    ("binance", "spot", 19),
                }:
                    assert cell["observed_net_BTC"] is None
                    assert cell["full_net_BTC"] is None
                else:
                    assert _fraction(cell["observed_net_BTC"]) == source[member, bucket]
                    assert _fraction(cell["full_net_BTC"]) == source[member, bucket]
        for scope, members in (
            ("binance", ("binance-spot", "binance-perp")),
            ("bybit", ("bybit-spot", "bybit-perp")),
            ("consolidated-spot", ("binance-spot", "bybit-spot")),
            ("consolidated-perp", ("binance-perp", "bybit-perp")),
            (
                "consolidated",
                ("binance-spot", "binance-perp", "bybit-spot", "bybit-perp"),
            ),
        ):
            cell = cells[scope, bucket]
            assert _fraction(cell["observed_net_BTC"]) == sum(
                (source[m, bucket] for m in members), Fraction()
            )
            if minute in (12, 19) and (
                scope == "consolidated"
                or (scope == "consolidated-perp" and minute == 12)
                or (scope == "consolidated-spot" and minute == 19)
                or (scope == "bybit" and minute == 12)
                or (scope == "binance" and minute == 19)
            ):
                assert cell["full_net_BTC"] is None
            else:
                assert _fraction(cell["full_net_BTC"]) == sum(
                    (source[m, bucket] for m in members), Fraction()
                )
    assert _cells(
        _lane(
            _view(
                root,
                basis="observed",
                start_ns=start,
                valid_ns=end,
                limit=120,
                known_ns=int(receipt["first_known_ns"]),
            ),
            "flow",
        )
    ) == _cells(lane)
