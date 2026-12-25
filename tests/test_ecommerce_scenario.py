"""
E-commerce scenario (scenarios/ecommerce/ecommerce_scenario.el): the engine,
the accountability query and the API routes, checked against the parsed
specification.

Mechanisms under test:
  - the order line: a firm's system orders, shipping delivers, the firm pays
  - principal and agent: the agent acts under a revocable authority and the
    firm is accountable; after a revocation the next order is refused and
    recorded
  - the three ways to break a rule: a same-day shipment missed (found when
    deadlines are checked), an obstructed audit and a salary record shown
    without a permit (both declared by the manager)
  - receiving goods: two chains in either order, then the join
  - an investigation that stops a supplier assignment
  - a quarantined supplier system: contact is refused, and refusing it is not
    a breach of the contact permit
  - the restocking fee, the auditor kept out of the customer role, and the
    back-order policy, whose value no act changes

The verifier is covered by test_ecommerce_kripke.py.
"""
import contextlib
import io
import re
from pathlib import Path

import pytest

import el_api
from el_engine import _find_action, grant_token, token_from_spec
from el_parser import parse, parse_string
from el_reasoner import ultimate_accountability
from el_runtime import Runtime

SCENARIO = Path(__file__).resolve().parent.parent / "scenarios/ecommerce/ecommerce_scenario.el"

# The tokens that the specification's commitments, delegations and
# authorizations give to their holders. Runtime.build_from_spec() does not
# resolve those chains, so they are granted here.
GRANTS = [
    ("deliveryBurden", "ShippingSubsystem"),
    ("paymentBurden", "BuyerFirm"),
    ("marketAnalysisBurden", "MarketAnalysisSubsystem"),
    ("orderPermit", "BuyerSystem"),
    ("examineRecordPermit", "AuditorLee"),
    ("salaryRecordPermit", "SalaryAdministrator"),
    ("salaryRecordPermit", "AuditorLee"),
    ("salaryRecordPermit", "ManagerPat"),
    ("testDisplayPermit", "DatabaseAdminProgram"),
    ("outsideContactPermit", "PurchasingSubsystem"),
    ("feePermit", "ESystem"),
    ("cancelContractPermit", "ESystem"),
    ("backOrderPolicyPermit", "FulfilmentExecutive"),
    ("breachDeclarationPermit", "ManagerPat"),
    ("creditRulePermit", "CreditHistorySubsystem"),
]

# Deadlines in one-minute steps.
SAME_DAY_STEPS = 480        # "8 hours"
DELIVERY_STEPS = 7200       # "5 days"

ACCEPTED = {"the order was accepted before 4 PM": True,
            "all ordered widgets are in stock": True}
CANCELLED_LATE = {"cancelled within 24 hours of the scheduled shipping": True}
BOTH_ADJUSTED = {"the inventory is adjusted": True,
                 "the outstanding orders are adjusted": True}

EXPECTED_WARNINGS = (
    ("[W-instances-not-modelled]", "'customerRole'"),
    ("[W-burden-not-modelled]", "'sameDayShipmentBurden'"),
    ("[W-burden-not-modelled]", "'replenishBurden'"),
    ("[W-burden-not-modelled]", "'adjustInventoryBurden'"),
    ("[W-burden-not-modelled]", "'adjustOrdersBurden'"),
    ("[W-burden-not-modelled]", "'restockingFeeBurden'"),
    ("[W-fill-not-modelled]", "'widgetSupplierRole'"),
)


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


@pytest.fixture(scope="module")
def spec():
    result = _quiet(parse, str(SCENARIO), validate=True)
    assert result.ok, result.errors
    return result.model


def _variant(*swaps):
    """The scenario with each (old, new) replaced, parsed unvalidated."""
    text = SCENARIO.read_text(encoding="utf-8")
    for old, new in swaps:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    result = _quiet(parse_string, text, validate=False)
    assert result.model is not None, result.errors
    return result.model


def _runtime(spec):
    """Every actor enrolled and every token granted."""
    state = _quiet(Runtime.build_from_spec, spec).current_state()
    for token, holder in GRANTS:
        state = grant_token(state, token_from_spec(spec, token, holder, 0))
    return Runtime(state, spec)


@pytest.fixture
def rt(spec):
    return _runtime(spec)


def _state(rt, token, holder):
    """The state of the holder's one instance of the token, or None."""
    states = [t.state for t in rt.current_state().tokens
              if t.token_name == token and t.holder == holder]
    assert len(states) <= 1
    return states[0] if states else None


def _fillers(rt, role):
    return [a.actor_name for a in rt.current_state().actors if a.role_name == role]


