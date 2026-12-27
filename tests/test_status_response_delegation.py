"""
2.6.0-6 — a violation response's duty that has been delegated (parity row R36).

When a violation response fires, the engine grants the duty it creates to the party it
obligates and reads no Delegation. The verifier followed the delegation, so the status
route named the delegate as holder and said `compelled: true` for a duty nobody could
discharge. It now names the obligated party.

With a Commitment for the same duty there are two copies with different holders, and the
model holds one. The route then gives `compelled: null` and `detectable: null`, with a
status text.

The probe: Registrar must do `performReview`. If that is late, the response `late` gives
`rescueDuty` to Supervisor. A Delegation passes `rescueDuty` from Supervisor to Backup,
and only Backup's role declares the action that discharges it. Every expected answer is
checked against what the engine lets each actor do.
"""
import contextlib
import io

import pytest

import el_api
from el_engine import grant_token, token_from_spec
from el_parser import parse_string
from el_runtime import Runtime


SECOND_DUTY = "second duty a violation response creates: not modelled"
K = 12   # 60 minutes is 5 steps


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


_SPEC = """
enterprise specification ResponseDelegation
party Clinic
party Registrar
party Supervisor
party Lead
party Backup
burden reviewDuty {{ for_action: "performReview" state: active deadline: "60 minutes" }}
burden rescueDuty {{ for_action: "rescueReview" state: active {duty} }}
commitment reviewCommitment {{ by: Clinic obligation: "Perform the review"
    creates_burden: reviewDuty }}
delegation reviewDelegation {{ from: Clinic to: Registrar obligation: "Perform the review"
    transfers_burden: reviewDuty }}
{extra}
violation_response late {{
    on_violation_of: reviewDuty
    obligates: Supervisor
    response_kind: escalate
    creates_burden: rescueDuty
    escalate_to: Supervisor
}}
community C {{
    objective: "The review is completed"
    Registrar fills reviewer
    Supervisor fills supervisor
    Lead fills lead
    Backup fills backup
    role reviewer {{ action performReview {{ actor: reviewer }} }}
    role supervisor {{ action {supervisor} {{ actor: supervisor }} }}
    role lead {{ {holds} action leadWork {{ actor: lead }} }}
    role backup {{ action {backup} {{ actor: backup }} }}
}}
"""
STRICT = "discharge_mode: strict"
EVENTUAL = 'deadline: "30 minutes"'
BY_BURDEN = """delegation d1 { from: Supervisor to: Backup obligation: "Rescue the review"
    transfers_burden: rescueDuty }"""
BY_GROUP = """token_group g { member: rescueDuty }
delegation d1 { from: Supervisor to: Backup obligation: "Rescue the review"
    transfers_token_group: g }"""
COMMITMENT = """commitment rescueCommitment { by: Supervisor obligation: "Rescue the review"
    creates_burden: rescueDuty }
"""


def _spec(extra="", duty=STRICT, holds="", performer="backup"):
    return _SPEC.format(
        extra=extra, duty=duty, holds=holds,
        supervisor="rescueReview" if performer == "supervisor" else "supervise",
        backup="rescueReview" if performer == "backup" else "assist")


class _Probe:
    def __init__(self, text, tmp_path, monkeypatch):
        path = tmp_path / "probe.el"
        path.write_text(text, encoding="utf-8")
        result = _quiet(parse_string, text, validate=False)
        assert result.ok, result.errors
        self.model, self._patch = result.model, monkeypatch
        monkeypatch.setitem(el_api._SCENARIO_PATHS, "probe", str(path))
        monkeypatch.setitem(el_api._SCENARIO_DEADLINE_SCALE, "probe", K)
        monkeypatch.setattr(el_api, "_active_scenario", "probe")

    def runtime(self, *grants):
        state = _quiet(Runtime.build_from_spec, self.model).current_state()
        for name, holder in (("reviewDuty", "Registrar"),) + grants:
            state = grant_token(state, token_from_spec(self.model, name, holder, 0))
        rt = Runtime(state, self.model)
        self._patch.setattr(el_api, "_runtime", rt)
        return rt

    def status(self, mode):
        return _quiet(el_api.get_obligation_status, "rescueDuty", None, mode)


