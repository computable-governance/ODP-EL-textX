"""
Runtime.claim()/Runtime.decline() verification (DN_005 §3 Option C).

toolchain/el_engine.py's claim() takes the burden and performs nothing: it
makes the token changes of advance()'s claim step, by the same code, and
the burden's action takes a later advance(). decline() records the decline
and performs nothing: it changes no token, and leaves the offer open.

The first tests reuse the scenario file and seeded-state helper pattern of
tests/test_erequesting_claiming_scenario.py, but call Runtime.claim() and
Runtime.decline() directly instead of advance() with a pre-declared spec
Evaluation. The rest use a small specification of their own, whose offered
action has every kind of consequence, to show that neither causes any.
"""
from dataclasses import replace

import pytest

from el_engine import (
    LiveEvaluation, TokenInstance, advance, enroll, grant_token, initial_state, token_from_spec,
)
from el_parser import parse, parse_string
from el_runtime import Runtime

SCENARIO = "scenarios/erequesting_claiming/erequesting_claiming_scenario.el"


def _spec():
    result = parse(SCENARIO, validate=True)
    assert result.ok, result.errors
    return result.model


def _seeded_state():
    state = initial_state()
    state = enroll(state, "DiagnosticProviderA", role_name="eligibleProviderA")
    state = enroll(state, "DiagnosticProviderB", role_name="eligibleProviderB")
    state = grant_token(state, TokenInstance(
        token_name="providerAClaimBurden", kind="burden", holder="DiagnosticProviderA",
        state="claimable", discharge_mode="eventual", priority="high",
        granted_at_tick=0, deadline="4 hours from referral delegation",
        for_action="claimReferralA",
    ))
    state = grant_token(state, TokenInstance(
        token_name="providerBClaimBurden", kind="burden", holder="DiagnosticProviderB",
        state="claimable", discharge_mode="eventual", priority="high",
        granted_at_tick=0, deadline="4 hours from referral delegation",
        for_action="claimReferralB",
    ))
    return state


def _runtime():
    return Runtime(_seeded_state(), _spec())


def test_runtime_claim_activates_holder_and_lapses_sibling():
    runtime = _runtime()
    record = runtime.claim("providerAClaimBurden", "DiagnosticProviderA")

    assert record.outcome == "ok"
    by_name = {t.token_name: t for t in runtime.current_state().tokens}
    assert by_name["providerAClaimBurden"].state == "active"
    assert by_name["providerBClaimBurden"].state == "lapsed"
    assert record.effects == (
        "claimed burden 'providerAClaimBurden'",
        "lapsed burden 'providerBClaimBurden' held by 'DiagnosticProviderB' "
        "(sibling 'providerAClaimBurden' claimed, group 'referralClaimGroup')",
    )


def test_runtime_decline_is_a_no_op():
    """A decline leaves both offers claimable; its record says only that
    the burden was declined."""
    runtime = _runtime()
    record = runtime.decline("providerBClaimBurden", "DiagnosticProviderB")

    assert record.outcome == "ok"
    assert record.effects == ("declined burden 'providerBClaimBurden'",)
    by_name = {t.token_name: t for t in runtime.current_state().tokens}
    assert by_name["providerAClaimBurden"].state == "claimable"
    assert by_name["providerBClaimBurden"].state == "claimable"


def test_runtime_claim_unknown_token_raises_keyerror():
    runtime = _runtime()
    try:
        runtime.claim("noSuchBurden", "DiagnosticProviderA")
        assert False, "expected KeyError"
    except KeyError:
        pass


def test_runtime_claim_when_not_claimable_returns_blocked():
    runtime = _runtime()
    # First claim succeeds, transitioning the token out of 'claimable'.
    first = runtime.claim("providerAClaimBurden", "DiagnosticProviderA")
    assert first.outcome == "ok"

    # Second claim on the same, now-active token finds nothing 'claimable'.
    second = runtime.claim("providerAClaimBurden", "DiagnosticProviderA")
    assert second.outcome == "blocked"
    assert second.reason is not None