def _ok(rt, action, actor, facts=None):
    record = rt.advance(action, actor, facts)
    assert record.outcome == "ok", record.reason
    return record


def _refused(rt, action, actor, facts=None):
    record = rt.advance(action, actor, facts)
    assert record.outcome == "blocked", record
    return record


def test_parses_and_validates_with_the_expected_warnings():
    result = _quiet(parse, str(SCENARIO), validate=True)
    assert result.ok, result.errors
    assert len(result.warnings) == len(EXPECTED_WARNINGS)
    for warning, (tag, name) in zip(result.warnings, EXPECTED_WARNINGS):
        assert warning.startswith(tag) and name in warning, warning


# ── The order line ───────────────────────────────────────────────────────────

def test_order_deliver_pay(rt):
    assert _state(rt, "deliveryBurden", "ShippingSubsystem") == "pending"
    _ok(rt, "placeOrder", "BuyerSystem")
    assert _state(rt, "deliveryBurden", "ShippingSubsystem") == "active"
    assert _state(rt, "paymentBurden", "BuyerFirm") == "pending"

    delivered = _ok(rt, "deliverWidgets", "ShippingSubsystem")
    assert delivered.discharged == ("deliveryBurden",)
    assert _state(rt, "paymentBurden", "BuyerFirm") == "active"

    paid = _ok(rt, "payForOrder", "BuyerFirm")
    assert paid.discharged == ("paymentBurden",)
    assert [r.actor_name for r in rt.history()[1:]] == [
        "BuyerSystem", "ShippingSubsystem", "BuyerFirm"]


def test_the_firm_owes_nothing_before_delivery(rt):
    _ok(rt, "placeOrder", "BuyerSystem")
    assert _ok(rt, "payForOrder", "BuyerFirm").discharged == ()
    assert _state(rt, "paymentBurden", "BuyerFirm") == "pending"


@pytest.mark.parametrize("actor", ["BuyerFirm", "ManagerPat", "ESystem"])
def test_only_the_firms_system_orders(rt, actor):
    assert "does not fill role 'orderingAgentRole'" in _refused(rt, "placeOrder", actor).reason


def test_every_action_is_visible_to_the_engine(spec):
    """An action the engine does not see is accepted from anyone and does
    nothing; one declared in a domain's role is such an action."""
    text = SCENARIO.read_text(encoding="utf-8")
    declared = re.findall(r"^\s+action (\w+) \{", text, flags=re.MULTILINE)
    assert "quarantineSupplierSystem" in declared and len(declared) == len(set(declared))
    assert [name for name in declared if _find_action(spec, name)[0] is None] == []


def test_a_late_delivery_is_found_and_answered(rt):
    _ok(rt, "placeOrder", "BuyerSystem")
    rt.advance_clock(DELIVERY_STEPS + 1)
    assert rt.check_live_violations().violations == ("deliveryBurden",)
    assert rt.fire_violation_responses().fired_responses == ("lateDelivery",)
    assert _state(rt, "lateDeliveryReviewBurden", "ManagerPat") == "active"
    assert _ok(rt, "reviewLateDelivery", "ManagerPat").discharged == ("lateDeliveryReviewBurden",)


# ── Principal and agent ──────────────────────────────────────────────────────

def test_a_revoked_authority_refuses_the_next_order_and_records_it(rt):
    _ok(rt, "placeOrder", "BuyerSystem")
    revoked = rt.revoke_authorization("orderingAuthority")
    assert (revoked.outcome, revoked.actor_name) == ("ok", "BuyerFirm")
    assert _state(rt, "orderPermit", "BuyerSystem") == "superseded"
    assert _state(rt, "orderingEmbargo", "BuyerSystem") == "active"

    refused = _refused(rt, "placeOrder", "BuyerSystem")
    assert rt.history()[-1] is refused
    assert refused.actor_name == "BuyerSystem"
    assert refused.blocked_by.token_name == "orderingEmbargo"
    (violation,) = refused.violation_records
    assert (violation.rule, violation.violator, violation.behaviour, violation.source) == (
        "orderingEmbargo", "BuyerSystem", "placeOrder", "refused_attempt")


def test_revoking_does_not_undo_an_order_already_placed(rt):
    _ok(rt, "placeOrder", "BuyerSystem")
    rt.revoke_authorization("orderingAuthority")
    _ok(rt, "deliverWidgets", "ShippingSubsystem")
    assert _state(rt, "paymentBurden", "BuyerFirm") == "active"