@pytest.fixture
def probe(tmp_path, monkeypatch):
    return lambda text: _Probe(text, tmp_path, monkeypatch)


def _breach(rt):
    rt.advance_clock(60)
    assert "reviewDuty" in rt.check_live_violations().violations
    assert rt.fire_violation_responses().fired_responses


def _able(rt):
    """Who can discharge rescueDuty by performing the action, in the engine."""
    return [a.actor_name for a in rt.current_state().actors
            if "rescueDuty" in rt.advance("rescueReview", a.actor_name).discharged]


def _answers(status):
    return status.compelled, status.detectable, status.status


# ── The response is the only origin that reaches the engine ───────────────────

@pytest.mark.parametrize("extra, duty, holds", [
    (BY_BURDEN, STRICT, "holds rescueDuty"),
    (BY_GROUP, STRICT, "holds rescueDuty"),
    (BY_BURDEN, EVENTUAL, "holds rescueDuty"),
    (BY_BURDEN, STRICT, ""),
], ids=["by burden", "by token group", "eventual", "no other origin"])
def test_the_obligated_party_is_the_holder_and_cannot_do_it(probe, extra, duty, holds):
    p = probe(_spec(extra, duty, holds))
    before = p.status("spec")
    assert (before.compelled, before.detectable) == (False, False)
    assert (before.holder, before.chain) == ("Supervisor", ["Supervisor"])

    rt = p.runtime()
    _breach(rt)
    after = p.status("hybrid")
    assert (after.compelled, after.detectable, after.holder) == (False, False, "Supervisor")
    assert _able(rt) == []


def test_control_the_obligated_party_may_do_it(probe):
    p = probe(_spec(performer="supervisor"))
    assert _answers(p.status("spec")) == (True, True, None)
    rt = p.runtime()
    _breach(rt)
    assert _answers(p.status("hybrid")) == (True, True, None)
    assert _able(rt) == ["Supervisor"]


def test_a_delegation_does_not_hide_that_the_obligated_party_may_do_it(probe):
    # The other direction: the delegate may not, the obligated party may.
    p = probe(_spec(BY_BURDEN, holds="holds rescueDuty", performer="supervisor"))
    assert _answers(p.status("spec")) == (True, True, None)
    rt = p.runtime()
    _breach(rt)
    assert _able(rt) == ["Supervisor"]


def test_a_committed_duty_that_no_response_creates_still_follows_its_delegation(probe):
    p = probe(_spec(BY_BURDEN))
    status = _quiet(el_api.get_obligation_status, "reviewDuty", None, "spec")
    assert (status.holder, status.chain) == ("Registrar", ["Clinic", "Registrar"])


# ── A Commitment creates the duty too ─────────────────────────────────────────

@pytest.mark.parametrize("duty", [STRICT, EVENTUAL])
@pytest.mark.parametrize("delegation", [BY_BURDEN, BY_GROUP], ids=["by burden", "by token group"])
def test_with_a_commitment_both_answers_are_withheld(probe, delegation, duty):
    p = probe(_spec(COMMITMENT + delegation, duty))
    for mode in ("spec", "hybrid"):
        p.runtime(("rescueDuty", "Backup"))
        status = p.status(mode)
        assert _answers(status) == (None, None, SECOND_DUTY), mode
        assert status.witness_path is None


def test_with_a_commitment_the_two_copies_differ_in_the_engine(probe):
    # Why neither answer can be given: the committed copy is done, the response's
    # copy is not and cannot be.
    p = probe(_spec(COMMITMENT + BY_BURDEN))
    rt = p.runtime(("rescueDuty", "Backup"))
    assert "rescueDuty" in rt.advance("rescueReview", "Backup").discharged
    _breach(rt)
    copies = {t.holder: t.state for t in rt.current_state().tokens if t.token_name == "rescueDuty"}
    assert copies == {"Backup": "discharged", "Supervisor": "active"}
    assert _able(rt) == []
    assert _answers(p.status("hybrid")) == (None, None, SECOND_DUTY)


def test_control_with_a_commitment_and_no_delegation_the_answers_stay(probe):
    p = probe(_spec(COMMITMENT, performer="supervisor"))
    assert _answers(p.status("spec")) == (True, True, None)
