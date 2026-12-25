"""
E-commerce scenario (scenarios/ecommerce/ecommerce_scenario.el): the verifier.

Static builds (from the file alone) cover the order line. Hybrid builds (from
a running state) also cover a revoked ordering authority, the same-day duty
once an order is accepted, and the two receiving chains once goods arrive.

Model sizes are pinned as (states, transitions) at horizon 10. A change to
the scenario that adds a live duty, a permit that names its action or a
revocable authorization multiplies them, so a moved size is worth a look
before it is pinned again.

Two kinds of build are left out because they are too large (measured sizes in
scenarios/README.md): every duty live at once, and the large time scale once
an order has been accepted or goods have arrived beside a live order line.
"""
import contextlib
import io
from pathlib import Path

import pytest

from el_engine import grant_token, token_from_spec
from el_kripke import build_kripke_from_runtime, build_kripke_model, suggest_deadline_scale
from el_parser import parse_string
from el_runtime import Runtime

SCENARIO = Path(__file__).resolve().parent.parent / "scenarios/ecommerce/ecommerce_scenario.el"

HORIZON = 10
# One step stands for 4800 minutes: every deadline then fits the horizon.
LARGE_SCALE = 4800

# The holders the commitments, delegations and authorizations of the order
# line give its tokens. No other permit names an action, so no other grant
# changes a model.
ORDER_LINE = [("deliveryBurden", "ShippingSubsystem"), ("paymentBurden", "BuyerFirm"),
              ("orderPermit", "BuyerSystem")]

PLACE = ("placeOrder", "BuyerSystem", {})
ACCEPT = ("acceptOrderBeforeCutoff", "ESystem",
          {"the order was accepted before 4 PM": True, "all ordered widgets are in stock": True})
RECEIVE = ("receiveGoods", "AdministrationSubsystem", {})

EVENTUAL_DELIVERY = "discharged_by: widgetsDelivered\n    discharge_mode: eventual"
STRICT_DELIVERY = "discharged_by: widgetsDelivered\n    discharge_mode: strict"


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


def _parsed(text):
    result = _quiet(parse_string, text, validate=False)
    assert result.model is not None, result.errors
    return result.model


@pytest.fixture(scope="module")
def spec():
    return _parsed(SCENARIO.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def strict_spec():
    """The scenario with delivery made strict."""
    text = SCENARIO.read_text(encoding="utf-8")
    assert text.count(EVENTUAL_DELIVERY) == 1
    return _parsed(text.replace(EVENTUAL_DELIVERY, STRICT_DELIVERY))


def _static(spec, scale=1):
    return _quiet(build_kripke_model, spec, horizon=HORIZON, deadline_scale=scale)


def _runtime(spec, acts=(), grants=ORDER_LINE):
    state = _quiet(Runtime.build_from_spec, spec).current_state()
    for token, holder in grants:
        state = grant_token(state, token_from_spec(spec, token, holder, 0))
    rt = Runtime(state, spec)
    for action, actor, facts in acts:
        record = rt.advance(action, actor, facts)
        assert record.outcome == "ok", record.reason
    return rt


def _hybrid(rt, scale=1):
    return _quiet(build_kripke_from_runtime, rt, horizon=HORIZON, deadline_scale=scale)


def _size(km):
    return len(km.worlds), sum(len(targets) for targets in km.edges.values())


# ── Sizes ────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("scale, size, strict_size", [
    (1, (143, 142), (24, 23)),
    (LARGE_SCALE, (274, 273), (29, 28)),
])
def test_static_sizes(spec, strict_spec, scale, size, strict_size):
    assert _size(_static(spec, scale)) == size
    assert _size(_static(strict_spec, scale)) == strict_size