def test_runtime_decline_then_claim_still_works():
    """Declining first must not block a subsequent claim() on the same
    token."""
    runtime = _runtime()
    declined = runtime.decline("providerBClaimBurden", "DiagnosticProviderB")
    assert declined.outcome == "ok"
    assert declined.effects == ("declined burden 'providerBClaimBurden'",)

    by_name = {t.token_name: t for t in runtime.current_state().tokens}
    assert by_name["providerBClaimBurden"].state == "claimable"

    claimed = runtime.claim("providerBClaimBurden", "DiagnosticProviderB")
    assert claimed.outcome == "ok"
    by_name = {t.token_name: t for t in runtime.current_state().tokens}
    assert by_name["providerBClaimBurden"].state == "active"
    assert by_name["providerAClaimBurden"].state == "lapsed"


# ── A decline performs nothing ───────────────────────────────────────────────

_WORK = """
enterprise specification DeclineProbe
party Worker
party Helper
burden offerB { for_action: "doWork" state: claimable }
burden sameActionB { for_action: "doWork" state: active }
burden createdB { for_action: "later" state: active }
burden waitingB { for_action: "followUp" state: pending triggered_by: workDone }
burden eventB { for_action: "report" state: active discharged_by: workDone }
burden strictB { for_action: "urgent" state: active discharge_mode: strict }
permit workP { for_action: "doWork" state: active }
community C {
    objective: "offer work that may be declined"
    event workDone
    Worker fills workerRole
    role workerRole {
        action doWork {
            actor: workerRole
            requires_permit workP
            precondition: "ready"
            emits: workDone
            effect create createdB to workerRole
            effect fill helperRole with Helper
        }
        action urgent { actor: workerRole }
    }
    role helperRole { action help { actor: helperRole } }
}
"""

_HELD = ("offerB", "sameActionB", "waitingB", "eventB", "workP")


def _work_runtime(*tokens, body=_WORK):
    result = parse_string(body, validate=False)
    assert result.ok, result.errors
    state = enroll(initial_state(result.model), "Worker", role_name="workerRole")
    for name in tokens:
        state = grant_token(state, token_from_spec(result.model, name, "Worker", 0))
    return Runtime(state, result.model)


def _states(runtime):
    return {t.token_name: t.state for t in runtime.current_state().tokens}


def test_decline_performs_none_of_the_actions_consequences():
    declined, performed = _work_runtime(*_HELD), _work_runtime(*_HELD)
    before = declined.current_state()

    record = declined.decline("offerB", "Worker")
    after = declined.current_state()
    assert record.outcome == "ok"
    assert record.discharged == () and record.violations == () and record.token_events == ()
    assert after.tokens == before.tokens    # nothing created, discharged or activated
    assert after.actors == before.actors    # no role filled

    # The same action does have all these consequences when it is performed.
    assert performed.claim("offerB", "Worker").outcome == "ok"
    assert performed.advance("doWork", "Worker", {"ready": True}).outcome == "ok"
    states = _states(performed)
    assert states["createdB"] == "active"
    assert states["waitingB"] == "active"
    assert states["sameActionB"] == "discharged" and states["eventB"] == "discharged"
    assert performed.current_state().actors != before.actors


def test_decline_needs_no_permit_or_precondition():
    runtime = _work_runtime("offerB")
    assert runtime.advance("doWork", "Worker", {"ready": True}).reason == (
        "required permit 'workP' not held by actor")
    assert "ready" in runtime.advance("doWork", "Worker").reason
    record = runtime.decline("offerB", "Worker")
    assert (record.outcome, record.reason) == ("ok", None)


def test_decline_record_and_tick():
    runtime = _work_runtime("offerB")
    runtime.advance_clock(3)
    record = runtime.decline("offerB", "Worker")
    assert record.action_name == "decline:offerB"
    assert record.actor_name == "Worker"
    assert record.effects == ("declined burden 'offerB'",)
    assert record.tick == 3
    assert runtime.current_state().tick == 4
    assert runtime.history()[-1] is record


