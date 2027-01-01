"""
Layer 3 — a breach stays a breach. discharge_burden() records work only on an
open copy of a burden, one that is active or pending.

- A violated or superseded copy is left as it is. If no copy is open and none is
  discharged, the call is refused: 'blocked', with the reason, no token change and
  no tick.
- If another copy is open, that one is discharged, its holder is the actor, and
  the record has one line more for each violated or superseded copy left alone.
- A repeated report, with one copy already discharged and none open, is still
  'ok' and changes nothing.

So a violation response that has not fired yet still fires, and the FHIR Procedure
and MedicationDispense handlers and routes answer 'blocked'.

The standard defines a violation as a behaviour contrary to that required by a
rule (ISO/IEC 15414:2015, 6.3.8). The token state "violated", the refusal of late
work and the extra effect line are constructs of this language.

The last tests pin a known gap in the verifier (parity row R39): it keeps one state
for each burden name, not one for each holder.
"""
from dataclasses import replace

import pytest

import el_api
from el_kripke import build_kripke_from_runtime
from el_parser import parse_string
from el_runtime import Runtime
from fhir_event_handler import handle_medication_dispense_event, handle_procedure_event

K = 12

# Ann owes the duty, due after 60 minutes. Bob can get a second copy. When the duty
# is violated, the response gives Boss the duty `notice`.
_SPEC = """
enterprise specification LateWork
party Ann {{ holds {duty} }}
party Bob
party Boss
party Judge {{ holds judgePass }}
permit judgePass {{ state: active }}
burden {duty} {{ for_action: "doWork" state: {state} deadline: "60 minutes" discharge_mode: {mode} }}
burden notice {{ for_action: "notify" state: active }}
{top}
violation_response lateNotice {{ on_violation_of: {duty} obligates: Boss response_kind: remediate
                                creates_burden: notice }}
community Office {{
    objective: "The work is done" {satisfaction}
    {join}
    Ann fills worker
    Boss fills boss
    Judge fills judge
    {fills}
    role worker {{ action doWork {{ actor: worker }} }}
    role second {{ action doWork {{ actor: second }} }}
    role boss {{
        action assign {{ actor: boss {assign} }}
        action notify {{ actor: boss }}
        {more}
    }}
    role judge {{ action callLate {{ actor: judge requires_permit judgePass {declares} }} }}
}}
"""

# Boss gives himself `other`; doing it supersedes Ann's `duty`.
_ALTERNATIVE = dict(
    top='burden other { for_action: "doOther" state: active }\n'
        'commitment c1 { by: Ann obligation: "Work" creates_burden: duty }\n'
        'commitment c2 { by: Boss obligation: "Other" creates_burden: other }\n'
        'token_group pool { member: duty member: other }',
    satisfaction="satisfaction: any_discharged(pool)",
    assign="effect create other to boss",
    more="action doOther { actor: boss }")

# The duty is offered; Boss's act offers it again, to Bob.
_OFFER = dict(state="claimable", join="on_join second transfer duty", fills="",
              assign="effect fill second with Bob")

_PROCEDURE = {"id": "event-1", "status": "completed",
              "basedOn": [{"reference": "ServiceRequest/401"}]}
_DISPENSE = {"id": "event-1", "status": "completed",
             "authorizingPrescription": [{"reference": "MedicationRequest/401"}]}
_HANDLERS = [
    pytest.param(handle_procedure_event, _PROCEDURE, id="procedure"),
    pytest.param(handle_medication_dispense_event, _DISPENSE, id="dispense"),
]
_ROUTES = [
    pytest.param("procedure_event", _PROCEDURE, id="procedure"),
    pytest.param("medication_dispense_event", _DISPENSE, id="dispense"),
]
_FHIR_DUTY = "Id401Obligation"


@pytest.fixture
def office(monkeypatch):
    def build(**over):
        parts = dict(duty="duty", state="active", mode="eventual", top="", satisfaction="",
                     join="", fills="Bob fills second", assign="effect create duty to second",
                     more="", declares="")
        parts.update(over)
        result = parse_string(_SPEC.format(**parts), validate=True)
        assert result.ok, result.errors
        rt = Runtime.build_from_spec(result.model)
        monkeypatch.setitem(el_api._SCENARIO_DEADLINE_SCALE, "probe", K)
        monkeypatch.setattr(el_api, "_active_scenario", "probe")
        monkeypatch.setattr(el_api, "_active_community", "Office")
        monkeypatch.setattr(el_api, "_runtime", rt)
        return rt
    return build


