#!/usr/bin/env python3
"""Independent, offline PR5 financial and two-process durability qualification.

Run prepare, stop the server, restart it with the SAME evidence-dir/state, then
run restart. Both phases require an explicitly owned dedicated loopback server:

  python tools/pr5_reconcile.py prepare --base-url http://127.0.0.1:8015 \
    --evidence-dir "$EVIDENCE" --server-pid "$PID" \
    --capture "$CAPTURE" --offline-server

Use the same flags with restart and the new PID. Start the server explicitly with
--state-dir "$EVIDENCE/state" --capture "$CAPTURE", WITHOUT --network.
The external evidence directory must already exist, be owned by this user and
have mode 0700. Prepare requires empty native paper/journal stores and no sessions.
The capture must be the existing complete TEST ONLY PR3 population; it is read
and verified, never generated, copied or modified here. This tool never starts,
stops or signals a server, deletes state, accesses providers, or retries mutations.
Private before evidence contains exact identities. Only the public-*.json files
and stdout are public-safe. A failure exits nonzero; no unexecuted case is a pass.
"""

from __future__ import annotations

import argparse
from decimal import Decimal, localcontext
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

SPOT = "coinbase:advanced-trade:spot:BTC-USD"
PERP = "hyperliquid:info:perpetual:BTC"
ZERO = Decimal(0)
LIMITS = dict(
    orders_limit=100,
    fills_limit=100,
    funding_payments_limit=100,
    liquidations_limit=100,
)
FAMILIES = (
    "spot_roundtrip",
    "unknown_fee",
    "zero_fee",
    "unknown_basis",
    "perpetual_long",
    "perpetual_short",
    "protective_residual",
    "protective_debt",
    "funding_overrun",
    "continuity_freeze",
)


def exact(value):
    if not isinstance(value, str):
        raise ValueError("economic value is not a native decimal string")
    result = Decimal(value)
    if not result.is_finite():
        raise ValueError("nonfinite economic value")
    return result


def text(value):
    return format(value, "f") if isinstance(value, Decimal) else value


def save_new(path, value):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as out:
        json.dump(value, out, indent=2, sort_keys=True, default=text)
        out.write("\n")


class Checks:
    def __init__(self):
        self.count = 0
        self.failures = []
        self.private_failures = []
        self.values = []
        self.clock_reconciliations = []

    def equal(self, label, actual, expected, *, public=False, unit=None):
        self.count += 1
        ok = type(actual) is type(expected) and actual == expected
        if not ok:
            self.failures.append(
                {"check": label, "discrepancy": "value_or_type_mismatch"}
            )
            self.private_failures.append(
                dict(check=label, actual=actual, expected=expected)
            )
        if public:
            self.values.append(
                dict(
                    check=label, actual=actual, expected=expected, unit=unit, passed=ok
                )
            )
        return ok

    def true(self, label, value):
        return self.equal(label, bool(value), True)

    def number(self, label, actual, expected, unit):
        if actual is None or expected is None:
            return self.equal(label, actual, expected, public=True, unit=unit)
        # Compare Decimal values, while separately requiring the native string type.
        self.true(label + " exact string", isinstance(actual, str))
        return self.equal(label, exact(actual), expected, public=True, unit=unit)

    def require(self, label, value):
        if not self.true(label, value):
            raise ValueError(label)


class RefuseRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("redirect refused")


class ApiError(Exception):
    def __init__(self, status, body):
        self.status, self.body = status, body
        super().__init__("native HTTP refusal")