def test_decline_twice_then_claim_still_works():
    body = _WORK.replace('            precondition: "ready"\n', "")
    runtime = _work_runtime("offerB", "workP", body=body)
    for _ in range(2):
        assert runtime.decline("offerB", "Worker").outcome == "ok"
        assert _states(runtime)["offerB"] == "claimable"
    assert runtime.claim("offerB", "Worker").outcome == "ok"
    assert _states(runtime)["offerB"] == "active"


def test_decline_is_refused_while_a_strict_burden_stops_time():
    runtime = _work_runtime("offerB", "strictB")
    before = runtime.current_state()
    record = runtime.decline("offerB", "Worker")
    assert record.outcome == "blocked"
    assert "strictB" in record.reason
    assert record.reason.endswith("before this action can proceed")
    assert record.action_name == "doWork"
    assert record.effects == ()
    assert runtime.current_state() == before
    assert runtime.advance_clock(1).outcome == "blocked"    # the same rule

    assert runtime.advance("urgent", "Worker").discharged == ("strictB",)
    assert runtime.decline("offerB", "Worker").outcome == "ok"


def test_decline_unknown_token_or_no_claimable_copy():
    runtime = _work_runtime("sameActionB")
    with pytest.raises(KeyError):
        runtime.decline("noSuchBurden", "Worker")
    before = runtime.current_state()
    record = runtime.decline("offerB", "Worker")
    assert (record.outcome, record.action_name) == ("blocked", "decline:offerB")
    assert record.reason == "no claimable 'offerB' token held by 'Worker'"
    assert runtime.current_state() == before


# ── A claim takes the burden and performs nothing ────────────────────────────

def test_claim_performs_none_of_the_actions_consequences():
    runtime = _work_runtime(*_HELD)
    runtime.advance_clock(3)
    before = runtime.current_state()

    record = runtime.claim("offerB", "Worker")
    after = runtime.current_state()
    assert record.outcome == "ok"
    assert record.action_name == "claim:offerB"
    assert record.effects == ("claimed burden 'offerB'",)
    assert record.discharged == () and record.violations == ()
    assert [(e.event, e.token_name, e.from_state, e.by, e.cause, e.cause_ref)
            for e in record.token_events] == [
        ("active", "offerB", "claimable", "Worker", "action", "claim:offerB")]
    assert (record.tick, after.tick) == (3, 4)

    # Only the claimed burden changed: nothing created, discharged or activated.
    assert _states(runtime) == {
        "offerB": "active", "sameActionB": "active", "waitingB": "pending",
        "eventB": "active", "workP": "active"}
    assert after.tokens[1:] == before.tokens[1:]
    assert after.actors == before.actors    # no role filled


def test_performing_the_action_after_a_claim_discharges_the_burden():
    runtime = _work_runtime(*_HELD)
    runtime.claim("offerB", "Worker")
    record = runtime.advance("doWork", "Worker", {"ready": True})
    assert record.outcome == "ok"
    assert set(record.discharged) == {"offerB", "sameActionB", "eventB"}
    assert _states(runtime) == {
        "offerB": "discharged", "sameActionB": "discharged", "eventB": "discharged",
        "waitingB": "active", "createdB": "active", "workP": "active"}
    assert ("Helper", "helperRole") in {
        (a.actor_name, a.role_name) for a in runtime.current_state().actors}


def test_claim_without_the_permit_is_ok_and_the_performance_is_refused():
    runtime = _work_runtime("offerB")
    record = runtime.claim("offerB", "Worker")    # no permit, and no fact reported
    assert (record.outcome, record.reason) == ("ok", None)
    assert _states(runtime) == {"offerB": "active"}

    assert "ready" in runtime.advance("doWork", "Worker").reason
    refused = runtime.advance("doWork", "Worker", {"ready": True})
    assert refused.outcome == "blocked"
    assert refused.reason == "required permit 'workP' not held by actor"
    assert _states(runtime) == {"offerB": "active"}