@pytest.mark.parametrize("acts, grants, scale, size", [
    ((), ORDER_LINE, 1, (418, 799)),
    ((), ORDER_LINE, LARGE_SCALE, (791, 1496)),
    ((PLACE,), ORDER_LINE, 1, (829, 1848)),
    ((PLACE,), ORDER_LINE, LARGE_SCALE, (1558, 3439)),
    ((PLACE, ACCEPT), ORDER_LINE, 1, (1698, 4829)),
    ((RECEIVE,), [], 1, (174, 454)),
    ((RECEIVE,), [], LARGE_SCALE, (368, 1014)),
    ((RECEIVE,), ORDER_LINE, 1, (7597, 22835)),
], ids=["start", "start, large scale", "ordered", "ordered, large scale", "accepted",
        "goods arrived, chains only", "goods arrived, chains only, large scale",
        "goods arrived beside the order line"])
def test_hybrid_sizes(spec, acts, grants, scale, size):
    assert _size(_hybrid(_runtime(spec, acts, grants), scale)) == size


def test_the_large_scale_is_the_suggested_one(spec):
    assert suggest_deadline_scale(spec, HORIZON) == LARGE_SCALE


# ── Static: the order line ───────────────────────────────────────────────────

@pytest.mark.parametrize("scale, status", [(1, "not resolved within horizon"), (LARGE_SCALE, None)])
@pytest.mark.parametrize("burden", ["deliveryBurden", "paymentBurden"])
def test_delivery_and_payment_can_happen_but_are_not_guaranteed(spec, burden, scale, status):
    """At one minute a step no deadline is reached, so the guarantee is left
    open; at the large scale a missed deadline is a counterexample."""
    km = _static(spec, scale)
    verdict = km.check_obligation(burden)
    assert (verdict.satisfied, verdict.status) == (False, status)
    assert bool(verdict.counterexample_path) is (status is None)
    assert km.check_permission(burden).satisfied


@pytest.mark.parametrize("scale", [1, LARGE_SCALE])
def test_strict_delivery_is_guaranteed_and_payment_is_not(strict_spec, scale):
    km = _static(strict_spec, scale)
    assert km.check_obligation("deliveryBurden").satisfied
    assert not km.check_obligation("paymentBurden").satisfied


def test_static_chains(spec):
    km = _static(spec)
    assert km.check_obligation("deliveryBurden").chain == ["ECom", "ESystem", "ShippingSubsystem"]
    assert km.check_obligation("paymentBurden").chain == ["BuyerFirm"]


def test_the_static_build_has_no_duty_an_action_creates(spec):
    created = {"sameDayShipmentBurden", "replenishBurden", "adjustInventoryBurden",
               "adjustOrdersBurden", "restockingFeeBurden"}
    assert not created & set(_static(spec).obligation_descriptors)


def test_the_market_analysis_duty_is_never_triggered(spec):
    """Its event comes from outside; no action of the scenario raises it."""
    verdict = _static(spec, LARGE_SCALE).check_obligation("marketAnalysisBurden")
    assert verdict.status == "not triggered within horizon"


# ── Hybrid ───────────────────────────────────────────────────────────────────

def test_the_authority_can_be_revoked_and_the_objective_stays_reachable(spec):
    rt = _runtime(spec)
    prop = "objective_satisfied:commerceCommunity"
    km = _hybrid(rt)
    assert km.EF(km.initial, prop)
    assert any(dict(w.embargo_states).get("orderingEmbargo") == "active" for w in km.worlds)
    assert any(dict(w.embargo_states).get("orderingEmbargo") != "active" for w in km.worlds)


def test_the_same_day_duty_can_be_missed(spec):
    km = _hybrid(_runtime(spec, [PLACE, ACCEPT]))
    assert not km.check_obligation("sameDayShipmentBurden").satisfied
    assert km.check_permission("sameDayShipmentBurden").satisfied


def test_the_warehouse_objective_needs_both_chains(spec):
    prop = "objective_satisfied:warehouseCommunity"
    rt = _runtime(spec, [RECEIVE], grants=[])
    km = _hybrid(rt)
    assert not km.satisfies(km.initial, prop)
    assert km.EF(km.initial, prop)

    assert rt.advance("adjustOutstandingOrders", "PurchasingSubsystem").outcome == "ok"
    km = _hybrid(rt)
    assert not km.satisfies(km.initial, prop)

    assert rt.advance("adjustInventory", "InventorySubsystem").outcome == "ok"
    km = _hybrid(rt)
    assert km.satisfies(km.initial, prop)