@pytest.fixture
def fhir_office(office):
    """The duty under the name the FHIR handlers derive, in the community's objective."""
    def build():
        return office(
            duty=_FHIR_DUTY, assign=f"effect create {_FHIR_DUTY} to second",
            top=f'commitment c1 {{ by: Ann obligation: "Work" creates_burden: {_FHIR_DUTY} }}\n'
                f'token_group all {{ member: {_FHIR_DUTY} }}',
            satisfaction="satisfaction: all_discharged(all)")
    return build


# ── Helpers ──────────────────────────────────────────────────────────────────

def _copies(rt, duty="duty"):
    return {t.holder: t.state for t in rt.current_state().tokens if t.token_name == duty}


def _make_late(rt, minutes=60):
    """Time passes and the sweep records the violation."""
    assert rt.advance_clock(minutes).outcome == "ok"
    assert rt.check_live_violations().violations


def _ann_late_bob_open(rt):
    """Bob gets his copy 30 minutes later, so only Ann's is violated."""
    rt.advance_clock(30)
    assert rt.advance("assign", "Boss").outcome == "ok"
    _make_late(rt, 29)


def _ann_late_bob_offered(rt):
    assert rt.claim("duty", "Ann").outcome == "ok"
    _make_late(rt)
    assert rt.advance("assign", "Boss").outcome == "ok"
    assert _copies(rt) == {"Ann": "violated", "Bob": "claimable"}


def _ann_superseded(rt):
    rt.advance("assign", "Boss")
    assert rt.advance("doOther", "Boss").outcome == "ok"
    assert _copies(rt) == {"Ann": "superseded"}


def _set_copies(rt, *copies):
    """Replace the copies of `duty` by these (holder, state) pairs, in this order."""
    state = rt.current_state()
    first = next(t for t in state.tokens if t.token_name == "duty")
    others = [t for t in state.tokens if t.token_name != "duty"]
    rt._state = state.with_tokens(
        [replace(first, holder=h, state=s) for h, s in copies] + others)


def _assert_refused(rt, call, held):
    """The call is refused, says who holds what, and changes neither a token nor
    the time. The report is kept in the ledger."""
    before, records = rt.current_state(), len(rt._ledger)
    record = call()
    assert (record.outcome, record.actor_name) == ("blocked", "system")
    assert record.reason == f"no open copy of 'duty' to record work on: {held}"
    assert (record.discharged, record.effects, record.token_events) == ((), (), ())
    assert rt.current_state().tokens == before.tokens
    assert rt.current_state().tick == before.tick
    assert len(rt._ledger) == records + 1
    return record


def _status(name="duty"):
    s = el_api.get_obligation_status(name, None, "hybrid")
    return s.compelled, s.detectable, s.status


def _model_state(rt, name="duty"):
    km = build_kripke_from_runtime(rt, horizon=10, deadline_scale=K)
    return km.initial.obligation_dict()[name].name


def _no_effect(holder, state):
    return f"discharge 'duty' had no effect: '{holder}' holds it {state}"


# ── No open copy: refused ────────────────────────────────────────────────────

def test_late_work_on_a_violated_duty_is_refused(office):
    rt = office()
    _make_late(rt)
    record = _assert_refused(rt, lambda: rt.discharge_burden("duty"),
                             "'Ann' holds it violated")
    assert record.action_name == "discharge:duty"
    assert _copies(rt) == {"Ann": "violated"}


def test_a_strict_duty_declared_violated_stays_violated(office):
    rt = office(mode="strict", declares="declares_violation_of duty")
    assert rt.declare_violation("duty", "Judge", at_tick=60).violations == ("duty",)
    _assert_refused(rt, lambda: rt.discharge_burden("duty"), "'Ann' holds it violated")
    assert _copies(rt) == {"Ann": "violated"}


def test_a_superseded_duty_is_refused(office):
    """The alternative was done, so there is no work on this duty to record."""
    rt = office(**_ALTERNATIVE)
    _ann_superseded(rt)
    _assert_refused(rt, lambda: rt.discharge_burden("duty"), "'Ann' holds it superseded")


def test_a_violated_duty_offered_again_is_refused_until_somebody_takes_it(office):
    rt = office(**_OFFER)
    _ann_late_bob_offered(rt)
    _assert_refused(rt, lambda: rt.discharge_burden("duty"),
                    "'Ann' holds it violated and 'Bob' holds it claimable")
    assert rt.claim("duty", "Bob").outcome == "ok"
    record = rt.discharge_burden("duty")
    assert (record.outcome, record.actor_name) == ("ok", "Bob")
    assert _copies(rt) == {"Ann": "violated", "Bob": "discharged"}