@pytest.mark.parametrize("obligation, party, commitment, path", [
    ("Pay for the order on timely delivery", "BuyerFirm", "paymentCommitment", []),
    ("Deliver the ordered widgets", "ECom", "deliveryCommitment",
     ["ESystem", "ShippingSubsystem"]),
    ("Analyse the market for the price selector", "ECom", "pricingCommitment",
     ["PriceSelector", "MarketAnalysisSubsystem"]),
])
def test_who_is_accountable(spec, obligation, party, commitment, path):
    (chain,) = ultimate_accountability(spec, obligation)
    assert (chain.root_party, chain.root_commitment) == (party, commitment)
    assert [link.to_obj for link in chain.chain] == path
    assert chain.current_holder == (path[-1] if path else party)


# ── The same-day duty ────────────────────────────────────────────────────────

@pytest.mark.parametrize("missing", sorted(ACCEPTED))
def test_accepting_for_the_same_day_needs_both_reported_facts(rt, missing):
    facts = {k: v for k, v in ACCEPTED.items() if k != missing}
    assert missing in _refused(rt, "acceptOrderBeforeCutoff", "ESystem", facts).reason
    assert _state(rt, "sameDayShipmentBurden", "ShippingSubsystem") is None


def test_a_shipment_scheduled_in_time_is_not_missed(rt):
    _ok(rt, "acceptOrderBeforeCutoff", "ESystem", ACCEPTED)
    rt.advance_clock(SAME_DAY_STEPS - 2)
    assert rt.check_live_violations().outcome == "ok"
    assert _ok(rt, "scheduleShipment", "ShippingSubsystem").discharged == ("sameDayShipmentBurden",)
    rt.advance_clock(SAME_DAY_STEPS)
    assert rt.check_live_violations().outcome == "ok"


def test_a_missed_same_day_shipment_is_found_and_escalated(rt):
    _ok(rt, "acceptOrderBeforeCutoff", "ESystem", ACCEPTED)
    rt.advance_clock(SAME_DAY_STEPS + 1)
    found = rt.check_live_violations()
    assert (found.outcome, found.violations) == ("violation", ("sameDayShipmentBurden",))
    assert rt.fire_violation_responses().fired_responses == ("missedSameDayShipment",)
    assert _state(rt, "missedShipmentReviewBurden", "ManagerPat") == "active"


# ── Receiving goods: two chains and the join ─────────────────────────────────

CHAINS = [("adjustInventory", "InventorySubsystem", "adjustInventoryBurden"),
          ("adjustOutstandingOrders", "PurchasingSubsystem", "adjustOrdersBurden")]


@pytest.mark.parametrize("order", [CHAINS, CHAINS[::-1]], ids=["inventory first", "orders first"])
def test_the_two_chains_run_in_either_order_and_join(rt, order):
    _ok(rt, "receiveGoods", "AdministrationSubsystem")
    for action, actor, burden in order:
        assert _state(rt, burden, actor) == "active"
        assert _ok(rt, action, actor).discharged == (burden,)
    _ok(rt, "completeReceiving", "AdministrationSubsystem", BOTH_ADJUSTED)


def test_the_join_rests_on_reported_facts(rt):
    """The engine does not derive the join from the two duties."""
    _ok(rt, "receiveGoods", "AdministrationSubsystem")
    for action, actor, _ in CHAINS:
        _ok(rt, action, actor)
    _refused(rt, "completeReceiving", "AdministrationSubsystem")
    one = {"the inventory is adjusted": True}
    assert "outstanding orders" in _refused(
        rt, "completeReceiving", "AdministrationSubsystem", one).reason


def test_the_reorder_point_creates_a_replenishment_duty(rt):
    _ok(rt, "reportReorderPoint", "InventorySubsystem")
    assert _ok(rt, "sendSupplierOrder", "PurchasingSubsystem").discharged == ("replenishBurden",)


# ── Assigning a supplier ─────────────────────────────────────────────────────

def test_assigning_a_supplier_fills_the_role(rt):
    assert _fillers(rt, "widgetSupplierRole") == []
    _refused(rt, "offerBid", "WidgetSupplier")
    _ok(rt, "assignWidgetSupplier", "PurchasingAgent")
    assert _fillers(rt, "widgetSupplierRole") == ["WidgetSupplier"]
    _ok(rt, "offerBid", "WidgetSupplier")


def test_an_investigation_stops_the_assignment(rt):
    _ok(rt, "openInvestigation", "AuditorLee")
    refused = _refused(rt, "assignWidgetSupplier", "PurchasingAgent")
    assert refused.blocked_by.token_name == "supplierAssignmentEmbargo"
    assert _fillers(rt, "widgetSupplierRole") == []
    # only the assignment is stopped
    _ok(rt, "agreeJustInTimePurchase", "PurchasingAgent")


