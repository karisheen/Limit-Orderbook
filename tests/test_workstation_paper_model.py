"""Synthetic finite-domain checks and real-engine fault sensitivity controls."""

import pytest

from src.workstation.paper import PaperEngine
from tools.paper_conformance import Mismatch, check
from tools.paper_model import expectations
from tools.verify_paper import minimize, run


class ReseedRetainedProjectionOnReplay(PaperEngine):
    """Mistake retained D2 projection for durable creation authority on replay."""

    def on_batch(self, batch, books, clock, *, bookless_invalid=False):
        if (
            self._run is not None
            and not self._activated
            and batch.delivery_index == self._run.delivery_index
            and self._baseline is not None
            and not self._baseline[1]
        ):
            self._baseline = self._baseline[0], books
        super().on_batch(batch, books, clock, bookless_invalid=bookless_invalid)


class DiscardReservationsOnLoss(PaperEngine):
    def _invalidate_books(self, keys):
        super()._invalidate_books(keys)
        self._reservations.clear()


class KeepDelayedEvidenceOnLoss(PaperEngine):
    def _invalidate_books(self, keys):
        delayed, retained_bytes = self._delayed, self._delayed_bytes
        super()._invalidate_books(keys)
        self._delayed, self._delayed_bytes = delayed, retained_bytes


class LoseReservationsOnRestore(PaperEngine):
    def restore(self, state):
        super().restore(state)
        self._reservations.clear()


class OmitPartialCashReason(PaperEngine):
    def _finish(self, order, reasons, quantity=0):
        if 0 < quantity < order.request.quantity:
            reasons = tuple(
                reason for reason in reasons if reason != "insufficient_cash"
            )
        super()._finish(order, reasons, quantity)


def test_fast_paper_finite_domain_gate():
    report = run()
    assert report["status"] == "passed", report


@pytest.mark.parametrize(
    "engine_type,mode,delay,word,phase,field,prefix,reduced_words",
    [
        (
            ReseedRetainedProjectionOnReplay,
            "implicit",
            0,
            "bttt",
            "reset",
            "orders",
            "b",
            ("b",),
        ),
        (
            ReseedRetainedProjectionOnReplay,
            "empty",
            0,
            "bttt",
            "reset",
            "orders",
            "b",
            ("b",),
        ),
        (
            DiscardReservationsOnLoss,
            "explicit",
            0,
            "tbg2Bt",
            "original",
            "liquidity",
            "tbg",
            ("bg",),
        ),
        (
            KeepDelayedEvidenceOnLoss,
            "explicit",
            2,
            "tgttbt",
            "original",
            "liquidity",
            "tg",
            ("g",),
        ),
        (
            LoseReservationsOnRestore,
            "explicit",
            0,
            "bttt2Bt",
            "restore",
            "liquidity",
            "btt",
            ("b", "B"),
        ),
    ],
)
def test_real_engine_faults_are_detected_and_reduced(
    engine_type, mode, delay, word, phase, field, prefix, reduced_words
):
    control = check(mode, delay, word, rebuild=True)
    assert all(control[name] > 0 for name in ("reset", "reload", "restore"))
    assert sum(control[name] for name in ("filled", "partial", "cancelled")) == sum(
        action in "bB" for action in word
    )

    with pytest.raises(Mismatch) as caught:
        check(mode, delay, word, rebuild=True, engine_type=engine_type)
    failure = caught.value
    assert (failure.phase, failure.field, failure.prefix) == (phase, field, prefix)
    assert failure.expected != failure.actual
    assert word.startswith(failure.prefix)

    reduced = minimize(mode, delay, word, failure, engine_type=engine_type)
    assert len(reduced) < len(word)
    remaining = iter(word)
    assert all(action in remaining for action in reduced)
    # Loss is observable without a later IOC; restore needs only one terminal IOC.
    assert reduced in reduced_words

    check(mode, delay, reduced, rebuild=True)
    with pytest.raises(Mismatch) as caught:
        check(mode, delay, reduced, rebuild=True, engine_type=engine_type)
    assert (caught.value.phase, caught.value.field) == (phase, field)
    assert caught.value.expected != caught.value.actual

    # Minimality is relative to the same observable failure, not a preferred tie.
    for index in range(len(reduced)):
        candidate = reduced[:index] + reduced[index + 1 :]
        try:
            check(mode, delay, candidate, rebuild=True, engine_type=engine_type)
        except Mismatch as other:
            assert (other.phase, other.field) != (phase, field)


