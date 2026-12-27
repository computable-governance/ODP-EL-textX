"""
Layer 3 — `effect transfer` leaves a finished burden with its holder
(2.6.0-5). Only an active, pending or claimable burden moves; a discharged,
superseded, violated or lapsed one stays, the act succeeds, and an effect
line says why. Before, a violated burden moved too, and its violation
response fired a second time, against the receiver.
"""
from dataclasses import replace

import pytest

from el_engine import grant_token, token_from_spec
from el_kripke import build_kripke_from_runtime
from el_parser import parse_string
from el_runtime import Runtime

_SPEC = """
enterprise specification TransferFinished
party Boss
party Giver { holds job holds twin }
party Taker
permit pass { for_action: "takeWork" state: active }
embargo barred { for_action: "takeWork" state: pending }
burden job { for_action: "doJob" state: active deadline: "30 minutes" }
burden twin { for_action: "doTwin" state: active }
burden answerDuty { for_action: "answer" state: active }
commitment c1 { by: Giver obligation: "Do the job" creates_burden: job }
commitment c2 { by: Giver obligation: "Do the twin" creates_burden: twin }
token_group either { member: job member: twin }
authorization takerPass { authority: Boss to_agent: Taker grants_permit: pass revocable: true
    on_revocation: activate barred }
violation_response late {
    on_violation_of: job
    obligates: Boss
    response_kind: terminate
    creates_burden: answerDuty
    escalate_to: Boss
}
community C {
    objective: "The job is done" satisfaction: any_discharged(either)
    Boss fills boss
    Giver fills giver
    Taker fills taker
    role boss { action handOver { actor: boss effect transfer job from giver to taker }
                action answer { actor: boss } }
    role giver { action doJob { actor: giver } action doTwin { actor: giver }
                 action finishAndHandOver { actor: giver effect destroy job
                                            effect transfer job from giver to taker } }
    role taker { action takeWork { actor: taker requires_permit pass } }
}
"""


def _runtime(job_state="active"):
    result = parse_string(_SPEC, validate=True)
    assert result.ok, result.errors
    state = Runtime.build_from_spec(result.model).current_state()
    state = grant_token(state, token_from_spec(result.model, "pass", "Taker", 0))
    return Runtime(state.with_tokens([
        replace(t, state=job_state) if t.token_name == "job" else t for t in state.tokens
    ]), result.model)


def _held(rt, name):
    return [(t.holder, t.state) for t in rt.current_state().tokens if t.token_name == name]


@pytest.mark.parametrize("state", ["discharged", "superseded", "violated", "lapsed"])
def test_a_finished_burden_stays_with_its_holder(state):
    rt = _runtime(state)
    tick = rt.current_state().tick
    record = rt.advance("handOver", "Boss")
    assert record.outcome == "ok"
    assert record.effects == (f"transfer 'job' had no effect: 'Giver' holds it {state}",)
    assert record.token_events == ()
    assert _held(rt, "job") == [("Giver", state)]
    assert rt.current_state().tick == tick + 1


@pytest.mark.parametrize("state", ["active", "pending", "claimable"])
def test_a_live_burden_still_moves(state):
    rt = _runtime(state)
    record = rt.advance("handOver", "Boss")
    assert record.effects == ("transferred 'job' from 'Giver' to ['Taker']",)
    assert _held(rt, "job") == [("Taker", state)]


@pytest.mark.parametrize("action, state", [("doJob", "discharged"), ("doTwin", "superseded")])
def test_a_burden_finished_by_an_act_is_not_moved_afterwards(action, state):
    rt = _runtime()
    rt.advance(action, "Giver")
    rt.advance("handOver", "Boss")
    assert _held(rt, "job") == [("Giver", state)]


def test_a_burden_the_same_act_discharges_is_not_moved():
    rt = _runtime()
    record = rt.advance("finishAndHandOver", "Giver")
    assert "job" in record.discharged
    assert _held(rt, "job") == [("Giver", "discharged")]


def test_a_violation_response_does_not_fire_again_against_the_receiver():
    rt = _runtime()
    rt.advance_clock(30)
    rt.check_live_violations()
    assert _held(rt, "job") == [("Giver", "violated")]
    assert rt.fire_violation_responses().fired_responses
    rt.advance("handOver", "Boss")
    assert rt.fire_violation_responses().fired_responses == ()
    assert _held(rt, "pass") == [("Taker", "active")]


def test_permits_still_move_in_any_state():
    """Only burdens are checked."""
    result = parse_string(_SPEC.replace("effect transfer job from giver to taker }\n",
                                        "effect transfer pass from taker to giver }\n"),
                          validate=True)
    assert result.ok, result.errors
    state = Runtime.build_from_spec(result.model).current_state()
    pass_ = replace(token_from_spec(result.model, "pass", "Taker", 0), state="superseded")
    rt = Runtime(grant_token(state, pass_), result.model)
    rt.advance("handOver", "Boss")
    assert _held(rt, "pass") == [("Giver", "superseded")]


@pytest.mark.parametrize("state", ["discharged", "violated"])
def test_the_hybrid_model_moves_the_holder_but_the_burden_stays_finished(state):
    """Rule T9 does not read the burden's state, so the model still reassigns
    the holder; no world gives the burden another state (parity row R35)."""
    km = build_kripke_from_runtime(_runtime(state), horizon=5)
    moved = [w for w in km.edges[km.initial]
             if km.labels[(km.initial, w)].startswith("transfer:job")]
    assert moved and all(w.get_holder_override("job") == "Taker" for w in moved)
    assert {w.get_obligation("job").name for w in km.worlds} == {state.upper()}