class Client:
    def __init__(self, base):
        url = urlsplit(base)
        if (
            url.scheme != "http"
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path not in ("", "/")
            or not url.port
            or not ipaddress.ip_address(url.hostname or "").is_loopback
        ):
            raise ValueError("explicit numeric loopback HTTP origin required")
        self.base, self.port = base.rstrip("/"), url.port
        self.opener = build_opener(ProxyHandler({}), RefuseRedirect())
        self.frame = None
        self.session = None
        self.owned_ids = []
        self.requests = 0
        self.family = "initialization"
        self.operation = None

    def request(self, method, route, body=None):
        if not route.startswith("/api/v1/"):
            raise ValueError("unexpected route")
        req = Request(
            self.base + route,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.requests += 1
        self.operation = dict(method=method, route=route, body=body)
        try:
            with self.opener.open(req, timeout=60) as response:
                raw = response.read(16 * 1024 * 1024 + 1)
                if len(raw) > 16 * 1024 * 1024:
                    raise ValueError("response bound exceeded")
                return json.loads(raw)
        except HTTPError as error:
            raise ApiError(
                error.code, error.read(65536).decode(errors="replace")
            ) from error

    def owned(self, route, **body):
        return self.request(
            "POST",
            "/api/v1/" + route,
            dict(session_id=self.session, generation=self.frame["generation"], **body),
        )

    def settle(self, frame):
        deadline = time.monotonic() + 60
        while frame["status"] in ("loading", "seeking"):
            if time.monotonic() > deadline:
                raise TimeoutError("owned replay did not settle")
            time.sleep(0.02)
            frame = self.request("GET", "/api/v1/sessions/" + self.session)
        if frame["status"] in ("error", "unavailable"):
            raise ValueError("owned replay unavailable")
        self.frame = frame
        return frame

    def open(self, source, instrument):
        frame = self.request(
            "POST",
            "/api/v1/sessions",
            dict(mode=source["mode"], source_id=source["id"], instrument_id=instrument),
        )
        self.session = frame["session_id"]
        self.owned_ids.append(self.session)
        self.settle(frame)

    def seek(self, prefix):
        self.settle(self.owned("replay", action="seek", delivery_index=str(prefix)))

    def advance(self, count=1):
        while count:
            step = min(count, 1000)
            self.settle(self.owned("replay", action="step", count=step))
            count -= step

    def cursor(self):
        return int(self.frame["replay"]["cursor"]["delivery_index"])

    def query(self):
        return self.owned("paper/query", **LIMITS)["snapshot"]

    def book(self, instrument):
        page = self.owned("market-data", limit=1)
        books = [b for b in page["books"] if b["instrument_id"] == instrument]
        if len(books) != 1 or not books[0]["eligibility"]["eligible"]:
            raise ValueError("selected native executable book unavailable")
        now = dict(page["now"])
        if now["wall_ns"] is None:
            reference = books[0]["asof"]
            if reference["clock_id"] != now["clock_id"]:
                raise ValueError("cannot project a foreign source clock")
            now["wall_ns"] = str(
                int(reference["receive_wall_ns"])
                + int(now["mono_ns"])
                - int(reference["receive_mono_ns"])
            )
        return books[0], now

    def close(self):
        if self.session:
            identifier, self.session = self.session, None
            result = self.request("DELETE", "/api/v1/sessions/" + identifier)
            if result != {"closed": True}:
                raise ValueError("owned session cleanup failed")
            self.owned_ids.remove(identifier)


def fingerprint(pid):
    result = subprocess.run(
        ["ps", "-p", str(pid), "-o", "lstart=", "-o", "command="],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else ""


def safe_paths(args, client):
    root = args.evidence_dir.expanduser().absolute()
    if root.is_symlink() or root.resolve() != root or root.is_relative_to(ROOT):
        raise ValueError("evidence directory must be a real external absolute path")
    mode = root.stat()
    if (
        not stat.S_ISDIR(mode.st_mode)
        or mode.st_uid != os.getuid()
        or stat.S_IMODE(mode.st_mode) != 0o700
    ):
        raise ValueError("evidence directory requires current ownership and mode 0700")
    state = root / "state"
    if state.is_symlink() or not state.is_dir():
        raise ValueError("dedicated evidence-dir/state must already exist")
    capture = args.capture.expanduser().resolve(strict=True)
    if (
        capture.is_relative_to(ROOT)
        or capture.is_relative_to(state)
        or root.is_relative_to(capture)
    ):
        raise ValueError(
            "capture must be external and separate from state/evidence output"
        )
    process = fingerprint(args.server_pid)
    # ps does not preserve quoting on Darwin; compare the explicit option/path
    # rather than splitting its display string into fictitious argv tokens.
    path_option = (
        r"--state-dir(?:=|\s+)[\"']?" + re.escape(str(state)) + r"[\"']?(?:\s|$)"
    )
    if (
        "src.workstation.cli serve" not in process
        or "--network" in process
        or not re.search(path_option, process)
    ):
        raise ValueError("PID must be the explicit dedicated offline serve process")
    listeners = subprocess.run(
        [
            "lsof",
            "-nP",
            "-a",
            "-p",
            str(args.server_pid),
            "-iTCP:" + str(client.port),
            "-sTCP:LISTEN",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if listeners.returncode != 0 or "LISTEN" not in listeners.stdout:
        raise ValueError("PID does not own the requested listening port")
    return root, state, capture, process


def store_evidence(state):
    """Read-only exact row digests: no native financial decoder or write connection."""
    result = {}
    for database, tables in (
        ("paper", ("runs", "commands", "archives")),
        ("journal", ("entries",)),
    ):
        path = state / (database + ".sqlite3")
        if path.is_symlink() or not path.is_file():
            raise ValueError(
                "native durable store absent or symlinked: " + database + ".sqlite3"
            )
        with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
            db.execute("PRAGMA query_only=ON")
            for table in tables:
                rows = []
                for row in db.execute("SELECT * FROM " + table + " ORDER BY rowid"):
                    rows.append(
                        [
                            {"sha256": sha256(value).hexdigest(), "bytes": len(value)}
                            if isinstance(value, bytes)
                            else value
                            for value in row
                        ]
                    )
                result[database + "." + table] = rows
    return result


def population(capture):
    """Only source decoding is shared; all financial arithmetic below is independent."""
    from src.workstation.recording import RecordingReader

    found = {}
    with RecordingReader(capture, verify=True) as reader:
        manifest = reader.manifest
        if (
            not manifest.complete
            or "TEST ONLY" not in manifest.provenance
            or str(manifest.session_id) != "pr3-native-population-v1"
            or not 1 <= manifest.batch_count <= 10000
        ):
            raise ValueError("complete bounded PR3 TEST ONLY capture required")
        for batch in reader.iter_batches():
            for event in batch.events:
                if event.key.channel != "book":
                    continue
                iid = str(event.key.instrument_id)
                payload = event.payload
                if type(payload).__name__ == "Gap" and payload.continuity_lost:
                    if iid in (SPOT, PERP):
                        found[iid + ":gap"] = int(batch.delivery_index)
                if (
                    iid + ":gap" in found
                    and type(payload).__name__ == "BookUpdate"
                    and payload.kind == "snapshot"
                ):
                    found.setdefault(iid + ":recovered", int(batch.delivery_index))
        identity = (
            "recording:"
            + str(manifest.session_id)
            + ":"
            + sha256((capture / "manifest.json").read_bytes()).hexdigest()
        )
        count = manifest.batch_count
    if len(found) != 4:
        raise ValueError("both scoped PR3 gaps and recovered native snapshots required")
    return found, identity, count


def sources(client, capture):
    catalog = client.request("GET", "/api/v1/sources")["sources"]
    if any(row["mode"] == "live" for row in catalog):
        raise ValueError("live-enabled runtime refused")
    demo = [
        row for row in catalog if row["mode"] == "demo" and row["status"] == "ready"
    ]
    recorded = [
        row
        for row in catalog
        if row["mode"] == "replay"
        and row["label"] == capture.name
        and row["status"] == "ready"
        and row["synthetic"] is True
        and row["recording"] is True
    ]
    if len(demo) != 1 or len(recorded) != 1:
        raise ValueError(
            "unique ready demo and registered synthetic PR3 source required"
        )
    return demo[0], recorded[0]


def config(instrument, now, *, fee="10", funding=None, initial_base=None):
    iid, venue = instrument["instrument_id"], instrument["venue"]
    perpetual = instrument["market_type"] == "perpetual"
    asset = instrument["settlement"] if perpetual else instrument["quote"]
    balances = [dict(venue=venue, asset_id=asset["asset_id"], available="1000000")]
    if initial_base is not None:
        balances.append(
            dict(
                venue=venue,
                asset_id=instrument["base"]["asset_id"],
                available=initial_base,
            )
        )
    result = dict(
        balances=balances,
        fees=[]
        if fee is None
        else [
            dict(
                instrument_id=iid,
                fee_bps=fee,
                fee_provenance="PR5 explicit synthetic fee assumption",
                fee_date="2020-01-01",
                fee_asset_id=asset["asset_id"],
            )
        ],
    )
    if perpetual:
        result["risk_models"] = [
            dict(
                instrument_id=iid,
                leverage="2",
                maintenance_margin_rate="0.01",
                liquidation_fee_rate="0.005",
                provenance="PR5 synthetic isolated risk assumption",
                asof_wall_ns=now["wall_ns"],
            )
        ]
        result["funding_models"] = [
            dict(
                instrument_id=iid,
                mode="none",
                provenance="PR5 explicit funding assumption",
                asof_wall_ns=now["wall_ns"],
            )
        ]
        if funding:
            result["funding_models"][0].update(funding)
    return result


def configure(client, instrument, **options):
    book, now = client.book(instrument["instrument_id"])
    cfg = config(instrument, now, **options)
    client.owned("paper/configure", **cfg, **LIMITS)
    return cfg, book, now


def order(client, side, quantity, **kwargs):
    return client.owned(
        "paper/orders", side=side, quantity=text(quantity), **kwargs, **LIMITS
    )["snapshot"]


def free(snapshot, asset):
    return next(
        row["available"] for row in snapshot["balances"] if row["asset_id"] == asset
    )


def frozen_clock(checks, label, before, frozen, anchor, anchor_delivery):
    """Reconcile query-only missing wall time from previously admitted evidence.

    ReplayClock.reading omits wall time after an event; source_reading retains
    the received wall/mono pair. Paper on_batch uses that pair for accounting,
    whereas an unfrozen query can expose the wall-less replay frontier. Freezing
    selects the retained accounting clock, not a new market observation.
    """
    previous, retained = before["at"], frozen["at"]
    checks.require(
        label + " known clock boundaries", previous is not None and retained is not None
    )
    checks.equal(
        label + " retained clock identity", retained["clock_id"], previous["clock_id"]
    )
    checks.equal(
        label + " retained exact mono ns",
        retained["mono_ns"],
        previous["mono_ns"],
        public=True,
        unit="source monotonic ns",
    )
    checks.require(
        label + " anchor same source clock", anchor["clock_id"] == previous["clock_id"]
    )
    checks.require(
        label + " anchor delivery already admitted",
        int(anchor_delivery) <= int(before["delivery_index"]),
    )
    delta = int(previous["mono_ns"]) - int(anchor["receive_mono_ns"])
    checks.require(label + " anchor not from future", delta >= 0)
    checks.require(label + " anchor wall known", anchor["receive_wall_ns"] is not None)
    projected_wall = str(int(anchor["receive_wall_ns"]) + delta)
    if previous["wall_ns"] is None:
        checks.equal(
            label + " pre-freeze query wall explicitly absent",
            previous["wall_ns"],
            None,
            public=True,
            unit="UTC ns",
        )
    else:
        checks.equal(
            label + " existing query wall agrees with admitted anchor",
            previous["wall_ns"],
            projected_wall,
            public=True,
            unit="UTC ns",
        )
        checks.equal(
            label + " existing query wall retained",
            retained["wall_ns"],
            previous["wall_ns"],
            public=True,
            unit="UTC ns",
        )
    checks.equal(
        label + " frozen wall from admitted anchor",
        retained["wall_ns"],
        projected_wall,
        public=True,
        unit="UTC ns",
    )
    checks.clock_reconciliations.append(
        dict(
            family=label,
            basis="previously_admitted_native_book_receive_clock",
            anchor_delivery=anchor_delivery,
            anchor_ingest_ordinal=anchor["ingest_ordinal"],
            anchor_mono_ns=anchor["receive_mono_ns"],
            anchor_wall_ns=anchor["receive_wall_ns"],
            accounting_delivery=before["delivery_index"],
            query_mono_ns=previous["mono_ns"],
            query_wall_ns=previous["wall_ns"],
            monotonic_delta_ns=str(delta),
            expected_accounting_wall_ns=projected_wall,
            actual_accounting_wall_ns=retained["wall_ns"],
            clock_identity_unchanged=retained["clock_id"] == previous["clock_id"],
            source_clock_matches=anchor["clock_id"] == previous["clock_id"],
        )
    )
    return dict(previous, wall_ns=projected_wall)


def check_fills(checks, label, snapshot, instrument, books):
    unit = instrument["quote"]["ticker"]
    multiplier = exact(instrument["contract_multiplier"])
    checks.require(label + " linear fixture", instrument["inverse"] is False)
    for index, fill in enumerate(snapshot["fills"]):
        prefix = label + " fill " + str(index + 1)
        levels = fill["consumed_levels"]
        checks.require(
            prefix + " complete levels", fill["consumed_levels_omitted"] == 0
        )
        quantity = sum((exact(row["native_quantity"]) for row in levels), ZERO)
        notional = sum(
            (
                exact(row["price"]) * exact(row["native_quantity"]) * multiplier
                for row in levels
            ),
            ZERO,
        )
        checks.number(
            prefix + " quantity",
            fill["quantity"],
            quantity,
            instrument["quantity_unit"],
        )
        checks.number(prefix + " notional", fill["notional_quote"], notional, unit)
        checks.number(
            prefix + " trading fee",
            fill["fee_amount"],
            notional * exact(fill["fees"]["rate"]),
            instrument["settlement"]["ticker"] if instrument["settlement"] else unit,
        )
        checks.equal(
            prefix + " source clock", fill["at"]["clock_id"], snapshot["at"]["clock_id"]
        )
        checks.true(
            prefix + " causal accounting time",
            int(fill["at"]["mono_ns"]) <= int(snapshot["at"]["mono_ns"]),
        )
        checks.true(
            prefix + " causal delivery",
            int(fill["delivery_index"]) <= int(snapshot["delivery_index"]),
        )
        checks.equal(
            prefix + " book clock",
            fill["book_asof"]["clock_id"],
            fill["at"]["clock_id"],
        )
        checks.true(
            prefix + " received before execution",
            int(fill["book_asof"]["receive_mono_ns"]) <= int(fill["at"]["mono_ns"]),
        )
        matching = [
            b
            for b in books
            if b["asof"] == fill["book_asof"] and b["revision"] == fill["book_revision"]
        ]
        checks.require(prefix + " independently queried native book", len(matching) > 0)
        native = {
            row["price"]: exact(row["quantity"])
            for row in matching[0]["asks" if fill["side"] == "buy" else "bids"]
        }
        for row in levels:
            checks.true(
                prefix + " consumed native level",
                row["price"] in native
                and ZERO < exact(row["native_quantity"]) <= native[row["price"]],
            )


def check_open(
    checks, label, snapshot, instrument, cfg, book, quantity=Decimal("0.02")
):
    checks.require(label + " one position", len(snapshot["perpetual_positions"]) == 1)
    position = snapshot["perpetual_positions"][0]
    fills = snapshot["fills"]
    checks.require(label + " one opening fill", len(fills) == 1)
    fill = fills[0]
    checks.number(
        label + " requested native fill",
        fill["quantity"],
        quantity,
        instrument["base"]["ticker"],
    )
    q = exact(fill["quantity"]) * (1 if fill["side"] == "buy" else -1)
    n = exact(fill["notional_quote"])
    fee = n * exact(cfg["fees"][0]["fee_bps"]) / 10000
    margin = n / exact(cfg["risk_models"][0]["leverage"])
    mark = exact(book["bids" if q > 0 else "asks"][0]["price"])
    entry = n / abs(q) / exact(instrument["contract_multiplier"])
    pnl = q * exact(instrument["contract_multiplier"]) * (mark - entry)
    unit = instrument["settlement"]["ticker"]
    for field, expected in (
        ("quantity", q),
        ("entry_price", entry),
        ("initial_margin", margin),
        ("isolated_collateral", margin),
        ("fees_paid", fee),
        ("realized_pnl", ZERO),
        ("funding_paid", ZERO),
        ("liquidation_fees_paid", ZERO),
        ("debt", ZERO),
        ("mark_price", mark),
        ("unrealized_pnl", pnl),
        ("equity", margin + pnl),
        (
            "maintenance_margin",
            abs(q) * mark * exact(instrument["contract_multiplier"]) * Decimal("0.01"),
        ),
    ):
        checks.number(
            label + " " + field,
            position[field],
            expected,
            instrument["base"]["ticker"]
            if field == "quantity"
            else instrument["quote"]["ticker"] + "/" + instrument["base"]["ticker"]
            if field in ("entry_price", "mark_price")
            else unit,
        )
    checks.number(
        label + " free collateral",
        free(snapshot, instrument["settlement"]["asset_id"]),
        Decimal("1000000") - margin - fee,
        unit,
    )
    check_fills(checks, label, snapshot, instrument, [book])


def archive(client, run_id):
    response = client.owned("paper/archive", run_id=run_id, **LIMITS)
    if (
        response["archived"] is not True
        or response["archive_scope"] != "historical_accounting_not_current_replay_state"
    ):
        raise ValueError("historical archive scope missing")
    return response["snapshot"]


def preserve(client, cases, label, source, instrument, cfg, checks, *, frozen=False):
    snapshot = client.query()
    for collection in ("orders", "fills", "funding_payments", "liquidations"):
        checks.require(
            label + " complete " + collection,
            snapshot["presentation"][collection + "_omitted"] == 0
            and snapshot["presentation"][collection + "_total"]
            == len(snapshot[collection]),
        )
    run_id = snapshot["run"]["run_id"]
    note = client.owned(
        "journal/put",
        rationale="PR5 synthetic qualification: " + label,
        context="Manual rationale; not execution evidence",
        run_id=run_id,
        order_id=snapshot["orders"][0]["order_id"] if snapshot["orders"] else None,
    )["entry"]
    stored = archive(client, run_id)
    checks.equal(label + " archive run identity", stored["run"], snapshot["run"])
    cases.append(
        dict(
            family=label,
            source_mode=source["mode"],
            source_label=source["label"],
            source_identity=snapshot["run"]["source_id"],
            instrument=instrument,
            config=cfg,
            prefix=client.cursor(),
            snapshot=snapshot,
            archive=stored,
            note=note,
            frozen=frozen,
        )
    )
    client.close()


def public_outcomes(cases):
    """Only explicit numeric fields and fixed source labels can leave private evidence."""
    outcomes = []
    for case in cases:
        snapshot, instrument = case["snapshot"], case["instrument"]
        positions = snapshot["perpetual_positions"] or snapshot["positions"]
        fields = (
            "quantity",
            "entry_price",
            "initial_margin",
            "isolated_collateral",
            "realized_pnl",
            "fees_paid",
            "funding_paid",
            "liquidation_fees_paid",
            "debt",
            "mark_price",
            "unrealized_pnl",
            "maintenance_margin",
            "equity",
            "shortfall",
            "cost_basis_quote",
            "realized_pnl_quote",
            "unrealized_pnl_quote",
        )
        reasons = set(snapshot["reasons"])
        for row in (*snapshot["orders"], *positions, *snapshot["liquidations"]):
            reasons.update(row["reasons"])
        outcomes.append(
            dict(
                family=case["family"],
                source=case["source_mode"],
                base_unit=instrument["base"]["ticker"],
                quote_unit=instrument["quote"]["ticker"],
                price_unit=instrument["quote"]["ticker"]
                + "/"
                + instrument["base"]["ticker"],
                settlement_unit=instrument["settlement"]["ticker"]
                if instrument["settlement"]
                else None,
                native_quantity_unit=instrument["quantity_unit"],
                accounting_delivery=snapshot["delivery_index"],
                market_delivery=str(case["prefix"]),
                accounting_mono_ns=snapshot["at"]["mono_ns"],
                accounting_wall_ns=snapshot["at"]["wall_ns"],
                counts={
                    key: len(snapshot[key])
                    for key in ("orders", "fills", "funding_payments", "liquidations")
                },
                positions=[
                    {field: row[field] for field in fields if field in row}
                    for row in positions
                ],
                # Gap reasons embed private source identities; publish only their family.
                reasons=sorted({reason.split(":", 1)[0] for reason in reasons}),
            )
        )
    return outcomes


def prepare(client, checks, demo, recorded, cuts, identity):
    cases = []
    metadata = client.request("GET", "/api/v1/instruments?source_id=" + demo["id"])[
        "instruments"
    ]
    instruments = {row["instrument_id"]: row for row in metadata}
    for label in FAMILIES[:4]:
        client.family = label
        instrument = instruments[SPOT]
        client.open(demo, SPOT)
        cfg, book, _ = configure(
            client,
            instrument,
            fee=None
            if label == "unknown_fee"
            else "0"
            if label == "zero_fee"
            else "10",
            initial_base="0.1" if label == "unknown_basis" else None,
        )
        snapshot = order(client, "sell" if label == "unknown_basis" else "buy", "0.02")
        if label == "spot_roundtrip":
            snapshot = order(client, "sell", "0.01")
        if label == "unknown_fee":
            checks.equal(
                label + " no fills",
                len(snapshot["fills"]),
                0,
                public=True,
                unit="fills",
            )
            checks.require(
                label + " explicit reason",
                "unknown_fees" in snapshot["orders"][0]["reasons"],
            )
            checks.number(
                label + " unchanged free balance",
                free(snapshot, instrument["quote"]["asset_id"]),
                Decimal("1000000"),
                "USD",
            )
        else:
            checks.require(
                label + " expected fill count",
                len(snapshot["fills"]) == (2 if label == "spot_roundtrip" else 1),
            )
            check_fills(checks, label, snapshot, instrument, [book])
            checks.number(
                label + " requested first fill",
                snapshot["fills"][0]["quantity"],
                Decimal("0.02"),
                "BTC",
            )
            if label == "spot_roundtrip":
                checks.number(
                    label + " requested closing fill",
                    snapshot["fills"][1]["quantity"],
                    Decimal("0.01"),
                    "BTC",
                )
            position = snapshot["positions"][0]
            if label == "unknown_basis":
                checks.number(
                    label + " absent cost basis",
                    position["cost_basis_quote"],
                    None,
                    "USD",
                )
                checks.number(
                    label + " absent realized P&L",
                    position["realized_pnl_quote"],
                    None,
                    "USD",
                )
                checks.number(
                    label + " remaining initial inventory",
                    position["quantity"],
                    Decimal("0.08"),
                    "BTC",
                )
                checks.number(
                    label + " absent unrealized P&L",
                    position["unrealized_pnl_quote"],
                    None,
                    "USD",
                )
            else:
                buy = snapshot["fills"][0]
                cost = exact(buy["notional_quote"]) + exact(buy["fee_amount"])
                remaining = exact(buy["quantity"])
                realized = ZERO
                cash = Decimal("1000000") - cost
                if label == "spot_roundtrip":
                    sell = snapshot["fills"][1]
                    fraction = exact(sell["quantity"]) / remaining
                    proceeds = exact(sell["notional_quote"]) - exact(sell["fee_amount"])
                    realized = proceeds - cost * fraction
                    cost *= 1 - fraction
                    remaining -= exact(sell["quantity"])
                    cash += proceeds
                mark = exact(book["bids"][0]["price"])
                for field, value in (
                    ("quantity", remaining),
                    ("cost_basis_quote", cost),
                    ("realized_pnl_quote", realized),
                    ("mark_price", mark),
                    ("unrealized_pnl_quote", remaining * mark - cost),
                ):
                    checks.number(
                        label + " " + field,
                        position[field],
                        value,
                        "BTC"
                        if field == "quantity"
                        else "USD/BTC"
                        if field == "mark_price"
                        else "USD",
                    )
                checks.number(
                    label + " quote balance",
                    free(snapshot, instrument["quote"]["asset_id"]),
                    cash,
                    "USD",
                )
        preserve(client, cases, label, demo, instrument, cfg, checks)

    instrument = instruments[PERP]
    for label, side in (("perpetual_long", "buy"), ("perpetual_short", "sell")):
        client.family = label
        client.open(demo, PERP)
        cfg, book, _ = configure(client, instrument)
        snapshot = order(client, side, "0.02")
        check_open(checks, label, snapshot, instrument, cfg, book)
        preserve(client, cases, label, demo, instrument, cfg, checks)

    # At native demo tick 4 the best bid really has six BTC; asks retain five.
    # Opening a six-BTC short then adverse modeled funding exhausts the true asks,
    # leaving a protective residual rather than manufacturing a complete close.
    client.family = "protective_residual"
    client.open(demo, PERP)
    for _ in range(400):
        book, now = client.book(PERP)
        if exact(book["bids"][0]["quantity"]) == Decimal(6):
            break
        client.advance()
    else:
        raise ValueError("native demo six-BTC bid fixture not encountered")
    due = int(now["wall_ns"]) + 1
    cfg, book, now = configure(
        client,
        instrument,
        funding=dict(mode="events", events=[dict(wall_ns=str(due), rate="-0.9")]),
    )
    opened = order(client, "sell", "6")
    check_open(
        checks, "protective opening", opened, instrument, cfg, book, quantity=Decimal(6)
    )
    client.advance()
    snapshot = client.query()
    checks.require(
        "protective one funding payment", len(snapshot["funding_payments"]) == 1
    )
    payment = snapshot["funding_payments"][0]
    payment_amount = Decimal(6) * exact(book["asks"][0]["price"]) * Decimal("0.9")
    checks.number(
        "protective funding debit",
        payment["amount"],
        payment_amount,
        instrument["settlement"]["ticker"],
    )
    checks.equal(
        "funding exact boundary",
        payment["at"]["wall_ns"],
        str(due),
        public=True,
        unit="UTC ns",
    )
    checks.require("protective liquidation records", len(snapshot["liquidations"]) >= 1)
    checks.require(
        "protective actual residual", snapshot["perpetual_positions"][0]["liquidating"]
    )
    check_fills(checks, "protective", snapshot, instrument, [book])
    # Independently settle each consumed close level against its proportional
    # original isolated collateral. No product accounting helpers are imported.
    opened_position = opened["perpetual_positions"][0]
    quantity = Decimal(-6)
    margin = exact(opened_position["initial_margin"])
    collateral = margin - payment_amount
    realized = penalty = closing_fees = debt = ZERO
    returned = ZERO
    entry = exact(opened_position["entry_price"])
    for fill in snapshot["fills"][1:]:
        for level in fill["consumed_levels"]:
            amount, price = exact(level["native_quantity"]), exact(level["price"])
            fraction = amount / abs(quantity)
            pnl = -amount * (price - entry)
            fee, charge = (
                amount * price * Decimal("0.001"),
                amount * price * Decimal("0.005"),
            )
            net = collateral + pnl - fee - charge
            release = (
                max(ZERO, net)
                if amount == abs(quantity)
                else min(
                    max(ZERO, net),
                    max(ZERO, collateral * fraction + pnl - fee - charge),
                )
            )
            flat = amount == abs(quantity)
            margin = ZERO if flat else margin - margin * fraction
            collateral = ZERO if flat else net - release
            debt += max(ZERO, -net) if flat else ZERO
            quantity += amount
            returned += release
            realized += pnl
            penalty += charge
            closing_fees += fee
    p = snapshot["perpetual_positions"][0]
    for field, value in (
        ("quantity", quantity),
        ("initial_margin", margin),
        ("isolated_collateral", collateral),
        ("realized_pnl", realized),
        ("funding_paid", payment_amount),
        ("liquidation_fees_paid", penalty),
        ("debt", debt),
        ("fees_paid", exact(opened_position["fees_paid"]) + closing_fees),
    ):
        checks.number(
            "protective " + field,
            p[field],
            value,
            "BTC" if field == "quantity" else instrument["settlement"]["ticker"],
        )
    checks.number(
        "protective free collateral",
        free(snapshot, instrument["settlement"]["asset_id"]),
        exact(free(opened, instrument["settlement"]["asset_id"])) + returned,
        instrument["settlement"]["ticker"],
    )
    checks.require("protective exact remaining exposure", abs(quantity) == Decimal(1))
    for record in snapshot["liquidations"]:
        checks.number(
            "protective remaining identity",
            record["remaining_quantity"],
            exact(record["requested_quantity"]) - exact(record["filled_quantity"]),
            "BTC",
        )
        linked = next(
            (f for f in snapshot["fills"] if f["fill_id"] == record["fill_id"]), None
        )
        checks.number(
            "protective penalty distinct from trade fee",
            record["fee_amount"],
            ZERO
            if linked is None
            else exact(linked["notional_quote"]) * Decimal("0.005"),
            instrument["settlement"]["ticker"],
        )
    preserve(client, cases, "protective_residual", demo, instrument, cfg, checks)

    client.family = "protective_debt"
    client.open(demo, PERP)
    book, now = client.book(PERP)
    due = int(now["wall_ns"]) + 1
    cfg, book, _ = configure(
        client,
        instrument,
        funding=dict(mode="events", events=[dict(wall_ns=str(due), rate="-0.9")]),
    )
    opened = order(client, "sell", "0.02")
    check_open(checks, "debt opening", opened, instrument, cfg, book)
    client.advance()
    snapshot = client.query()
    checks.require("debt one funding payment", len(snapshot["funding_payments"]) == 1)
    checks.require(
        "debt one protective close",
        len(snapshot["liquidations"]) == 1 and len(snapshot["fills"]) == 2,
    )
    check_fills(checks, "debt", snapshot, instrument, [book])
    q = Decimal("0.02")
    entry = exact(book["bids"][0]["price"])
    exit_price = exact(book["asks"][0]["price"])
    initial_margin = q * entry / 2
    payment = q * exit_price * Decimal("0.9")
    gross = q * (entry - exit_price)
    close_fee = q * exit_price * Decimal("0.001")
    penalty = q * exit_price * Decimal("0.005")
    debt = -(initial_margin - payment + gross - close_fee - penalty)
    p = snapshot["perpetual_positions"][0]
    unit = instrument["settlement"]["ticker"]
    for field, expected in (
        ("quantity", ZERO),
        ("initial_margin", ZERO),
        ("isolated_collateral", ZERO),
        ("debt", debt),
        ("realized_pnl", gross),
        ("funding_paid", payment),
        ("liquidation_fees_paid", penalty),
        ("fees_paid", q * entry * Decimal("0.001") + close_fee),
    ):
        checks.number(
            "debt " + field, p[field], expected, "BTC" if field == "quantity" else unit
        )
    checks.require("positive debt not socialized", debt > ZERO)
    checks.number(
        "debt free collateral unchanged",
        free(snapshot, instrument["settlement"]["asset_id"]),
        exact(free(opened, instrument["settlement"]["asset_id"])),
        unit,
    )
    checks.number(
        "debt funding payment", snapshot["funding_payments"][0]["amount"], payment, unit
    )
    checks.number(
        "debt liquidation obligation", snapshot["liquidations"][0]["debt"], debt, unit
    )
    preserve(client, cases, "protective_debt", demo, instrument, cfg, checks)

    client.family = "funding_overrun"
    client.open(demo, PERP)
    book, now = client.book(PERP)
    cfg, book, _ = configure(
        client,
        instrument,
        funding=dict(
            mode="periodic",
            rate="0.0001",
            interval_ns="1",
            first_wall_ns=str(int(now["wall_ns"]) + 100_000_000),
        ),
    )
    before = order(client, "buy", "0.02")
    check_open(checks, "overrun opening", before, instrument, cfg, book)
    overrun_anchor_delivery = before["delivery_index"]
    for _ in range(128):
        before = client.query()
        client.advance()
        frozen = client.query()
        if "paper_frozen" in frozen["reasons"]:
            break
    else:
        raise ValueError("bounded funding overrun case never froze")
    checks.require(
        "funding overrun freeze cause",
        "funding_catchup_limit" in frozen["reasons"]
        and "paper_frozen" in frozen["reasons"],
    )
    expected_at = frozen_clock(
        checks, "funding_overrun", before, frozen, book["asof"], overrun_anchor_delivery
    )
    for field in (
        "at",
        "delivery_index",
        "balances",
        "orders",
        "fills",
        "funding_payments",
        "liquidations",
    ):
        checks.equal(
            "overrun retained " + field,
            frozen[field],
            expected_at if field == "at" else before[field],
        )
    client.advance()
    checks.equal("overrun query cannot thaw", client.query(), frozen)
    preserve(
        client, cases, "funding_overrun", demo, instrument, cfg, checks, frozen=True
    )

    client.family = "continuity_freeze"
    client.open(recorded, PERP)
    client.seek(cuts[SPOT + ":gap"] - 1)
    cfg, book, _ = configure(client, instrument)
    opened = order(client, "buy", "0.02")
    check_open(checks, "continuity opening", opened, instrument, cfg, book)
    client.advance(cuts[SPOT + ":recovered"] - client.cursor())
    checks.require(
        "unrelated spot book gap does not freeze perpetual",
        "paper_frozen" not in client.query()["reasons"],
    )
    client.advance(cuts[PERP + ":gap"] - 1 - client.cursor())
    before = client.query()
    client.advance()
    frozen = client.query()
    checks.require(
        "true continuity freeze",
        "paper_frozen" in frozen["reasons"]
        and any(reason.startswith("observation_gap:") for reason in frozen["reasons"]),
    )
    expected_at = frozen_clock(
        checks,
        "continuity_freeze",
        before,
        frozen,
        book["asof"],
        opened["delivery_index"],
    )
    for field in (
        "at",
        "delivery_index",
        "balances",
        "orders",
        "fills",
        "funding_payments",
        "liquidations",
    ):
        checks.equal(
            "continuity retained " + field,
            frozen[field],
            expected_at if field == "at" else before[field],
        )
    client.advance(cuts[PERP + ":recovered"] - client.cursor())
    client.book(PERP)  # Must really recover native eligible depth.
    checks.equal("recovered book cannot thaw ledger", client.query(), frozen)
    checks.true(
        "market ahead of frozen accounting",
        client.cursor() > int(frozen["delivery_index"]),
    )
    checks.equal(
        "verified capture source identity", frozen["run"]["source_id"], identity
    )
    for field in (
        "mark_price",
        "unrealized_pnl",
        "equity",
        "maintenance_margin",
        "shortfall",
    ):
        checks.number(
            "frozen unavailable " + field,
            frozen["perpetual_positions"][0][field],
            None,
            instrument["settlement"]["ticker"],
        )
    preserve(
        client,
        cases,
        "continuity_freeze",
        recorded,
        instrument,
        cfg,
        checks,
        frozen=True,
    )
    return cases


def restart(client, checks, before, demo, recorded):
    known = before["known_owner_ids"]
    active = client.request("GET", "/api/v1/sessions")["sessions"]
    checks.require(
        "deliberate old owners absent", not any(row["id"] in known for row in active)
    )
    checks.require("restart dedicated session scope", not active)
    for identifier in known:
        try:
            client.request("GET", "/api/v1/sessions/" + identifier)
        except ApiError as error:
            checks.equal("old owner route gone", error.status, 404)
        else:
            checks.require("old owner must not survive", False)
    for case in before["cases"]:
        client.family = case["family"]
        label = case["family"]
        source = demo if case["source_mode"] == "demo" else recorded
        client.open(source, case["instrument"]["instrument_id"])
        checks.equal(label + " no automatic adoption", client.query()["run"], None)
        run_id = case["snapshot"]["run"]["run_id"]
        checks.equal(
            label + " immutable archive", archive(client, run_id), case["archive"]
        )
        summaries = client.owned("paper/runs", limit=100)["runs"]
        summary = next((row for row in summaries if row["run_id"] == run_id), None)
        checks.require(label + " durable summary exists", summary is not None)
        for field in (
            "run_id",
            "source_id",
            "created_at",
            "delivery_index",
            "revision",
            "parent_run_id",
        ):
            checks.equal(
                label + " summary " + field,
                summary[field],
                case["snapshot"]["run"][field],
            )
        notes = client.owned(
            "journal/query", all_sources=True, run_id=run_id, limit=100
        )["entries"]
        checks.equal(
            label + " immutable journal origin and links", notes, [case["note"]]
        )
        client.seek(case["prefix"])
        prior = client.query()
        if case["frozen"]:
            try:
                client.owned("paper/resume", run_id=run_id, **LIMITS)
            except ApiError as error:
                checks.true(
                    label + " incomplete prefix refusal",
                    "paper_resume_incomplete_accounting_prefix" in error.body,
                )
            else:
                checks.require(label + " frozen resume must refuse", False)
            checks.equal(label + " failed resume atomic", client.query(), prior)
        else:
            client.settle(client.owned("paper/resume", run_id=run_id, **LIMITS))
            checks.equal(
                label + " exact-prefix resume records and ids",
                client.query(),
                case["snapshot"],
            )
            checks.equal(
                label + " exact-prefix cursor", client.cursor(), case["prefix"]
            )
        checks.equal(
            label + " archive unchanged after resume",
            archive(client, run_id),
            case["archive"],
        )
        client.close()


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("phase", choices=("prepare", "restart"))
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    parser.add_argument("--server-pid", type=int, required=True)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--offline-server", action="store_true", required=True)
    args = parser.parse_args()
    checks = Checks()
    client = None
    root = None
    report = dict(
        kind="PR5 independent offline financial qualification",
        phase=args.phase,
        status="failed",
        expected_families=list(FAMILIES),
        limitations=[
            "Synthetic offline fixtures only; not live trading or venue risk certification.",
            "RecordingReader is shared only for verified source decoding; financial formulas use independent Decimal arithmetic.",
            "Bounded HTTP evidence; every populated family must fit the requested 100-record windows.",
            "Process restart is operator-performed, checked using listener ownership, process lifetime and vanished session identities.",
        ],
    )
    private = {}
    leave_owner = False
    try:
        client = Client(args.base_url)
        root, state, capture, process = safe_paths(args, client)
        for name in (
            "public-" + args.phase + ".json",
            "private-" + args.phase + ".json",
        ):
            if (root / name).exists():
                raise ValueError("phase evidence exists; refuse overwrite")
        cuts, identity, batch_count = population(capture)
        demo, recorded = sources(client, capture)
        with localcontext() as context:
            context.prec = 80
            if args.phase == "prepare":
                checks.require(
                    "dedicated empty owner scope",
                    not client.request("GET", "/api/v1/sessions")["sessions"],
                )
                client.family = "native_store_initialization"
                client.open(demo, SPOT)
                checks.require(
                    "initial owner has no paper run", client.query()["run"] is None
                )
                checks.require(
                    "initial journal is empty",
                    not client.owned("journal/query", all_sources=True, limit=100)[
                        "entries"
                    ],
                )
                client.close()
                initial = store_evidence(state)
                checks.require(
                    "dedicated empty native state",
                    all(not rows for rows in initial.values()),
                )
                cases = prepare(client, checks, demo, recorded, cuts, identity)
                checks.equal(
                    "populated family set",
                    sorted(case["family"] for case in cases),
                    sorted(FAMILIES),
                )
                checks.equal(
                    "populated family count",
                    len(cases),
                    len(FAMILIES),
                    public=True,
                    unit="families",
                )
                client.open(demo, SPOT)
                summaries = client.owned("paper/runs", limit=100)["runs"]
                notes = client.owned("journal/query", all_sources=True, limit=100)[
                    "entries"
                ]
                checks.equal(
                    "durable run count",
                    len(summaries),
                    len(FAMILIES),
                    public=True,
                    unit="runs",
                )
                checks.equal(
                    "durable note count",
                    len(notes),
                    len(FAMILIES),
                    public=True,
                    unit="notes",
                )
                private.update(
                    cases=cases,
                    known_owner_ids=list(client.owned_ids),
                    process=process,
                    server_pid=args.server_pid,
                    capture_identity=identity,
                    base_url=args.base_url,
                    state=str(state),
                    store=store_evidence(state),
                )
                leave_owner = not checks.failures
            else:
                before = json.loads((root / "private-prepare.json").read_text())
                checks.require(
                    "successful preparation required", before["status"] == "passed"
                )
                checks.require("same explicit state", before["state"] == str(state))
                checks.equal(
                    "same verified capture", identity, before["capture_identity"]
                )
                checks.require(
                    "different process lifetime", process != before["process"]
                )
                checks.require(
                    "old process really stopped",
                    fingerprint(before["server_pid"]) != before["process"],
                )
                checks.equal(
                    "durable native rows before any restart mutation",
                    store_evidence(state),
                    before["store"],
                )
                restart(client, checks, before, demo, recorded)
                checks.equal(
                    "durable rows after readonly review and exact resume",
                    store_evidence(state),
                    before["store"],
                )
                private["cases"] = before["cases"]
            report["verified_capture_deliveries"] = batch_count
            report["family_counts"] = {
                family: sum(
                    case["family"] == family for case in private.get("cases", [])
                )
                for family in FAMILIES
            }
            report["outcomes"] = public_outcomes(private.get("cases", []))
            report["status"] = "failed" if checks.failures else "passed"
    except (Exception, KeyboardInterrupt) as error:
        report["error"] = {
            "type": type(error).__name__,
            "message": "Qualification stopped; see private phase evidence for native detail.",
        }
        private["error"] = {
            "type": type(error).__name__,
            "message": str(error),
            "phase": args.phase,
            "family": client.family if client else "initialization",
            "last_http_operation": client.operation if client else None,
            "native_detail": error.body if isinstance(error, ApiError) else None,
        }
        leave_owner = False
    finally:
        if client is not None and not leave_owner:
            try:
                client.close()
            except Exception as error:
                report["status"] = "failed"
                report["cleanup"] = "owned session cleanup failed"
                private["cleanup_error"] = str(error)
        report.update(
            checks=checks.count,
            discrepancies=checks.failures,
            concrete_values=checks.values,
            clock_reconciliations=checks.clock_reconciliations,
            http_requests=client.requests if client else 0,
            deliberately_retained_owners=len(client.owned_ids) if client else 0,
        )
        private.update(status=report["status"], discrepancies=checks.private_failures)
        if root is not None:
            try:
                save_new(root / ("private-" + args.phase + ".json"), private)
                save_new(root / ("public-" + args.phase + ".json"), report)
            except Exception:
                report["status"] = "failed"
                report["evidence_write"] = "refused_or_failed"
    print(json.dumps(report, default=text, sort_keys=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