# ── Customers, the manager and the auditor ───────────────────────────────────

def test_a_manager_may_also_be_a_customer(rt):
    assert _fillers(rt, "customerRole") == ["BuyerFirm", "ManagerPat"]
    assert _fillers(rt, "managerRole") == ["ManagerPat"]
    _ok(rt, "browseCatalogue", "ManagerPat")


@pytest.mark.parametrize("filler, outcome", [("AuditorLee", "blocked"), ("PurchasingAgent", "ok")])
def test_the_auditor_cannot_be_made_a_customer(filler, outcome):
    """With the customer role empty and the assignment filling it instead."""
    rt = _runtime(_variant(
        ("    BuyerFirm fills customerRole\n", ""),
        ("    ManagerPat fills customerRole\n", ""),
        ("effect fill supplyCommunity.widgetSupplierRole with WidgetSupplier",
         f"effect fill commerceCommunity.customerRole with {filler}")))
    record = rt.advance("assignWidgetSupplier", "PurchasingAgent")
    assert record.outcome == outcome, record.reason
    assert _fillers(rt, "customerRole") == ([filler] if outcome == "ok" else [])
    if outcome == "blocked":
        assert record.reason == ("'AuditorLee' fills 'auditorRole', whose assignment "
                                 "policy excludes 'customerRole'")


# ── The quarantined supplier system ──────────────────────────────────────────

CONTACT = ("contactSupplierSystemA", "PurchasingSubsystem")


def test_a_quarantined_supplier_system_may_not_be_contacted(rt):
    _ok(rt, *CONTACT)
    _refused(rt, "quarantineSupplierSystem", "PurchasingSubsystem")
    _ok(rt, "quarantineSupplierSystem", "SecuritySubsystem")
    assert _refused(rt, *CONTACT).blocked_by.token_name == "zombieContactEmbargo"
    # the permit itself still holds
    assert _state(rt, "outsideContactPermit", "PurchasingSubsystem") == "active"


def test_stopping_contact_under_the_embargo_is_not_a_breach():
    """The scenario gives nobody a declaration for this permit, so the
    variant adds one: it is accepted before the quarantine only."""
    rt = _runtime(_variant((
        "        action reviewMissedShipment {",
        "        action declareContactStopped {\n"
        "            actor: managerRole\n"
        "            requires_permit breachDeclarationPermit\n"
        "            declares_violation_of outsideContactPermit\n"
        "        }\n"
        "        action reviewMissedShipment {")))

    def stopped():
        return rt.declare_breach("outsideContactPermit", "permit", "SecuritySubsystem",
                                 CONTACT[0], "ManagerPat", rt.current_state().tick,
                                 rule_holder=CONTACT[1])

    assert stopped().outcome == "violation"
    _ok(rt, "quarantineSupplierSystem", "SecuritySubsystem")
    record = stopped()
    assert record.outcome == "blocked"
    assert "was justified by embargo 'zombieContactEmbargo'" in record.reason


# ── Declared breaches ────────────────────────────────────────────────────────

def test_an_obstructed_audit_is_declared(rt):
    record = rt.declare_breach("examineRecordPermit", "permit", "SecuritySubsystem",
                               "examineRecord", "ManagerPat", 0, rule_holder="AuditorLee")
    assert record.outcome == "violation", record.reason
    (violation,) = record.violation_records
    assert (violation.violator, violation.rule_holder, violation.declared_by) == (
        "SecuritySubsystem", "AuditorLee", "ManagerPat")


def test_a_salary_disclosure_is_declared(rt):
    record = rt.declare_breach("salaryRecordPermit", "permit_requirement",
                               "DatabaseAdminProgram", "displaySalaryRecord", "ManagerPat", 0)
    assert record.outcome == "violation", record.reason
    assert record.violation_records[0].violator == "DatabaseAdminProgram"


@pytest.mark.parametrize("holder", ["SalaryAdministrator", "AuditorLee"])
def test_a_permitted_party_makes_no_disclosure(rt, holder):
    record = rt.declare_breach("salaryRecordPermit", "permit_requirement", holder,
                               "displaySalaryRecord", "ManagerPat", 0)
    assert record.outcome == "blocked"
    assert "acting under it is not a violation" in record.reason


def test_only_the_manager_declares(rt):
    record = rt.declare_breach("examineRecordPermit", "permit", "SecuritySubsystem",
                               "examineRecord", "AuditorLee", 0, rule_holder="AuditorLee")
    assert record.outcome == "blocked"
    assert "does not fill role 'managerRole'" in record.reason