@pytest.mark.parametrize("states, held", [
    (("violated", "violated"), "'Ann' holds it violated and 'Bob' holds it violated"),
    (("violated", "superseded"), "'Ann' holds it violated and 'Bob' holds it superseded"),
    (("lapsed", "violated"), "'Ann' holds it lapsed and 'Bob' holds it violated"),
    (("claimable", "superseded"), "'Ann' holds it claimable and 'Bob' holds it superseded"),
])
def test_every_mix_with_no_open_copy_is_refused_naming_each_holder(office, states, held):
    rt = office()
    _set_copies(rt, ("Ann", states[0]), ("Bob", states[1]))
    _assert_refused(rt, lambda: rt.discharge_burden("duty"), held)


def test_a_refused_report_is_in_the_ledger_but_not_in_the_accountability_chain(office):
    rt = office()
    _make_late(rt)
    record = rt.discharge_burden("duty")
    assert record.outcome == "blocked"
    assert rt._ledger[-1] == record
    assert record not in rt.accountability_chain("duty")


# ── An open copy beside a closed one: only the open copy is discharged ───────

def test_only_the_open_copy_is_discharged_and_its_holder_is_the_actor(office):
    rt = office()
    _ann_late_bob_open(rt)
    tick = rt.current_state().tick
    record = rt.discharge_burden("duty")
    assert (record.outcome, record.actor_name) == ("ok", "Bob")
    assert record.discharged == ("duty",)
    assert record.effects == ("discharged burden 'duty' (holder(s): Bob)",
                              _no_effect("Ann", "violated"))
    assert [(e.holder, e.from_state, e.to_state, e.cause, e.by)
            for e in record.token_events] == [
        ("Bob", "active", "discharged", "discharge_call", "Bob")]
    assert _copies(rt) == {"Ann": "violated", "Bob": "discharged"}
    assert rt.current_state().tick == tick + 1
    assert record in rt.accountability_chain("duty")


@pytest.mark.parametrize("closed", ["violated", "superseded"])
@pytest.mark.parametrize("open_state", ["active", "pending"])
@pytest.mark.parametrize("closed_first", [True, False])
def test_the_closed_copy_gets_a_line_in_any_order(office, closed, open_state, closed_first):
    rt = office()
    copies = [("Ann", closed), ("Bob", open_state)]
    _set_copies(rt, *(copies if closed_first else copies[::-1]))
    record = rt.discharge_burden("duty")
    assert (record.outcome, record.actor_name) == ("ok", "Bob")
    assert record.effects == ("discharged burden 'duty' (holder(s): Bob)",
                              _no_effect("Ann", closed))
    assert _copies(rt) == {"Ann": closed, "Bob": "discharged"}


# ── A repeated report ────────────────────────────────────────────────────────

def test_a_repeated_report_beside_a_violated_copy_is_ok_and_silent(office):
    rt = office()
    _ann_late_bob_open(rt)
    assert rt.advance("doWork", "Bob").discharged == ("duty",)
    tick = rt.current_state().tick
    record = rt.discharge_burden("duty")
    assert (record.outcome, record.actor_name) == ("ok", "Bob")
    assert (record.discharged, record.effects, record.token_events) == ((), (), ())
    assert _copies(rt) == {"Ann": "violated", "Bob": "discharged"}
    assert rt.current_state().tick == tick + 1


# ── The violation response still fires, once ─────────────────────────────────

def _only_ann_late(rt):
    _make_late(rt)


def _ann_late_bob_took_the_offer(rt):
    _ann_late_bob_offered(rt)
    assert rt.claim("duty", "Bob").outcome == "ok"


@pytest.mark.parametrize("over, prepare", [
    pytest.param({}, _only_ann_late, id="only-copy-violated"),
    pytest.param({}, _ann_late_bob_open, id="second-copy-open"),
    pytest.param(_OFFER, _ann_late_bob_offered, id="offered-again"),
    pytest.param(_OFFER, _ann_late_bob_took_the_offer, id="offer-taken"),
])
def test_the_response_to_the_breach_still_fires_once(office, over, prepare):
    rt = office(**over)
    prepare(rt)
    rt.discharge_burden("duty")
    assert rt.fire_violation_responses().fired_responses == ("lateNotice",)
    assert _copies(rt, "notice") == {"Boss": "active"}
    rt.discharge_burden("duty")
    assert rt.fire_violation_responses().fired_responses == ()
    assert _copies(rt, "notice") == {"Boss": "active"}


def test_a_response_that_has_fired_is_not_undone(office):
    rt = office()
    _make_late(rt)
    rt.fire_violation_responses()
    _assert_refused(rt, lambda: rt.discharge_burden("duty"), "'Ann' holds it violated")
    assert _copies(rt, "notice") == {"Boss": "active"}


# ── The status route and the FHIR handlers ───────────────────────────────────