@pytest.mark.parametrize(
    "word,cash,units,filled,reasons",
    [
        # $202 + $204.02 consumes the exact initial $406.02, fees included.
        (
            "BxB2b",
            0,
            4,
            (2, 2, 0),
            ("insufficient_cash", "ioc_remainder_cancelled"),
        ),
        # A 2 -> 1 -> 2 refresh clips consumed depth to one, not zero.
        # The remaining $103.02 buys only one $102.01 lot, leaving $1.01.
        (
            "B12BxBb",
            101,
            4,
            (2, 1, 1, 0),
            ("insufficient_cash", "ioc_remainder_cancelled"),
        ),
        # Seeing 101 covers absent 100: its consumed reservation is released.
        ("bx2B", 10302, 3, (1, 2), ()),
        # Seeing 100 does NOT cover absent 101 beyond the one-level depth.
        (
            "xB2xb",
            20200,
            2,
            (2, 0),
            ("no_unreserved_depth", "ioc_remainder_cancelled"),
        ),
    ],
)
def test_hand_computed_fee_lot_and_coverage_boundaries(
    word, cash, units, filled, reasons
):
    final = tuple(expectations("explicit", 0, word))[-1]
    assert (final.state.cash, final.state.units) == (cash, units)
    assert tuple(order.filled for order in final.orders) == filled
    assert final.orders[-1].reasons == reasons
    check("explicit", 0, word)


def test_cash_limited_and_depth_limited_partial_reasons():
    final = tuple(expectations("explicit", 0, "B12BxB"))[-1]
    assert (final.state.cash, final.state.units) == (101, 4)
    assert tuple((order.requested, order.filled) for order in final.orders) == (
        (2, 2),
        (2, 1),
        (2, 1),
    )
    # The middle IOC sees one unreserved $100 lot but can afford two.
    # The last sees two $101 lots but $103.02 affords only one with fees.
    assert tuple(order.reasons for order in final.orders) == (
        (),
        ("known_depth_exhausted", "ioc_remainder_cancelled"),
        ("insufficient_cash", "known_depth_exhausted", "ioc_remainder_cancelled"),
    )
    check("explicit", 0, "B12BxB", rebuild=True)


def test_omitting_partial_cash_reason_is_an_orders_mismatch():
    check("explicit", 0, "B12BxB", rebuild=True)
    with pytest.raises(Mismatch) as caught:
        check("explicit", 0, "B12BxB", rebuild=True, engine_type=OmitPartialCashReason)
    failure = caught.value
    assert (failure.phase, failure.field, failure.prefix) == (
        "original",
        "orders",
        "B12BxB",
    )
    assert failure.expected == (
        "insufficient_cash",
        "known_depth_exhausted",
        "ioc_remainder_cancelled",
    )
    assert failure.actual == ("known_depth_exhausted", "ioc_remainder_cancelled")


def test_terminal_reservation_loss_is_observable_immediately_on_restore():
    check("explicit", 0, "b", rebuild=True)
    with pytest.raises(Mismatch) as caught:
        check("explicit", 0, "b", rebuild=True, engine_type=LoseReservationsOnRestore)
    failure = caught.value
    assert (failure.phase, failure.field, failure.prefix) == (
        "restore",
        "liquidity",
        "b",
    )
    assert failure.expected != failure.actual


def test_creation_latency_uses_creation_clock_but_keeps_original_book_provenance():
    prefixes = tuple(expectations("explicit", 2, "tbtb"))
    assert tuple(item.delivery for item in prefixes) == (2, 3, 3, 4, 4)
    assert tuple(item.state.visible for item in prefixes) == ("", "", "", "2", "2")
    early, mature = prefixes[-1].orders
    assert (early.delivery, early.filled, early.reasons) == (
        3,
        0,
        ("instrument_not_observed", "ioc_remainder_cancelled"),
    )
    assert (
        mature.delivery,
        mature.requested,
        mature.filled,
        mature.price,
        mature.origin,
        mature.revision,
        mature.reasons,
    ) == (4, 1, 1, 100, 1, 1, ())
    assert (prefixes[-1].state.cash, prefixes[-1].state.units) == (30502, 1)
    check("explicit", 2, "tbtb", rebuild=True)

    # A loss at the exact due time invalidates the queue before it can mature.
    lost = tuple(expectations("explicit", 2, "tgb"))[-1]
    assert lost.state.visible == ""
    assert (lost.state.cash, lost.state.units) == (40602, 0)
    assert (lost.orders[-1].filled, lost.orders[-1].reasons) == (
        0,
        ("instrument_not_observed", "ioc_remainder_cancelled"),
    )
    check("explicit", 2, "tgb", rebuild=True)