def test_the_database_program_displays_records_only_in_a_test(rt):
    _refused(rt, "displayTestRecord", "DatabaseAdminProgram")
    _ok(rt, "displayTestRecord", "DatabaseAdminProgram", {"the display is part of a test": True})
    _refused(rt, "displaySalaryRecord", "DatabaseAdminProgram")


# ── The restocking fee and the back-order policy ─────────────────────────────

def test_a_late_cancellation_creates_the_debt(rt):
    _refused(rt, "chargeRestockingFee", "ESystem")
    _ok(rt, "chargeRestockingFee", "ESystem", CANCELLED_LATE)
    assert _state(rt, "restockingFeeBurden", "BuyerFirm") == "active"
    assert _ok(rt, "payRestockingFee", "BuyerFirm").discharged == ("restockingFeeBurden",)


def test_the_automatic_fee_needs_the_overdue_receivables_too(rt):
    _refused(rt, "chargeRestockingFeeAutomatically", "ESystem", CANCELLED_LATE)
    _ok(rt, "chargeRestockingFeeAutomatically", "ESystem",
        {**CANCELLED_LATE, "the customer has receivables more than 60 days late": True})
    assert _state(rt, "restockingFeeBurden", "BuyerFirm") == "active"


def test_setting_the_back_order_policy_does_not_change_its_value(rt):
    assert rt.current_state().policy_value("backOrderPolicy") == "allowForFavoured"
    _ok(rt, "setBackOrderPolicy", "FulfilmentExecutive")
    assert rt.current_state().policy_value("backOrderPolicy") == "allowForFavoured"


# ── API routes ───────────────────────────────────────────────────────────────

@pytest.fixture
def api(spec, monkeypatch):
    """The scenario added to the API's tables for one test; monkeypatch
    restores the tables and the active scenario."""
    for name in ("_runtime", "_active_scenario", "_active_community"):
        monkeypatch.setattr(el_api, name, getattr(el_api, name))
    monkeypatch.setitem(el_api._SCENARIO_BUILDERS, "ecommerce", lambda: _runtime(spec))
    monkeypatch.setitem(el_api._SCENARIO_PATHS, "ecommerce", SCENARIO)
    monkeypatch.setitem(el_api._SCENARIO_DEADLINE_SCALE, "ecommerce", 1)
    monkeypatch.setitem(el_api._SCENARIO_CLOCK, "ecommerce", None)
    monkeypatch.setitem(el_api._COMMUNITY_FOR_SCENARIO, "ecommerce", "commerceCommunity")
    _quiet(el_api.switch_scenario, "ecommerce")
    return el_api


def _available(api, actor):
    return [(a.action, a.reason) for a in api.get_available_actions(actor).available_actions]


def test_api_available_actions(api):
    assert _available(api, "BuyerSystem") == [("placeOrder", "permitted")]
    assert _available(api, "ShippingSubsystem") == []
    api._runtime.advance("placeOrder", "BuyerSystem")
    assert _available(api, "ShippingSubsystem") == [("deliverWidgets", "obligated")]
    api._runtime.revoke_authorization("orderingAuthority")
    assert _available(api, "BuyerSystem") == []


def test_api_does_not_list_actions_whose_permit_names_none(api):
    """examineRecordPermit names no action: the act runs but is not listed."""
    assert _available(api, "AuditorLee") == []
    _ok(api._runtime, "examineRecord", "AuditorLee")


@pytest.mark.parametrize("mode", ["hybrid", "spec"])
def test_api_obligation_status(api, mode):
    status = _quiet(api.get_obligation_status, "deliveryBurden", mode=mode)
    assert status.chain == ["ECom", "ESystem", "ShippingSubsystem"]
    assert (status.holder, status.compelled, status.detectable) == ("ShippingSubsystem", False, True)
    assert status.deadline_scale == 1


def test_api_objective(api):
    commerce = _quiet(api.get_objective_reachable, "commerceCommunity")
    assert (commerce.has_satisfaction_condition, commerce.objective_reachable) == (True, True)
    # nothing has been received, so its two duties do not exist yet
    warehouse = _quiet(api.get_objective_reachable, "warehouseCommunity")
    assert (warehouse.has_satisfaction_condition, warehouse.objective_reachable) == (True, False)


def test_the_scenario_is_not_a_built_in_api_scenario():
    assert "ecommerce" not in el_api._SCENARIO_BUILDERS
    assert el_api._active_scenario != "ecommerce"