def test_the_status_answer_is_the_same_before_and_after_a_refused_call(office):
    rt = office()
    _make_late(rt)
    before = _status()
    assert before == (False, False, None)
    rt.discharge_burden("duty")
    assert _status() == before
    assert _model_state(rt) == "VIOLATED"


def test_the_status_answer_for_a_superseded_duty_is_the_same_after_the_call(office):
    rt = office(**_ALTERNATIVE)
    _ann_superseded(rt)
    before = _status()
    assert before == (False, None, "superseded or lapsed duty: not modelled")
    rt.discharge_burden("duty")
    assert _status() == before


@pytest.mark.parametrize("handler, event", _HANDLERS)
def test_fhir_handler_answers_blocked_for_a_violated_duty(fhir_office, handler, event):
    rt = fhir_office()
    _make_late(rt)
    result = handler(event, rt)
    assert (result.action_taken, result.burden_name) == ("blocked", _FHIR_DUTY)
    assert result.transition.outcome == "blocked"
    assert (f"no open copy of '{_FHIR_DUTY}' to record work on: 'Ann' holds it violated"
            in result.message)
    assert _copies(rt, _FHIR_DUTY) == {"Ann": "violated"}


@pytest.mark.parametrize("handler, event", _HANDLERS)
def test_fhir_handler_names_the_violated_copy_it_left_alone(fhir_office, handler, event):
    rt = fhir_office()
    _ann_late_bob_open(rt)
    result = handler(event, rt)
    assert result.action_taken == "discharged"
    assert f"discharge '{_FHIR_DUTY}' had no effect: 'Ann' holds it violated" in result.message
    assert _copies(rt, _FHIR_DUTY) == {"Ann": "violated", "Bob": "discharged"}


@pytest.mark.parametrize("route, event", _ROUTES)
def test_fhir_route_answers_blocked_and_the_score_does_not_move(fhir_office, route, event):
    rt = fhir_office()
    _make_late(rt)
    score = el_api.get_objective_score("Office").objective_score
    response = getattr(el_api, route)(event)
    assert (response.action_taken, response.outcome) == ("blocked", "blocked")
    assert response.effects == []
    assert response.updated_world["obligations"][_FHIR_DUTY] == "VIOLATED"
    assert response.new_objective_score == score
    assert el_api.get_objective_score("Office").objective_score == score
    assert response.objective_reachable is False


# ── Controls: what does not change ───────────────────────────────────────────

@pytest.mark.parametrize("state", ["active", "pending"])
def test_an_open_duty_is_still_discharged(office, state):
    rt = office(state=state)
    record = rt.discharge_burden("duty")
    assert (record.outcome, record.actor_name) == ("ok", "Ann")
    assert record.discharged == ("duty",)
    assert record.effects == ("discharged burden 'duty' (holder(s): Ann)",)
    assert _copies(rt) == {"Ann": "discharged"}


def test_a_strict_freeze_still_ends(office):
    rt = office(mode="strict")
    assert rt.advance_clock(1).outcome == "blocked"
    assert rt.discharge_burden("duty").outcome == "ok"
    assert rt.advance_clock(1).outcome == "ok"


def test_only_offers_keep_their_own_refusal(office):
    rt = office(state="claimable")
    record = rt.discharge_burden("duty")
    assert record.outcome == "blocked"
    assert record.reason == ("nobody has taken 'duty', so there is no work to record: "
                             "'Ann' holds it claimable")


# ── Known gap in the verifier (parity row R39) ───────────────────────────────

@pytest.mark.parametrize("copies, model, answer", [
    pytest.param((("Ann", "violated"), ("Bob", "active")), "PENDING", (False, True, None),
                 id="open-copy-last"),
    pytest.param((("Bob", "active"), ("Ann", "violated")), "VIOLATED", (False, False, None),
                 id="violated-copy-last"),
])
def test_known_gap_the_model_reads_the_last_copy_of_a_duty(office, copies, model, answer):
    """The same two copies, in another order, give another answer."""
    rt = office()
    _ann_late_bob_open(rt)
    _set_copies(rt, *copies)
    assert _model_state(rt) == model
    assert _status() == answer


def test_known_gap_the_model_reads_a_breach_as_discharged_once_another_copy_is(office):
    """Ann is late and Bob does the work on his own copy. The engine keeps Ann's
    breach and fires the response; the model reads the duty as discharged."""
    rt = office()
    _ann_late_bob_open(rt)
    assert rt.advance("doWork", "Bob").discharged == ("duty",)
    assert _copies(rt) == {"Ann": "violated", "Bob": "discharged"}
    assert _model_state(rt) == "DISCHARGED"
    assert _model_state(rt, "notice") == "WAITING"
    assert _status() == (True, True, None)
    assert rt.fire_violation_responses().fired_responses == ("lateNotice",)