@pytest.mark.parametrize("role, enrolled, reason", [
    ("helperRole", True, "actor 'Helper' does not fill role 'workerRole', "
                         "which declares action 'doWork'"),
    (None, False, "actor 'Helper' is not enrolled"),
])
def test_claim_without_the_role_or_enrolment_is_refused(role, enrolled, reason):
    spec = parse_string(_WORK, validate=False).model
    state = initial_state(spec)
    if enrolled:
        state = enroll(state, "Helper", role_name=role)
    runtime = Runtime(grant_token(state, token_from_spec(spec, "offerB", "Helper", 0)), spec)
    before = runtime.current_state()
    record = runtime.claim("offerB", "Helper")
    assert (record.outcome, record.reason, record.action_name) == ("blocked", reason, "doWork")
    assert runtime.current_state() == before


def test_claim_is_refused_while_a_strict_burden_stops_time():
    # sameActionB is no way through: a claim discharges nothing.
    runtime = _work_runtime("offerB", "sameActionB", "strictB")
    before = runtime.current_state()
    record = runtime.claim("offerB", "Worker")
    assert record.outcome == "blocked"
    assert "strictB" in record.reason
    assert record.reason.endswith("before this action can proceed")
    assert record.action_name == "doWork"
    assert record.effects == ()
    assert runtime.current_state() == before

    assert runtime.advance("urgent", "Worker").discharged == ("strictB",)
    assert runtime.claim("offerB", "Worker").outcome == "ok"


def test_performing_an_offered_action_with_an_accept_still_claims_and_performs():
    """advance() with an accept Evaluation is a different act from claim():
    it performs the action, and claims the burden in the same step."""
    runtime = _work_runtime(*_HELD)
    accept = LiveEvaluation(token_name="offerB", actor_name="Worker",
                            result_code="accept", tick=0)
    new_state, record = advance(runtime.current_state(), "doWork", runtime._spec, "Worker",
                                {"ready": True}, [accept])
    assert record.outcome == "ok" and record.action_name == "doWork"
    assert "claimed burden 'offerB'" in record.effects
    assert "created 'createdB' for 'Worker'" in record.effects
    states = {t.token_name: t.state for t in new_state.tokens}
    assert states["offerB"] == "active" and states["sameActionB"] == "discharged"


# ── A claim changes claimable copies only ────────────────────────────────────

def _two_copies_runtime():
    """Worker holds a discharged copy of offerB beside a claimable one."""
    runtime = _work_runtime("workP")
    spec, state = runtime._spec, runtime.current_state()
    offer = token_from_spec(spec, "offerB", "Worker", 0)
    state = grant_token(state, replace(offer, state="discharged"))
    state = grant_token(state, replace(offer, granted_at_tick=5))
    return Runtime(state, spec)


def _copies(state):
    return [(t.granted_at_tick, t.state) for t in state.tokens if t.token_name == "offerB"]


def test_claim_leaves_a_discharged_copy_discharged():
    runtime = _two_copies_runtime()
    record = runtime.claim("offerB", "Worker")
    assert record.outcome == "ok"
    assert record.effects == ("claimed burden 'offerB'",)
    assert _copies(runtime.current_state()) == [(0, "discharged"), (5, "active")]
    assert [(e.granted_at_tick, e.from_state, e.to_state) for e in record.token_events] == [
        (5, "claimable", "active")]


def test_advance_with_an_accept_leaves_a_discharged_copy_discharged():
    runtime = _two_copies_runtime()
    accept = LiveEvaluation(token_name="offerB", actor_name="Worker",
                            result_code="accept", tick=0)
    new_state, record = advance(runtime.current_state(), "doWork", runtime._spec, "Worker",
                                {"ready": True}, [accept])
    assert record.outcome == "ok"
    assert "claimed burden 'offerB'" in record.effects
    assert _copies(new_state) == [(0, "discharged"), (5, "active")]
    assert [(e.granted_at_tick, e.from_state, e.to_state)
            for e in record.token_events if e.token_name == "offerB"] == [
        (5, "claimable", "active")]
