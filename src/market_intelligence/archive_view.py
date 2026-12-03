"""Read-only, bounded projections of the pinned archive-file population.

Archive-row completeness is not exchange completeness. Observed CVD describes
only the selected, validated rows; qualified totals additionally require complete
native buckets. Missing bins break both curves, rather than fabricating prints.
"""

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from fractions import Fraction
from threading import Event, Thread
from time import monotonic, time_ns

import duckdb
import pyarrow.parquet as pq

from .archive import ArchiveSpec
from .catalog import Fact, IntegrityError
from .flow import (
    Coverage,
    Member,
    Membership,
    compute_native_rows,
    project_rows,
    public_value,
)
from .flow_adapters import archive_sql_bin
from .policy import ResourceLimit
from .view_model import lane, row

_MINUTE = 60_000_000_000
_DAY = 1440 * _MINUTE
_MAX_BINS = 2880  # Physical bins; exact rows and tiles are paginated for delivery.
_MAX_FILES = 800
_MAX_BYTES = 256 * 1024**2
_MAX_DECODED = 512 * 1024**2
_MAX_ROWS = 2_000_000
_SOURCE_LABELS = {
    "controlled": "Controlled · Binance-shaped BTCUSDT fixture (not a publisher observation)",
    "historical_archive": "Authorized historical · Binance Vision / BTCUSDT / validated archive rows",
}
_PRODUCTS = {"aggregate": "aggTrades", "execution": "trades", "kline": "1m"}
_COLUMNS = (
    "start_ns",
    "end_ns",
    "scope",
    "buy_BTC",
    "sell_BTC",
    "unknown_BTC",
    "signed_BTC",
    "signed_USDT",
    "observed_CVD_BTC",
    "eligible_signed_BTC",
    "eligible_CVD_BTC",
    "divergence",
    "coverage",
    "segment",
    "clock",
    "native_rows",
    "start_utc",
    "end_utc",
)
_DATA_COLUMNS = (
    "leg",
    "product",
    "period",
    "source",
    "source_sha256",
    "parquet_sha256",
    "source_time_unit",
    "time_basis",
    "archive_rows",
    "first_event_ns",
    "last_event_ns",
    "active_start_ns",
    "active_end_ns",
    "known_ns",
    "coverage",
)


def _epoch(value):
    delta = value - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1_000_000_000


def _utc(value):
    seconds, nanos = divmod(value, 1_000_000_000)
    return (
        datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
        + f".{nanos:09d}Z"
    )


