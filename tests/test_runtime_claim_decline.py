"""
Runtime.claim()/Runtime.decline() verification (DN_005 §3 Option C).

toolchain/el_engine.py's claim() is a thin wrapper that synthesizes a live
accept Evaluation-equivalent fact (LiveEvaluation) and routes it through
the EXISTING C1/7a-claim gating logic inside advance() — no duplicate
transition logic. decline() records the decline and performs nothing: it
does not call advance(), changes no token, and leaves the offer open.

The first tests reuse the scenario file and seeded-state helper pattern of
tests/test_erequesting_claiming_scenario.py, but call Runtime.claim() and
Runtime.decline() directly instead of advance() with a pre-declared spec
Evaluation. The rest use a small specification of their own, whose offered
action has every kind of consequence, to show that a decline causes none.
"""
import pytest

from el_engine import TokenInstance, enroll, grant_token, initial_state, token_from_spec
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
    # No precondition here, so that a claim can go through for comparison.
    body = _WORK.replace('            precondition: "ready"\n', "")
    declined, claimed = _work_runtime(*_HELD, body=body), _work_runtime(*_HELD, body=body)
    before = declined.current_state()

    record = declined.decline("offerB", "Worker")
    after = declined.current_state()
    assert record.outcome == "ok"
    assert record.discharged == () and record.violations == () and record.token_events == ()
    assert after.tokens == before.tokens    # nothing created, discharged or activated
    assert after.actors == before.actors    # no role filled

    # The same action does have all these consequences when it is performed.
    assert claimed.claim("offerB", "Worker").outcome == "ok"
    states = _states(claimed)
    assert states["createdB"] == "active"
    assert states["waitingB"] == "active"
    assert states["sameActionB"] == "discharged" and states["eventB"] == "discharged"
    assert claimed.current_state().actors != before.actors


def test_decline_needs_no_permit_or_precondition():
    runtime = _work_runtime("offerB")
    assert runtime.advance("doWork", "Worker", {"ready": True}).reason == (
        "required permit 'workP' not held by actor")
    assert "ready" in runtime.claim("offerB", "Worker").reason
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