def _calendar(start, end, resolution):
    """UTC calendar bins, including clipped edge bins, without float epochs."""
    widths = {"minute": _MINUTE, "hour": 60 * _MINUTE, "day": _DAY, "week": 7 * _DAY}
    if resolution == "year":
        year = datetime.fromtimestamp(start // 1_000_000_000, timezone.utc).year
        at = _epoch(datetime(year, 1, 1, tzinfo=timezone.utc))
    else:
        width = widths[resolution]
        origin = 4 * _DAY if resolution == "week" else 0  # Monday 1970-01-05
        at = (start - origin) // width * width + origin
    result: list[tuple[int, int]] = []
    while at < end:
        if len(result) == _MAX_BINS:
            raise ResourceLimit("calendar bin limit; choose a coarser resolution")
        stop = (
            _epoch(datetime(year + 1, 1, 1, tzinfo=timezone.utc))
            if resolution == "year"
            else at + width
        )
        result.append((at, stop))
        at = stop
        if resolution == "year":
            year += 1
    return result


def _declared_known(fact):
    return max(
        int(fact.meta.get("known_ns", 0)),
        int(fact.meta.get("metadata_known_ns", 0)),
    )


def _known(fact, first_published):
    # Bytes cannot predate their first local publication. Later source/metadata
    # knowledge still gates their use, but an unrelated selection commit does not.
    return max(first_published[fact.sha256], _declared_known(fact))


def _source_label(facts):
    # Classification belongs to pinned facts, never the last operation's context.
    classes = {fact.meta["evidence_class"] for fact in facts}
    if not classes:
        return "No selected BTCUSDT archive evidence"
    labels = [_SOURCE_LABELS[evidence] for evidence in sorted(classes)]
    return labels[0] if len(labels) == 1 else "Mixed · " + " + ".join(labels)


def _select(catalog, bundle, request, product, check):
    candidates: dict[str, list[tuple[str, Fact, int, int]]] = {"spot": [], "um": []}
    archive_context = bundle.context.get("archive", {})
    for key, fact in bundle.facts.items():
        check()
        if not key.startswith("archive:"):
            continue
        meta = fact.meta
        leg = meta.get("leg")
        if leg not in candidates or meta.get("product") != product:
            continue
        spec = ArchiveSpec(leg, product, meta["period"])
        if key != f"archive:{leg}:{product}:{spec.period}":
            raise IntegrityError("archive manifest key differs from metadata")
        # Every byte in this pin was published by bundle.known_ns <= the cut.
        # Only a later declared source/metadata frontier can exclude it here.
        if _declared_known(fact) > request.known_ns:
            continue
        stream = archive_context.get("coverage", {}).get(f"{leg}:{product}", {})
        explicit_selection = "selection_start_ns" in meta or "selection_end_ns" in meta
        if explicit_selection and not all(
            type(meta.get(name)) is int
            for name in ("selection_start_ns", "selection_end_ns")
        ):
            raise IntegrityError("archive selection requires exact paired bounds")
        selection_start = meta.get("selection_start_ns", spec.start_ns)
        selection_end = meta.get("selection_end_ns", spec.end_ns)
        if not spec.start_ns <= selection_start < selection_end <= spec.end_ns:
            raise IntegrityError("archive selection lies outside its source period")
        # Top-level context is the last operation's intent, not every retained
        # stream's scope. Only legacy facts lacking explicit scope use it.
        window = stream if stream else ({} if explicit_selection else archive_context)
        start = max(
            request.start_ns,
            spec.start_ns,
            int(meta["start_ns"]),
            selection_start,
            int(window.get("start_ns", spec.start_ns)),
        )
        end = min(
            request.valid_ns,
            spec.end_ns,
            int(meta["end_ns"]),
            selection_end,
            int(window.get("end_ns", spec.end_ns)),
        )
        if start >= end:
            continue
        evidence = meta.get("evidence_class")
        if evidence != "controlled":
            if (
                evidence != "historical_archive"
                or not meta.get("rights_reference")
                or type(meta.get("rights_expires_ns")) is not int
                or meta["rights_expires_ns"] <= time_ns()
            ):
                raise IntegrityError("archive rights missing or expired")
        candidates[leg].append((key, fact, start, end))
        if sum(map(len, candidates.values())) > _MAX_FILES:
            raise ResourceLimit("archive candidate file limit")
    selected = []
    for leg, entries in candidates.items():
        # Canonical daily overrides monthly only on the intersecting days. A
        # file may have several disjoint selected slices, never overlapping scans.
        boundaries = sorted({point for item in entries for point in item[2:]})
        slices: list[tuple[str, Fact, int, int]] = []
        for start, end in zip(boundaries, boundaries[1:]):
            check()
            covering = [
                entry for entry in entries if entry[2] <= start and entry[3] >= end
            ]
            if not covering:
                continue
            chosen = min(
                covering, key=lambda item: (-len(item[1].meta["period"]), item[0])
            )
            if slices and slices[-1][0] == chosen[0] and slices[-1][3] == start:
                old = slices.pop()
                slices.append((chosen[0], chosen[1], old[2], end))
            else:
                slices.append((chosen[0], chosen[1], start, end))
        selected.extend(slices)
    if len({key for key, *_ in selected}) > _MAX_FILES:
        raise ResourceLimit("archive file limit")
    first_published = catalog._first_published_ns(
        bundle, (fact for _, fact, _, _ in selected), check
    )
    return selected, first_published


def _datasets(selected, first_published, request, check):
    records = []
    for index, (key, fact, start, end) in enumerate(selected):
        check()
        m = fact.meta
        known = _known(fact, first_published)
        records.append(
            row(
                f"{key}:{index}",
                [
                    m["leg"],
                    m["product"],
                    m["period"],
                    m["source"],
                    m["source_sha256"],
                    fact.sha256,
                    m["source_time_unit"],
                    m["time_basis"],
                    str(m["rows"]),
                    str(m["first_event_ns"]),
                    str(m["last_event_ns"]),
                    str(start),
                    str(end),
                    str(known),
                    m["coverage_claim"],
                ],
                status="partial",
                source=_source_label((fact,)),
                reason="Validated file rows, not certified venue completeness; daily partitions take precedence",
                valid_ns=end,
                known_ns=known,
            )
        )
    # Missing calendar intervals are first-class records, not hidden in totals.
    for leg in ("spot", "um"):
        leg_source = _source_label(
            fact for _, fact, _, _ in selected if fact.meta["leg"] == leg
        )
        cursor = request.start_ns
        intervals = []
        for _, fact, start, end in selected:
            if fact.meta["leg"] != leg:
                continue
            for day, summary in fact.meta["days"].items():
                check()
                if not summary["rows"]:
                    continue
                day_start = _epoch(
                    datetime.fromisoformat(day).replace(tzinfo=timezone.utc)
                )
                lo, hi = max(start, day_start), min(end, day_start + _DAY)
                if lo < hi:
                    intervals.append((lo, hi))
        intervals.sort()
        for start, end in [*intervals, (request.valid_ns, request.valid_ns)]:
            if start > cursor:
                records.append(
                    row(
                        f"missing:{leg}:{cursor}",
                        [
                            leg,
                            _PRODUCTS.get(request.basis, "observed"),
                            None,
                            None,
                            None,
                            None,
                            None,
                            None,
                            None,
                            None,
                            None,
                            str(cursor),
                            str(start),
                            str(request.known_ns),
                            "missing selected archive interval",
                        ],
                        status="gap",
                        source=leg_source,
                        reason="No selected native rows on these calendar days or no selected archive",
                        valid_ns=start,
                        known_ns=request.known_ns,
                    )
                )
            cursor = max(cursor, end)
    return lane(
        "datasets",
        "Archive datasets",
        status="partial" if selected else "unavailable",
        source=_source_label(fact for _, fact, _, _ in selected),
        unit="BTC; USDT; UTC ns",
        formula="Manifest-selected, nonoverlapping archive slices",
        coverage="Validated rows only; missing intervals explicit; no implied exchange completeness",
        note=(
            "Source ms/us era retained; known frontier is first local byte publication "
            "or later source/metadata knowledge, not exchange receipt or bundle selection; "
            "gaps are assessed at the requested cut"
        ),
        columns=_DATA_COLUMNS,
        rows=records,
        offset=request.offset,
        limit=request.limit,
    )


@contextmanager
def _connection(check):
    connection = duckdb.connect(
        ":memory:",
        config={
            "threads": "1",
            "memory_limit": "256MB",
            "max_temp_directory_size": "0B",
            "enable_external_access": "true",
        },
    )
    stop = Event()
    failure = []

    def watch():
        while not stop.wait(0.025):
            try:
                check()
            except Exception as exc:
                failure.append(exc)
                connection.interrupt()
                return

    watcher = Thread(target=watch, daemon=True)
    watcher.start()
    try:
        yield connection
        check()
    except duckdb.Error:
        if failure:
            raise failure[0]
        raise
    finally:
        stop.set()
        watcher.join()
        connection.close()


# Only these server-owned SQL fragments vary. Paths, cuts and grid are bound.
_TRADE_SUMS = """
 SUM(CASE WHEN buyer_maker = false THEN quantity ELSE 0 END) AS native_buy,
 SUM(CASE WHEN buyer_maker = true THEN quantity ELSE 0 END) AS native_sell,
 SUM(CASE WHEN buyer_maker IS NULL THEN quantity ELSE 0 END) AS native_unknown,
 SUM(CASE WHEN buyer_maker = false THEN notional ELSE 0 END) AS quote_buy,
 SUM(CASE WHEN buyer_maker = true THEN notional ELSE 0 END) AS quote_sell,
 SUM(CASE WHEN buyer_maker IS NULL THEN notional ELSE 0 END) AS quote_unknown
"""
_KLINE_SUMS = """
 SUM(buy_volume) AS native_buy, SUM(volume-buy_volume) AS native_sell,
 CAST(0 AS DECIMAL(38,8)) AS native_unknown,
 SUM(buy_quote_volume) AS quote_buy,
 SUM(quote_volume-buy_quote_volume) AS quote_sell,
 CAST(0 AS DECIMAL(38,16)) AS quote_unknown
"""


def _merge_totals(totals, leg, values, provenance):
    identity = leg, values["start_ns"]
    names = (
        "native_buy",
        "native_sell",
        "native_unknown",
        "quote_buy",
        "quote_sell",
        "quote_unknown",
    )
    if identity not in totals:
        totals[identity] = (
            {
                "start_ns": values["start_ns"],
                "end_ns": values["end_ns"],
                "native_rows": values["native_rows"],
                **{name: Fraction(values[name]) for name in names},
            },
            set(provenance),
        )
        return
    target, refs = totals[identity]
    if target["end_ns"] != values["end_ns"]:
        raise IntegrityError("archive summaries use different bins")
    target["native_rows"] += values["native_rows"]
    for name in names:
        target[name] += Fraction(values[name])
    refs.update(provenance)


def _scan(
    catalog,
    bundle,
    request,
    selected,
    first_published,
    calendar,
    product,
    check,
    deadline,
):
    """Use only exact parent-bound companions; raw scans cover disjoint edges."""
    from bisect import bisect_right

    from .rollups import scan_rollup

    grain = "minute" if request.resolution in ("minute", "hour") else "day"
    step = _MINUTE if grain == "minute" else _DAY
    starts = [start for start, _ in calendar]
    totals: dict[tuple[str, int], tuple[dict, set[str]]] = {}
    raw, paths = [], {}
    verified_bytes = scanned_rows = 0
    frontiers: dict[str, int] = {}
    companions = {}
    for key, parent, _, _ in selected:
        check()
        companion = bundle.facts.get("rollup:" + key.removeprefix("archive:"))
        if (
            companion is None
            or companion.meta.get("parent_sha256") != parent.sha256
            or _declared_known(companion) > request.known_ns
        ):
            continue
        meta, original = companion.meta, parent.meta
        evidence = original.get("evidence_class")
        if meta.get("evidence_class") != evidence:
            raise IntegrityError("rollup evidence class differs from source")
        if evidence != "controlled" and any(
            meta.get(name) != original.get(name)
            for name in ("rights_reference", "rights_expires_ns")
        ):
            raise IntegrityError("rollup rights differ from selected source")
        if evidence != "controlled" and meta["rights_expires_ns"] <= time_ns():
            raise IntegrityError("rollup rights expired")
        companions[key] = companion
    first_published.update(
        catalog._first_published_ns(bundle, companions.values(), check)
    )
    for key, parent, start, end in selected:
        check()
        leg = parent.meta["leg"]
        frontiers[leg] = max(frontiers.get(leg, 0), _known(parent, first_published))
        rollup = companions.get(key)
        if rollup is None:
            # An obsolete companion is not a substitute for the selected source.
            raw.append((key, parent, start, end))
            continue
        meta, original = rollup.meta, parent.meta
        identities = {
            "schema_version": "archive-rollup-v1",
            "key": "rollup:" + key.removeprefix("archive:"),
            "source": "binance-vision",
            "symbol": "BTCUSDT",
            "file_complete": True,
            "full_market_coverage": False,
            "leg": original["leg"],
            "product": original["product"],
            "period": original["period"],
            "source_sha256": original["source_sha256"],
            "checksum_sha256": original["checksum_sha256"],
            "parent_logical_sha256": original["logical_sha256"],
            "parent_rows": original["rows"],
            "start_ns": original["start_ns"],
            "end_ns": original["end_ns"],
            "parquet_sha256": rollup.sha256,
        }
        if original.get("parquet_sha256") != parent.sha256 or any(
            meta.get(name) != value for name, value in identities.items()
        ):
            raise IntegrityError("rollup differs from selected archive identity")
        lower = meta.get("selection_start_ns", original["start_ns"])
        upper = meta.get("selection_end_ns", original["end_ns"])
        if (
            type(lower) is not int
            or type(upper) is not int
            or not original["start_ns"] <= lower < upper <= original["end_ns"]
        ):
            raise IntegrityError("invalid rollup selection interval")
        lo = ((max(start, lower) + step - 1) // step) * step
        hi = (min(end, upper) // step) * step
        if lo >= hi:
            raw.append((key, parent, start, end))
            continue
        if rollup.sha256 not in paths:
            verified_bytes += rollup.size
            if verified_bytes > _MAX_BYTES:
                raise ResourceLimit("selected archive verification byte limit")

            def cancel():
                check()
                return False

            paths[rollup.sha256] = catalog.path(
                rollup, timeout=max(0.001, deadline - monotonic()), cancel=cancel
            )
        daily = scan_rollup(
            paths[rollup.sha256], start_ns=lo, end_ns=hi, grain=grain, check=check
        )
        scanned_rows += len(daily)
        if scanned_rows > 100_000:
            raise ResourceLimit("selected rollup row limit")
        if len(daily) != (hi - lo) // step:
            raise IntegrityError("rollup omits selected native intervals")
        for index, value in enumerate(daily):
            check()
            at = lo + index * step
            if value["start_ns"] != at or value["end_ns"] != at + step:
                raise IntegrityError("rollup selected intervals are not canonical")
            if (
                any(
                    value.get(name) != identities[name]
                    for name in (
                        "leg",
                        "product",
                        "source_sha256",
                        "checksum_sha256",
                        "parent_logical_sha256",
                    )
                )
                or value.get("parent_sha256") != parent.sha256
            ):
                raise IntegrityError("rollup payload source differs from manifest")
            day = (
                datetime.fromtimestamp(at // 1_000_000_000, timezone.utc)
                .date()
                .isoformat()
            )
            proof = original["days"].get(day, {})
            if value["day_logical_sha256"] != proof.get("logical_sha256") or (
                grain == "day" and value["native_rows"] != proof.get("rows")
            ):
                raise IntegrityError("rollup day differs from selected source proof")
            if not value["native_rows"]:
                continue  # Missing observations never become a physical zero bin.
            bin_start, bin_end = calendar[bisect_right(starts, at) - 1]
            if value["end_ns"] > bin_end:
                raise IntegrityError("rollup splits a calendar bin")
            _merge_totals(
                totals,
                original["leg"],
                {**value, "start_ns": bin_start, "end_ns": bin_end},
                (parent.sha256, rollup.sha256),
            )
        frontiers[leg] = max(frontiers[leg], _known(rollup, first_published))
        if start < lo:
            raw.append((key, parent, start, lo))
        if hi < end:
            raw.append((key, parent, hi, end))
    if raw:
        raw_totals = _scan_raw(
            catalog,
            raw,
            calendar,
            product,
            check,
            deadline,
            verified_bytes=verified_bytes,
        )
        for (leg, _), (values, provenance) in raw_totals.items():
            _merge_totals(totals, leg, values, provenance)
    return totals, frontiers


def _scan_raw(
    catalog, selected, calendar, product, check, deadline, *, verified_bytes=0
):
    paths = {}
    compressed, decoded, scanned_rows = verified_bytes, 0, 0
    # Footers estimate only row groups intersecting selected slices. The direct
    # event_ns predicate below enables DuckDB's physical row-group pruning.
    for key, fact, start, end in selected:
        check()
        if key not in paths:
            compressed += fact.size
            if compressed > _MAX_BYTES:
                raise ResourceLimit("selected archive verification byte limit")

            def cancel():
                check()
                return False

            paths[key] = catalog.path(
                fact, timeout=max(0.001, deadline - monotonic()), cancel=cancel
            )
        with pq.ParquetFile(paths[key]) as parquet:
            metadata = parquet.metadata
            if metadata.num_rows != fact.meta["rows"]:
                raise IntegrityError("archive row metadata mismatch")
            event_index = parquet.schema_arrow.get_field_index("event_ns")
            for index in range(metadata.num_row_groups):
                check()
                group = metadata.row_group(index)
                stats = group.column(event_index).statistics
                if (
                    stats is not None
                    and stats.has_min_max
                    and (stats.max < start or stats.min >= end)
                ):
                    continue
                decoded += group.total_byte_size
                scanned_rows += group.num_rows
                if decoded > _MAX_DECODED or scanned_rows > _MAX_ROWS:
                    raise ResourceLimit("selected archive row-group scan limit")
    totals: dict[tuple[str, int], tuple[dict, set[str]]] = {}
    with _connection(check) as connection:
        for key, fact, start, end in selected:
            check()
            # Calendar-year widths vary, so each (bounded) year is an exact grid.
            groups = (
                [(a, b, b - a) for a, b in calendar]
                if len({b - a for a, b in calendar}) > 1
                else [
                    (calendar[0][0], calendar[-1][1], calendar[0][1] - calendar[0][0])
                ]
            )
            for grid_start, grid_end, width in groups:
                lo, hi = max(start, grid_start), min(end, grid_end)
                if lo >= hi:
                    continue
                sums = _KLINE_SUMS if product == "1m" else _TRADE_SUMS
                # Partial native klines are indivisible: omit rather than consume
                # future volume at a valid cut inside the native minute.
                extra = " AND event_ns + 60000000000 <= ?" if product == "1m" else ""
                sql = f"""SELECT ? + ((event_ns - ?) // ?) * ? AS start_ns,
                    COUNT(*) AS native_rows, {sums}
                    FROM read_parquet(?, hive_partitioning=false)
                    WHERE event_ns >= ? AND event_ns < ? {extra}
                    GROUP BY 1 ORDER BY 1"""
                parameters = [
                    grid_start,
                    grid_start,
                    width,
                    width,
                    str(paths[key]),
                    lo,
                    hi,
                ]
                if product == "1m":
                    parameters.append(hi)
                cursor = connection.execute(sql, parameters)
                names = [column[0] for column in cursor.description]
                for values in cursor.fetchall():
                    check()
                    result = dict(zip(names, values))
                    result["end_ns"] = result["start_ns"] + width
                    identity = fact.meta["leg"], result["start_ns"]
                    if identity not in totals:
                        totals[identity] = (result, set())
                    else:
                        target = totals[identity][0]
                        # Fraction avoids ambient Decimal precision when merging
                        # exact SQL aggregates across canonical file slices.
                        for name in names[1:]:
                            target[name] += (
                                result[name]
                                if name == "native_rows"
                                else Fraction(result[name])
                            )
                    # Normalize before another partition adds to these values.
                    target = totals[identity][0]
                    for name in names[2:]:
                        target[name] = Fraction(target[name])
                    totals[identity][1].add(fact.sha256)
    return totals


def _members(frontiers, product, calendar, frontier):
    return tuple(
        Member(
            leg,
            "binance-vision",
            "binance",
            "spot" if leg == "spot" else "um",
            "BTCUSDT",
            "spot" if leg == "spot" else "perp",
            product,
            "BTC",
            "USDT",
            "BTC",
            "base" if leg == "spot" else "linear",
            Fraction(1),
            calendar[0][0],
            calendar[-1][1],
            frontiers.get(leg, frontier),
            "validated-archive-schema:" + product,
        )
        for leg in ("spot", "um")
    )


def _project(bundle, request, selected, calendar, totals, frontiers, product, check):
    frontier = max(frontiers.values(), default=request.known_ns)
    members = _members(frontiers, product, calendar, frontier)
    records, tile_values = [], []
    # Each row includes cumulative values: label the whole selected scope rather
    # than only its current bin, so mixed CVD never looks publisher-only.
    sources = {
        "combined": _source_label(fact for _, fact, _, _ in selected),
        **{
            scope: _source_label(
                fact for _, fact, _, _ in selected if fact.meta["leg"] == leg
            )
            for scope, leg in (("spot", "spot"), ("perp", "um"))
        },
    }
    # The engine accepts fixed grids. Split only where calendar-year duration
    # changes; all such starts are explicitly new CVD anchors.
    runs: list[list[tuple[int, int]]] = []
    for start, end in calendar:
        if (
            runs
            and runs[-1][-1][1] == start
            and runs[-1][-1][1] - runs[-1][-1][0] == end - start
        ):
            runs[-1].append((start, end))
        else:
            runs.append([(start, end)])
    for run_index, intervals in enumerate(runs):
        check()
        membership = Membership(
            "archive:" + bundle.id, members, intervals[0][0], frontier, "BTC"
        )
        bins, coverage, observed_coverage = [], [], []
        for start, end in intervals:
            for member in members:
                item = totals.get((member.id, start))
                if item is None:
                    continue
                values, provenance = item
                bins.append(
                    archive_sql_bin(
                        member,
                        values,
                        known_ns=member.known_ns,
                        provenance=tuple(sorted(provenance)),
                    )
                )
                complete = (
                    product == "1m"
                    and values["native_rows"] * _MINUTE == end - start
                    and request.start_ns <= start
                    and end <= request.valid_ns
                )
                coverage.append(
                    Coverage(
                        member.id,
                        start,
                        end,
                        member.known_ns,
                        "full" if complete else "partial",
                        "native complete minute buckets"
                        if complete
                        else "validated selected rows; not certified exchange coverage",
                        bundle.id,
                    )
                )
                observed_coverage.append(
                    Coverage(
                        member.id,
                        start,
                        end,
                        member.known_ns,
                        "full",
                        "all scanned rows in the explicitly selected archive-file population only",
                        bundle.id,
                    )
                )
        options = dict(
            start_ns=intervals[0][0],
            end_ns=intervals[-1][1],
            step_ns=intervals[0][1] - intervals[0][0],
            cutoff_ns=request.known_ns,
            bins=bins,
        )
        native = compute_native_rows(membership, coverage=coverage, **options)
        observed_native = compute_native_rows(
            membership, coverage=observed_coverage, **options
        )
        qualified = project_rows(membership, native, quote_unit="USDT")
        observed = project_rows(membership, observed_native, quote_unit="USDT")
        views = [("combined", qualified, observed)]
        for member in members:
            single = replace(membership, members=(member,))
            views.append(
                (
                    member.leg,
                    project_rows(
                        single,
                        (r for r in native if r.member_id == member.id),
                        quote_unit="USDT",
                    ),
                    project_rows(
                        single,
                        (r for r in observed_native if r.member_id == member.id),
                        quote_unit="USDT",
                    ),
                )
            )
        for scope, qualified_rows, observed_rows in views:
            scope_known = (
                frontier
                if scope == "combined"
                else frontiers.get("um" if scope == "perp" else scope, request.known_ns)
            )
            for actual, measured in zip(qualified_rows, observed_rows):
                check()
                amount = actual.observed_base
                quote = actual.observed_quote
                key = f"archive-flow:{scope}:{actual.start_ns}"
                segment = f"{run_index}:{measured.segment}"
                count = sum(
                    totals[(r.member_id, r.start_ns)][0]["native_rows"]
                    for r in actual.native_rows
                    if (r.member_id, r.start_ns) in totals
                )
                reason = (
                    "; ".join(actual.reasons)
                    or "No synchronized eligible pair for divergence"
                )
                if amount is None:
                    reason = "No native archive rows; missing bins are not zero-filled"
                records.append(
                    row(
                        key,
                        [
                            str(actual.start_ns),
                            str(actual.end_ns),
                            scope,
                            *[
                                public_value(getattr(amount, name))
                                if amount is not None
                                else None
                                for name in ("buy", "sell", "unknown", "known_net")
                            ],
                            public_value(quote.known_net)
                            if quote is not None
                            else None,
                            public_value(measured.cvd_known),
                            public_value(actual.full_base.known_net)
                            if actual.full_base is not None
                            else None,
                            public_value(actual.cvd_known),
                            public_value(measured.divergence),
                            actual.status,
                            segment,
                            "bucket-open" if product == "1m" else "exchange-event",
                            str(count),
                            _utc(actual.start_ns),
                            _utc(actual.end_ns),
                        ],
                        status=actual.status if amount is not None else "gap",
                        source=sources[scope],
                        reason=reason,
                        valid_ns=min(actual.end_ns, request.valid_ns),
                        known_ns=scope_known,
                    )
                )
                if scope != "combined" and measured.cvd_known is not None:
                    tile_values.append(
                        (
                            key,
                            f"{scope}:observed_CVD_BTC:segment:{segment}",
                            actual.start_ns,
                            measured.cvd_known,
                            actual.status,
                            "cvd",
                        )
                    )
                if scope == "combined" and measured.divergence is not None:
                    tile_values.append(
                        (
                            key,
                            f"combined:divergence:segment:{segment}",
                            actual.start_ns,
                            measured.divergence,
                            actual.status,
                            "divergence",
                        )
                    )
    records.sort(key=lambda record: (int(record["values"][0]), record["values"][2]))
    maximum = max(
        (abs(value) for _, _, _, value, _, kind in tile_values if kind == "cvd"),
        default=Fraction(0),
    )
    tiles = []
    span = max(1, calendar[-1][0] - calendar[0][0])
    for key, series, at, value, status, kind in sorted(
        tile_values, key=lambda item: (item[2], item[1])
    ):
        scale = maximum if kind == "cvd" else Fraction(2)
        tiles.append(
            dict(
                key=key,
                series=series,
                x=(at - calendar[0][0]) * 1000 // span,
                y=500 + int(500 * value / scale) if scale else 500,
                magnitude=int(1000 * abs(value) / scale) if scale else 0,
                value=public_value(value),
                state=status,
            )
        )
    return records, tiles


def archive_lanes(catalog, bundle, request, check):
    """Project one already pinned bundle; no globbing, writes or acquisitions."""
    remaining = check.remaining() if hasattr(check, "remaining") else 10
    deadline = monotonic() + min(10, remaining)

    def bounded_check():
        check()
        if monotonic() >= deadline:
            raise TimeoutError("archive projection deadline")

    product = _PRODUCTS.get(request.basis, "aggTrades")
    selected, first_published = _select(
        catalog, bundle, request, product, bounded_check
    )
    datasets = _datasets(selected, first_published, request, bounded_check)
    if request.basis == "observed":
        from .observation_view import observed_flow_lane

        return [datasets, observed_flow_lane(catalog, bundle, request, check)]
    try:
        calendar = _calendar(request.start_ns, request.valid_ns, request.resolution)
        totals, frontiers = _scan(
            catalog,
            bundle,
            request,
            selected,
            first_published,
            calendar,
            product,
            bounded_check,
            deadline,
        )
        records, tiles = _project(
            bundle,
            request,
            selected,
            calendar,
            totals,
            frontiers,
            product,
            bounded_check,
        )
        status = "partial" if totals else "unavailable"
        note = (
            "Observed CVD is only the validated archive-file population, not all exchange trades. "
            "Both leg CVD curves share one symmetric BTC scale; divergence has a separate [-2,2] scale. "
            "Gaps and changed calendar-year widths reset segments; clipped bins are partial. "
            "No USD conversion. Missing days withhold full requested-calendar totals."
            " Row knowledge is the maximum first local byte publication or later source/metadata "
            "frontier of selected inputs per leg; combined rows use both legs, not the bundle selection commit."
        )
    except ResourceLimit as exc:
        records, tiles, status = [], [], "resource_limit"
        note = (
            str(exc)
            + "; exact annual totals withheld; narrow the span or use registered bounded partitions"
        )
    flow = lane(
        "flow",
        "Archive signed flow and CVD",
        status=status,
        source=_source_label(fact for _, fact, _, _ in selected),
        unit="BTC; USDT; divergence dimensionless",
        formula="B-S; observed CVD=sum(B-S) per contiguous segment; divergence=spot imbalance-perp imbalance",
        coverage="Observed rows only; eligible totals require complete native buckets; absent intervals are gaps",
        note=note,
        columns=_COLUMNS,
        rows=records,
        tiles=tiles,
        offset=request.offset,
        limit=request.limit,
    )
    return [datasets, flow]
