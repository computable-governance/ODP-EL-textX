"""
2.6.0-7, 2.6.0-8, the declared strict duty, the duty beside it and the strict pending duty —
answers the status route withholds because the model cannot support them (parity rows R37,
R38 and R8).

2.6.0-7, a computed `compelled: true` becomes null:
- a duty only on offer (nobody has to claim it);
- a duty beside a strict one that is on offer, superseded or lapsed (the model stops
  time for it, the engine does not);
- a duty with an open alternative in an any_discharged group (it is superseded when the
  alternative is done first).

2.6.0-8, hybrid mode, on a superseded or lapsed duty: a computed `true` becomes null,
for `compelled` and for `detectable`. The model reads such a duty as pending; the engine
lets nobody discharge it.

The declared strict duty: a computed `compelled: true` becomes null for a strict duty that
some action in the specification declares violated (`declares_violation_of`). The model
has no step for the declaration.

An eventual duty beside such a strict one: a computed `compelled: true` becomes null too.
The strict duty stops the model's time; in the engine the declaration lets time pass again,
and the eventual duty can be violated.

A strict duty that is pending with no trigger (`triggered_by`): a computed
`compelled: true` becomes null too. The model reads it as in force; in the engine it is not
in force until something activates it, and no act discharges it before.

A computed `false` always stays. Each case is checked against the engine, and controls
show that a right `true` is still given.
"""
import contextlib
import io

import pytest

import el_api
from el_engine import grant_token, token_from_spec
from el_kripke import build_kripke_from_runtime, build_kripke_model
from el_parser import parse_string
from el_runtime import Runtime


CLAIM = "claim of the burden: not modelled"
CLOCK = "time passing beside a strict duty not in force: not modelled"
ALTERNATIVE = "alternative duty done first: not modelled"
CLOSED = "superseded or lapsed duty: not modelled"
DECLARED = "violation declaration of the burden: not modelled"
AFTER = "time passing after a strict duty is declared violated: not modelled"
ACTIVATION = "activation of the burden: not modelled"
K = 12


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return fn(*args, **kwargs)


# Clerk's `other` is due after 24 minutes. SupplierA and SupplierB can each do the work.
_SPEC = """
enterprise specification Alternatives
party SupplierA
party SupplierB
party Clerk
permit pass {{ state: active }}
burden takeA {{ for_action: "doA" state: {state} deadline: "60 minutes" discharge_mode: {mode_a} }}
burden takeB {{ for_action: "doB" state: {state} deadline: "60 minutes" discharge_mode: {mode_b} }}
burden other {{ for_action: "file" state: active deadline: "24 minutes" discharge_mode: {mode_other} }}
token_group pool {{ member: takeA member: takeB }}
commitment cA {{ by: SupplierA obligation: "Do A" creates_burden: takeA }}
commitment cB {{ by: SupplierB obligation: "Do B" creates_burden: takeB }}
commitment cO {{ by: Clerk obligation: "File" creates_burden: other }}
{accept}
community Market {{
    objective: "One supplier does the work" {satisfaction}
    SupplierA fills supplierA
    SupplierB fills supplierB
    Clerk fills clerk
    role supplierA {{ action doA {{ actor: supplierA {gate} }} }}
    role supplierB {{ action doB {{ actor: supplierB }} }}
    role clerk {{ action file {{ actor: clerk }} }}
}}
"""
ACCEPT = "evaluation e1 { by: SupplierA of_target: takeA result: accept }"
ANY = "satisfaction: any_discharged(pool)"
GATE = "requires_permit pass"      # nobody holds it, so nobody can do A's work


def _spec(state="active", a="strict", b="eventual", other="eventual", accept="",
          satisfaction=ANY, gate=""):
    return _SPEC.format(state=state, mode_a=a, mode_b=b, mode_other=other, accept=accept,
                        satisfaction=satisfaction, gate=gate)


@pytest.fixture
def load(tmp_path, monkeypatch):
    def run(text, grants=(("takeA", "SupplierA"), ("takeB", "SupplierB"), ("other", "Clerk"))):
        path = tmp_path / "probe.el"
        path.write_text(text, encoding="utf-8")
        result = _quiet(parse_string, text, validate=False)
        assert result.ok, result.errors
        state = _quiet(Runtime.build_from_spec, result.model).current_state()
        for name, holder in grants:
            state = grant_token(state, token_from_spec(result.model, name, holder, 0))
        rt = Runtime(state, result.model)
        monkeypatch.setitem(el_api._SCENARIO_PATHS, "probe", str(path))
        monkeypatch.setitem(el_api._SCENARIO_DEADLINE_SCALE, "probe", K)
        monkeypatch.setattr(el_api, "_active_scenario", "probe")
        monkeypatch.setattr(el_api, "_runtime", rt)
        return rt
    return run


def _status(name, mode="hybrid"):
    return _quiet(el_api.get_obligation_status, name, None, mode)


def _answers(name, mode="hybrid"):
    s = _status(name, mode)
    return s.compelled, s.detectable, s.status


def _state(rt, name):
    return next(t.state for t in rt.current_state().tokens if t.token_name == name)


def _late(rt, minutes=24):
    assert rt.advance_clock(minutes).outcome == "ok"
    return rt.check_live_violations().violations


# ── 2.6.0-7: a duty only on offer ─────────────────────────────────────────────

@pytest.mark.parametrize("mode", ["spec", "hybrid"])
def test_a_strict_duty_on_offer(load, mode):
    rt = load(_spec("claimable", satisfaction=""))
    assert _answers("takeA", mode) == (None, True, CLAIM)
    _late(rt, 60)                                  # nobody claims it
    assert _state(rt, "takeA") == "claimable"


def test_once_claimed_the_answer_is_given_again(load):
    # B's own offer has lapsed: an alternative no longer open, and not in force,
    # but A's strict duty stops the engine's clock too.
    rt = load(_spec("claimable", b="strict"))
    assert _answers("takeA") == (None, True, CLAIM)
    assert rt.claim("takeA", "SupplierA").outcome == "ok"
    assert _state(rt, "takeB") == "lapsed"
    assert _answers("takeA") == (True, True, None)
    assert rt.advance_clock(60).outcome == "blocked"
    assert rt.advance("doA", "SupplierA").discharged == ("takeA",)


# ── 2.6.0-7: a duty beside a strict one not in force ──────────────────────────

@pytest.mark.parametrize("mode", ["spec", "hybrid"])
def test_a_duty_beside_a_strict_offer_nobody_can_take_up(load, mode):
    rt = load(_spec("claimable", satisfaction="", gate=GATE))
    assert _answers("other", mode) == (None, True, CLOCK)
    assert _late(rt) == ("other",)


@pytest.mark.parametrize("state, act", [
    ("active", lambda rt: rt.advance("doB", "SupplierB")),
    ("claimable", lambda rt: rt.claim("takeB", "SupplierB")),
], ids=["superseded", "lapsed"])
def test_a_duty_beside_a_strict_superseded_or_lapsed_one(load, state, act):
    # In the first case the engine lets B act although A's strict duty is in force:
    # B's act discharges a duty.
    rt = load(_spec(state, gate=GATE))
    assert act(rt).outcome == "ok"
    assert _state(rt, "takeA") == ("superseded" if state == "active" else "lapsed")
    assert _answers("other") == (None, True, CLOCK)
    assert "other" in _late(rt)


def test_control_beside_a_strict_duty_in_force(load):
    # Here the engine's clock does stop, so the model is right.
    rt = load(_spec("active", satisfaction="", gate=GATE))
    assert _answers("other") == (True, True, None)
    assert rt.advance_clock(24).outcome == "blocked"


def test_control_an_eventual_offer(load):
    load(_spec("claimable", a="eventual", satisfaction="", gate=GATE))
    assert _answers("other")[0] is False


@pytest.mark.parametrize("mode", ["spec", "hybrid"])
def test_control_a_strict_duty_in_force_beside_a_strict_offer(load, mode):
    rt = load(_spec("claimable", other="strict", satisfaction="", gate=GATE))
    assert _answers("other", mode) == (True, True, None)
    assert rt.advance_clock(24).outcome == "blocked"


# ── 2.6.0-7: an alternative done first ────────────────────────────────────────

@pytest.mark.parametrize("mode, accept", [("spec", ACCEPT), ("hybrid", ACCEPT), ("hybrid", "")])
def test_two_owed_duties_where_either_is_enough(load, mode, accept):
    # Clerk's duty is strict here, so that time does not pass in the spec model either.
    rt = load(_spec("active", b="strict", other="strict", accept=accept))
    assert _answers("takeA", mode) == (None, True, ALTERNATIVE)
    rt.advance("doB", "SupplierB")
    assert _state(rt, "takeA") == "superseded"


def test_control_both_duties_needed(load):
    rt = load(_spec("active", b="strict", satisfaction="satisfaction: all_discharged(pool)"))
    assert _answers("takeA") == (True, True, None)
    rt.advance("doB", "SupplierB")
    assert _answers("takeA") == (True, True, None)
    assert rt.advance("doA", "SupplierA").discharged == ("takeA",)


def test_a_duty_already_discharged_keeps_its_answer(load):
    rt = load(_spec("active", b="strict"))
    rt.advance("doB", "SupplierB")
    assert _answers("takeB") == (True, True, None)


# ── 2.6.0-8: a superseded or lapsed duty ──────────────────────────────────────

@pytest.mark.parametrize("a, compelled", [("strict", None), ("eventual", False)])
@pytest.mark.parametrize("state", ["active", "claimable"])
def test_a_superseded_or_lapsed_duty(load, state, a, compelled):
    rt = load(_spec(state, a=a))
    if state == "claimable":
        rt.claim("takeB", "SupplierB")
    rt.advance("doB", "SupplierB")
    assert _state(rt, "takeA") == ("superseded" if state == "active" else "lapsed")
    status = _status("takeA")
    assert (status.compelled, status.detectable, status.status) == (compelled, None, CLOSED)
    assert status.witness_path is None
    assert rt.advance("doA", "SupplierA").discharged == ()   # the engine agrees


def test_a_right_false_stays_on_a_superseded_duty(load):
    rt = load(_spec("active", gate=GATE))
    rt.advance("doB", "SupplierB")
    assert _state(rt, "takeA") == "superseded"
    assert _answers("takeA") == (False, False, None)


def test_the_claiming_scenario_after_one_provider_claims(monkeypatch):
    rt = _quiet(el_api._new_runtime, "erequesting_claiming")
    monkeypatch.setattr(el_api, "_active_scenario", "erequesting_claiming")
    monkeypatch.setattr(el_api, "_runtime", rt)
    assert _answers("providerBClaimBurden") == (False, True, None)
    assert rt.claim("providerAClaimBurden", "DiagnosticProviderA").outcome == "ok"
    assert _answers("providerAClaimBurden") == (False, True, None)
    assert _answers("providerBClaimBurden") == (False, None, CLOSED)


# ── A strict duty that an action declares violated ────────────────────────────

# Worker owes `work`. Judge may declare it violated, under the permit judgePass.
# Nobody holds workPass, which gates Worker's `halt` and, if asked, `work` itself.
_DECLARED_SPEC = """
enterprise specification DeclaredDuty
party Worker
party Judge
permit judgePass {{ state: active }}
permit workPass {{ state: active }}
burden work {{ {body} }}
burden halt {{ for_action: "doHalt" state: active deadline: "60 minutes" discharge_mode: strict }}
commitment cW {{ by: Worker obligation: "Do the work" creates_burden: work }}
commitment cH {{ by: Worker obligation: "Halt" creates_burden: halt }}
community Office {{
    objective: "The work is done"
    Worker fills worker
    {fills}
    role worker {{
        action doWork {{ actor: worker {gate} }}
        action doHalt {{ actor: worker requires_permit workPass }}
    }}
    role judge {{ action callLate {{ actor: judge requires_permit judgePass {declares} }} }}
}}
"""
DUE = 'deadline: "60 minutes"'
DECLARES = "declares_violation_of work"
JUDGED = (("work", "Worker"), ("judgePass", "Judge"))
MODES = ["spec", "hybrid"]


def _declared(deadline=DUE, mode="strict", state="active", body=None,
              fills="Judge fills judge", declares=DECLARES, gate=""):
    if body is None:
        body = f'for_action: "doWork" state: {state} {deadline} discharge_mode: {mode}'
    return _DECLARED_SPEC.format(body=body, fills=fills, declares=declares, gate=gate)


@pytest.mark.parametrize("mode", MODES)
def test_a_declared_strict_duty_still_open(load, mode):
    load(_declared(), JUDGED)
    assert _answers("work", mode) == (None, True, DECLARED)


def test_a_declared_strict_duty_after_the_declaration(load):
    rt = load(_declared(), JUDGED)
    assert rt.declare_violation("work", "Judge", at_tick=60).outcome == "violation"
    assert _state(rt, "work") == "violated"
    status = _status("work")
    assert (status.compelled, status.detectable) == (False, False)   # a right false stays
    assert status.status != DECLARED
    # mode=spec answers from the specification's start, whatever has happened since.
    assert _answers("work", "spec") == (None, True, DECLARED)


def test_a_declared_strict_duty_once_done(load):
    rt = load(_declared(), JUDGED)
    assert rt.advance("doWork", "Worker").discharged == ("work",)
    assert rt.declare_violation("work", "Judge", at_tick=60).outcome == "blocked"
    assert _answers("work") == (True, True, None)
    assert _answers("work", "spec") == (None, True, DECLARED)


@pytest.mark.parametrize("mode", MODES)
def test_control_no_action_declares_the_strict_duty(load, mode):
    rt = load(_declared(declares=""), JUDGED)
    assert _answers("work", mode) == (True, True, None)
    assert rt.declare_violation("work", "Judge", at_tick=60).outcome == "blocked"


@pytest.mark.parametrize("mode", MODES)
def test_a_right_false_stays_on_a_declared_duty(load, mode):
    load(_declared(gate="requires_permit workPass"), JUDGED)   # Worker cannot do the work
    compelled, _, status = _answers("work", mode)
    assert compelled is False and status != DECLARED


@pytest.mark.parametrize("over, grants, reason", [
    ({}, (("work", "Worker"),), "required permit 'judgePass' not held"),
    ({"fills": ""}, JUDGED, "does not fill role 'judge'"),
    ({"fills": "Worker fills judge"}, (("work", "Worker"), ("judgePass", "Worker")),
     "holds 'work' and may not declare it violated"),
    ({"deadline": 'deadline: "by 2027-11-30"'}, JUDGED, "no deadline with an elapsed-time"),
    ({"deadline": ""}, JUDGED, "no deadline with an elapsed-time"),
], ids=["permit-not-held", "role-not-filled", "declarer-holds-the-duty", "date-deadline",
        "no-deadline"])
@pytest.mark.parametrize("mode", MODES)
def test_withheld_also_where_the_engine_refuses_the_declaration_today(
        load, mode, over, grants, reason):
    rt = load(_declared(**over), grants)
    declarer = "Worker" if over.get("fills", "").startswith("Worker") else "Judge"
    record = rt.declare_violation("work", declarer, at_tick=10**6)
    assert record.outcome == "blocked" and reason in record.reason
    assert _answers("work", mode) == (None, True, DECLARED)


@pytest.mark.parametrize("mode", MODES)
def test_a_standing_duty_paired_with_a_declaration_is_unchanged(load, mode):
    load(_declared(body='standing keeps: "cover" >= 5 ends_at: 2027-11-30 state: active'), JUDGED)
    assert _answers("work", mode) == (None, None, "standing duty: not modelled")


@pytest.mark.parametrize("mode", MODES)
def test_an_eventual_duty_paired_with_a_declaration_is_unchanged(load, mode):
    # `halt`, strict and never done, stops time in the engine and in the model, so a
    # computed true is right for `work` and is kept.
    rt = load(_declared(mode="eventual"), JUDGED + (("halt", "Worker"),))
    assert _answers("work", mode) == (True, True, None)
    record = rt.declare_violation("work", "Judge", at_tick=60)
    assert record.outcome == "blocked" and "is not strict" in record.reason


@pytest.mark.parametrize("mode", MODES)
def test_an_earlier_reason_keeps_its_text(load, mode):
    load(_declared(state="claimable"), JUDGED)
    assert _answers("work", mode) == (None, True, CLAIM)


@pytest.mark.parametrize("mode", MODES)
def test_only_compelled_and_status_change(load, monkeypatch, mode):
    rt = load(_declared(), JUDGED)
    now = _status("work", mode).model_dump()
    monkeypatch.setattr(el_api, "_declaration_actions", lambda spec: {})
    before = _status("work", mode).model_dump()
    assert (before.pop("compelled"), before.pop("status")) == (True, None)
    assert (now.pop("compelled"), now.pop("status")) == (None, DECLARED)
    assert now == before
    assert now["detectable"] and now["witness_path"] and now["counterexample_path"] is None
    # The verifier itself still answers true.
    km = (_quiet(build_kripke_from_runtime, rt, horizon=10, deadline_scale=K)
          if mode == "hybrid"
          else _quiet(build_kripke_model, rt._spec, horizon=10, deadline_scale=K))
    assert km.check_obligation("work").satisfied


# ── An eventual duty beside a strict duty that an action declares violated ────

# Worker owes `work`, strict, and nobody holds workPass, so it is never done and stops
# time. Clerk's `other` is eventual and due after 24 minutes. Judge may declare `work`
# violated. `hold`, if added, is strict, never done, and no action declares it.
_BESIDE_SPEC = """
enterprise specification BesideADeclaredDuty
party Worker
party Clerk
party Judge
permit judgePass {{ state: active }}
permit workPass {{ state: active }}
permit holdPass {{ state: active }}
burden work {{ {work} }}
burden other {{ {other} }}
{origin}
commitment cO {{ by: Clerk obligation: "File" creates_burden: other }}
{extra}
community Office {{
    objective: "The work is done" {satisfaction}
    {event}
    Worker fills worker
    Clerk fills clerk
    {fills}
    role worker {{ action doWork {{ actor: worker requires_permit workPass }} }}
    role clerk {{
        action file {{ actor: clerk }}
        action doHold {{ actor: clerk requires_permit holdPass }}
        {start}
    }}
    role judge {{ action callLate {{ actor: judge requires_permit judgePass {declares} }} }}
}}
"""
HOLD = """
burden hold {{ for_action: "doHold" state: {state} deadline: "60 minutes" discharge_mode: strict }}
commitment cH {{ by: Clerk obligation: "Hold" creates_burden: hold }}
"""
BESIDE = (("work", "Worker"), ("other", "Clerk"), ("judgePass", "Judge"))
HOLDING = BESIDE + (("hold", "Clerk"),)


def _beside(work_state="state: active", deadline=DUE, work_mode="strict",
            other_state="state: active", other_mode="eventual", **over):
    parts = dict(
        work=f'for_action: "doWork" {work_state} {deadline} discharge_mode: {work_mode}',
        other=f'for_action: "file" {other_state} deadline: "24 minutes" '
              f'discharge_mode: {other_mode}',
        origin='commitment cW { by: Worker obligation: "Do the work" creates_burden: work }',
        extra="", satisfaction="", event="", fills="Judge fills judge", start="",
        declares=DECLARES)
    return _BESIDE_SPEC.format(**{**parts, **over})


def _declare(rt):
    return rt.declare_violation("work", "Judge", at_tick=60)


@pytest.mark.parametrize("mode", MODES)
def test_an_eventual_duty_beside_a_declared_strict_one(load, mode):
    rt = load(_beside(), BESIDE)
    assert _answers("other", mode) == (None, True, AFTER)
    # The engine shows that a true would have been wrong.
    assert rt.advance_clock(24).outcome == "blocked"
    assert _declare(rt).outcome == "violation"
    assert _late(rt) == ("other",)


def test_beside_a_declared_strict_duty_after_the_declaration(load):
    rt = load(_beside(), BESIDE)
    _declare(rt)
    assert _state(rt, "work") == "violated"
    assert _answers("other") == (False, True, None)     # time passes: a right false
    assert _answers("other", "spec") == (None, True, AFTER)


def test_beside_a_declared_strict_duty_once_done(load):
    rt = load(_beside(), BESIDE + (("workPass", "Worker"),))
    assert rt.advance("doWork", "Worker").discharged == ("work",)
    assert _answers("other") == (False, True, None)
    assert _answers("other", "spec") == (None, True, AFTER)


@pytest.mark.parametrize("grants, settle", [
    (HOLDING, _declare),
    (HOLDING + (("workPass", "Worker"),), lambda rt: rt.advance("doWork", "Worker")),
], ids=["violated", "done"])
def test_a_right_true_is_given_again_once_the_declared_duty_is_settled(load, grants, settle):
    # `hold` still stops time in the engine and in the model.
    rt = load(_beside(extra=HOLD.format(state="active")), grants)
    assert _answers("other") == (None, True, AFTER)
    settle(rt)
    assert _state(rt, "work") in ("violated", "discharged")
    assert _answers("other") == (True, True, None)
    assert rt.advance_clock(24).outcome == "blocked"


@pytest.mark.parametrize("mode", MODES)
def test_beside_a_declared_strict_duty_waiting_for_its_event(load, mode):
    text = _beside(event="event go", start="action start { actor: clerk emits: go }",
                   work=f'for_action: "doWork" state: pending {DUE} triggered_by: go '
                        'discharge_mode: strict',
                   other='for_action: "file" state: pending deadline: "24 minutes" '
                         'triggered_by: go discharge_mode: eventual')
    rt = load(text, BESIDE)
    assert _answers("other", mode) == (None, True, AFTER)
    assert rt.advance("start", "Clerk").outcome == "ok"
    assert _state(rt, "work") == _state(rt, "other") == "active"
    assert _answers("other", mode) == (None, True, AFTER)
    assert rt.declare_violation("work", "Judge", at_tick=100).outcome == "violation"
    assert _late(rt) == ("other",)


def test_beside_a_declared_strict_duty_a_response_is_about_to_create(load):
    # `first` is violated and the response has not fired yet: the model already counts
    # `work`, and the engine holds no copy of it.
    origin = """
burden first { for_action: "doFirst" state: active deadline: "12 minutes" discharge_mode: eventual }
commitment c1 { by: Worker obligation: "First" creates_burden: first }
violation_response r1 { on_violation_of: first obligates: Worker response_kind: remediate
                        creates_burden: work }
"""
    rt = load(_beside(origin=origin), (("first", "Worker"),) + BESIDE[1:])
    assert _late(rt, 12) == ("first",)
    assert "work" not in {t.token_name for t in rt.current_state().tokens}
    assert _answers("other") == (None, True, AFTER)
    rt.fire_violation_responses()
    assert _answers("other") == (None, True, AFTER)
    assert rt.declare_violation("work", "Judge", at_tick=100).outcome == "violation"
    assert _late(rt) == ("other",)


@pytest.mark.parametrize("mode", MODES)
def test_control_beside_a_strict_duty_no_action_declares(load, mode):
    rt = load(_beside(declares=""), BESIDE)
    assert _answers("other", mode) == (True, True, None)
    assert _declare(rt).outcome == "blocked"
    assert rt.advance_clock(24).outcome == "blocked"


@pytest.mark.parametrize("mode", MODES)
def test_control_no_strict_duty_beside(load, mode):
    rt = load(_beside(work_mode="eventual"), BESIDE)
    assert _answers("other", mode) == (False, True, None)
    assert _late(rt) == ("other",)


@pytest.mark.parametrize("mode", MODES)
def test_control_a_strict_duty_beside_a_declared_one(load, mode):
    # `other` is strict here: it stops time itself, also after the declaration.
    rt = load(_beside(other_mode="strict"), BESIDE)
    assert _answers("other", mode) == (True, True, None)
    _declare(rt)
    assert rt.advance_clock(24).outcome == "blocked"


def test_a_right_false_stays_beside_a_declared_strict_duty(load):
    # Worker can do the work here, and then time passes.
    load(_beside(), BESIDE + (("workPass", "Worker"),))
    assert _answers("other") == (False, True, None)


def test_an_eventual_duty_already_done_keeps_its_answer(load):
    rt = load(_beside(), BESIDE)
    assert rt.advance("file", "Clerk").discharged == ("other",)
    assert _answers("other") == (True, True, None)


@pytest.mark.parametrize("over, grants, reason", [
    ({}, BESIDE[:2], "required permit 'judgePass' not held"),
    ({"fills": ""}, BESIDE, "does not fill role 'judge'"),
    ({"deadline": 'deadline: "by 2027-11-30"'}, BESIDE, "no deadline with an elapsed-time"),
    ({"deadline": ""}, BESIDE, "no deadline with an elapsed-time"),
], ids=["permit-not-held", "role-not-filled", "date-deadline", "no-deadline"])
@pytest.mark.parametrize("mode", MODES)
def test_withheld_beside_also_where_the_engine_refuses_the_declaration_today(
        load, mode, over, grants, reason):
    rt = load(_beside(**over), grants)
    record = rt.declare_violation("work", "Judge", at_tick=10**6)
    assert record.outcome == "blocked" and reason in record.reason
    assert _answers("other", mode) == (None, True, AFTER)


STANDING = 'standing keeps: "cover" >= 5 ends_at: 2027-11-30 state: active'


@pytest.mark.parametrize("mode", MODES)
def test_a_standing_duty_beside_a_declared_strict_one_is_unchanged(load, mode):
    load(_beside(other=STANDING), BESIDE)
    assert _answers("other", mode) == (None, None, "standing duty: not modelled")


@pytest.mark.parametrize("mode", MODES)
def test_an_eventual_duty_beside_a_standing_one_is_unchanged(load, mode):
    # `hold` stops time, so a true is right; the standing duty is not a strict one.
    rt = load(_beside(work=STANDING, extra=HOLD.format(state="active")), HOLDING)
    assert _answers("other", mode) == (True, True, None)
    assert rt.advance_clock(24).outcome == "blocked"


@pytest.mark.parametrize("over, grants, text", [
    ({"other_state": "state: claimable"}, BESIDE, CLAIM),
    ({"work_state": "state: claimable"}, BESIDE, CLOCK),
    ({"extra": HOLD.format(state="claimable")}, HOLDING, CLOCK),
    ({"extra": HOLD.format(state="active") + "token_group pool { member: other member: hold }",
      "satisfaction": ANY}, HOLDING, ALTERNATIVE),
], ids=["on-offer-itself", "declared-duty-on-offer", "another-strict-offer", "alternative-open"])
@pytest.mark.parametrize("mode", MODES)
def test_beside_a_declared_strict_duty_an_earlier_reason_keeps_its_text(
        load, mode, over, grants, text):
    load(_beside(**over), grants)
    assert _answers("other", mode) == (None, True, text)


@pytest.mark.parametrize("mode", MODES)
def test_beside_a_declared_strict_duty_only_compelled_and_status_change(
        load, monkeypatch, mode):
    rt = load(_beside(), BESIDE)
    now = _status("other", mode).model_dump()
    advice = _quiet(el_api.get_recommended_action, "Office")
    monkeypatch.setattr(el_api, "_declaration_actions", lambda spec: {})
    before = _status("other", mode).model_dump()
    assert (before.pop("compelled"), before.pop("status")) == (True, None)
    assert (now.pop("compelled"), now.pop("status")) == (None, AFTER)
    assert now == before
    assert now["detectable"] and now["witness_path"] and now["counterexample_path"] is None
    assert _quiet(el_api.get_recommended_action, "Office") == advice
    # The verifier itself still answers true.
    km = (_quiet(build_kripke_from_runtime, rt, horizon=10, deadline_scale=K)
          if mode == "hybrid"
          else _quiet(build_kripke_model, rt._spec, horizon=10, deadline_scale=K))
    assert km.check_obligation("other").satisfied


# ── A strict duty that is pending with no trigger ─────────────────────────────

# Worker owes `work`. Boss's `start` can activate it; Boss also owes `other`.
_PENDING_SPEC = """
enterprise specification PendingDuty
party Worker
party Boss
party Judge
permit judgePass {{ state: active }}
permit workPass {{ state: active {pass_limit} }}
burden work {{ {work} }}
burden other {{ for_action: "file" state: {other_state} deadline: "24 minutes"
               discharge_mode: strict }}
{origin}
commitment cO {{ by: Boss obligation: "File" creates_burden: other }}
{extra}
community Office {{
    objective: "The work is done" {satisfaction}
    {event}
    Worker fills worker
    Boss fills boss
    Judge fills judge
    role worker {{ action doWork {{ actor: worker {gate} }} }}
    role boss {{
        action start {{ actor: boss {start} }}
        action file {{ actor: boss {file_effect} }}
    }}
    role judge {{ action callLate {{ actor: judge requires_permit judgePass {declares} }} }}
}}
"""
OWED = (("work", "Worker"),)


def _pending(state="pending", trigger="", mode="strict", work=None, **over):
    parts = dict(
        work=work or f'for_action: "doWork" state: {state} {DUE} {trigger} discharge_mode: {mode}',
        other_state="active", pass_limit="",
        origin='commitment cW { by: Worker obligation: "Do the work" creates_burden: work }',
        extra="", satisfaction="", event="", gate="", start="effect activate work",
        file_effect="", declares="")
    return _PENDING_SPEC.format(**{**parts, **over})


def _act_discharges_nothing(rt):
    """The holder's act is accepted, and the duty stays pending."""
    record = rt.advance("doWork", "Worker")
    assert record.outcome == "ok" and record.discharged == ()
    assert _state(rt, "work") == "pending"


@pytest.mark.parametrize("mode", MODES)
def test_a_strict_pending_duty_with_no_trigger(load, mode):
    rt = load(_pending(), OWED)
    assert _answers("work", mode) == (None, True, ACTIVATION)
    # The engine shows that a true would have been wrong: the act discharges nothing, the
    # clock runs, and the duty is still not in force after its time.
    _act_discharges_nothing(rt)
    assert _answers("work", mode) == (None, True, ACTIVATION)
    assert _late(rt, 60) == ()
    assert _state(rt, "work") == "pending"


def test_a_strict_pending_duty_after_its_time(load):
    # The model can then violate it, which the engine does not. A computed false stays.
    rt = load(_pending(), OWED)
    assert _late(rt, 60) == ()
    assert _answers("work") == (False, True, None)
    assert _answers("work", "spec") == (None, True, ACTIVATION)


def test_a_strict_pending_duty_once_activated_and_once_done(load):
    rt = load(_pending(), OWED)
    assert rt.advance("start", "Boss").outcome == "ok"
    assert _state(rt, "work") == "active"
    assert _answers("work") == (True, True, None)
    # mode=spec answers from the specification's start, whatever has happened since.
    assert _answers("work", "spec") == (None, True, ACTIVATION)
    assert rt.advance_clock(60).outcome == "blocked"      # now it does stop the clock
    assert rt.advance("doWork", "Worker").discharged == ("work",)
    assert _answers("work") == (True, True, None)
    assert _answers("work", "spec") == (None, True, ACTIVATION)


def test_a_strict_duty_an_act_suspends(load):
    # Declared active, so mode=spec keeps its answer. Boss's act discharges `other`, which
    # the strict guard allows, and suspends `work`; the live state is then pending.
    rt = load(_pending(state="active", file_effect="effect pend work"),
              OWED + (("other", "Boss"),))
    assert _answers("work") == (True, True, None)
    assert rt.advance("file", "Boss").outcome == "ok"
    assert _answers("work") == (None, True, ACTIVATION)
    assert _answers("work", "spec") == (True, True, None)
    _act_discharges_nothing(rt)


def test_a_strict_pending_duty_a_response_creates(load):
    # The response grants it in its declared state, so it is not in force then either.
    origin = """
burden first { for_action: "doFirst" state: active deadline: "12 minutes" discharge_mode: eventual }
commitment c1 { by: Worker obligation: "First" creates_burden: first }
violation_response r1 { on_violation_of: first obligates: Worker response_kind: remediate
                        creates_burden: work }
"""
    rt = load(_pending(origin=origin), (("first", "Worker"),))
    assert _answers("work", "spec") == (None, True, ACTIVATION)
    assert _late(rt, 12) == ("first",)
    rt.fire_violation_responses()
    assert _answers("work") == (None, True, ACTIVATION)
    _act_discharges_nothing(rt)


@pytest.mark.parametrize("mode", MODES)
def test_control_a_strict_duty_in_force_with_no_trigger(load, mode):
    rt = load(_pending(state="active"), OWED)
    assert _answers("work", mode) == (True, True, None)
    assert rt.advance("doWork", "Worker").discharged == ("work",)


@pytest.mark.parametrize("mode", MODES)
def test_control_a_strict_pending_duty_with_a_trigger(load, mode):
    # The model waits for the event, as the engine does, and says what holds after it.
    rt = load(_pending(trigger="triggered_by: go", event="event go", start="emits: go"), OWED)
    assert _answers("work", mode) == (True, True, None)
    assert _status("work", mode).modal_operator == "AG(pending→AF)"
    rt.advance("start", "Boss")
    assert _state(rt, "work") == "active"
    assert _answers("work", mode) == (True, True, None)
    assert rt.advance("doWork", "Worker").discharged == ("work",)


@pytest.mark.parametrize("mode", MODES)
def test_control_a_strict_pending_duty_whose_trigger_nobody_emits(load, mode):
    load(_pending(trigger="triggered_by: go", event="event go"), OWED)
    assert _answers("work", mode) == (False, False, "not triggered within horizon")


@pytest.mark.parametrize("mode", MODES)
def test_control_an_eventual_pending_duty(load, mode):
    load(_pending(mode="eventual"), OWED)
    assert _answers("work", mode) == (False, True, None)


@pytest.mark.parametrize("mode", MODES)
def test_a_right_false_stays_on_a_strict_pending_duty(load, mode):
    load(_pending(gate="requires_permit workPass"), OWED)   # nobody holds the permit
    assert _answers("work", mode) == (False, False, None)


@pytest.mark.parametrize("mode", MODES)
def test_a_standing_pending_duty_is_unchanged(load, mode):
    load(_pending(work='standing keeps: "cover" >= 5 ends_at: 2027-11-30 state: pending'), OWED)
    assert _answers("work", mode) == (None, None, "standing duty: not modelled")


@pytest.mark.parametrize("over, grants, text", [
    ({"declares": DECLARES}, OWED, DECLARED),
    ({"other_state": "claimable"}, OWED + (("other", "Boss"),), CLOCK),
    ({"pass_limit": 'deadline: "30 days"', "gate": "requires_permit workPass"},
     OWED + (("workPass", "Worker"),), "permit time limit: not modelled"),
], ids=["declared", "strict-offer-beside", "timed-permit"])
@pytest.mark.parametrize("mode", MODES)
def test_a_strict_pending_duty_an_earlier_reason_keeps_its_text(load, mode, over, grants, text):
    load(_pending(**over), grants)
    compelled, _, status = _answers("work", mode)
    assert (compelled, status) == (None, text)


def test_a_strict_pending_duty_with_an_open_alternative_keeps_that_text(load):
    # Hybrid only: mode=spec computes a false here.
    load(_pending(extra="token_group pool { member: work member: other }", satisfaction=ANY),
         OWED + (("other", "Boss"),))
    assert _answers("work") == (None, True, ALTERNATIVE)


@pytest.mark.parametrize("mode", MODES)
def test_a_strict_pending_duty_only_compelled_and_status_change(load, monkeypatch, mode):
    rt = load(_pending(), OWED)
    now = _status("work", mode).model_dump()
    advice = _quiet(el_api.get_recommended_action, "Office")
    monkeypatch.setattr(el_api, "_true_withheld", lambda *args: None)
    before = _status("work", mode).model_dump()
    assert (before.pop("compelled"), before.pop("status")) == (True, None)
    assert (now.pop("compelled"), now.pop("status")) == (None, ACTIVATION)
    assert now == before
    assert now["detectable"] and now["witness_path"] and now["counterexample_path"] is None
    assert _quiet(el_api.get_recommended_action, "Office") == advice
    # The verifier itself still answers true.
    km = (_quiet(build_kripke_from_runtime, rt, horizon=10, deadline_scale=K)
          if mode == "hybrid"
          else _quiet(build_kripke_model, rt._spec, horizon=10, deadline_scale=K))
    assert km.check_obligation("work").satisfied


# ── The shipped scenarios ─────────────────────────────────────────────────────

def _build_once_per_scenario(monkeypatch, name):
    """The route builds the model again for each duty asked about; keep the first."""
    build, models = getattr(el_api, name), {}

    def once(source, **kwargs):
        if el_api._active_scenario not in models:
            models[el_api._active_scenario] = build(source, **kwargs)
        return models[el_api._active_scenario]
    monkeypatch.setattr(el_api, name, once)


def test_shipped_scenarios_withheld_because_of_a_declaration(monkeypatch):
    _build_once_per_scenario(monkeypatch, "build_kripke_model")
    _build_once_per_scenario(monkeypatch, "build_kripke_from_runtime")
    found = {DECLARED: set(), AFTER: set()}
    for scenario in el_api._SCENARIO_BUILDERS:
        rt = _quiet(el_api._new_runtime, scenario)
        monkeypatch.setattr(el_api, "_active_scenario", scenario)
        monkeypatch.setattr(el_api, "_runtime", rt)
        names = {
            "hybrid": {t.token_name for t in rt.current_state().tokens if t.kind == "burden"},
            "spec": {el.name for el in rt._spec.elements
                     if type(el).__name__ == "DeonticToken" and el.kind == "burden"},
        }
        for mode in MODES:
            for name in names[mode]:
                found.get(_status(name, mode).status, set()).add((scenario, mode, name))
    assert found[DECLARED] == {(scenario, mode, "refusalRecordBurden")
                               for scenario in ("external_agent_access", "public_data_portal")
                               for mode in MODES}
    # The eventual duties beside it are `compelled: false` already.
    assert found[AFTER] == set()


def test_shipped_scenarios_withheld_because_the_duty_is_not_activated(monkeypatch):
    _build_once_per_scenario(monkeypatch, "build_kripke_model")
    _build_once_per_scenario(monkeypatch, "build_kripke_from_runtime")
    found, pending = set(), set()
    for scenario in el_api._SCENARIO_BUILDERS:
        rt = _quiet(el_api._new_runtime, scenario)
        monkeypatch.setattr(el_api, "_active_scenario", scenario)
        monkeypatch.setattr(el_api, "_runtime", rt)
        declared = {el.name: el for el in rt._spec.elements
                    if type(el).__name__ == "DeonticToken" and el.kind == "burden"}
        live = {t.token_name: t for t in rt.current_state().tokens if t.kind == "burden"}
        for mode, duties in (("spec", declared), ("hybrid", live)):
            for name, duty in duties.items():
                if _status(name, mode).status == ACTIVATION:
                    found.add((scenario, mode, name))
                if duty.state == "pending" and not declared[name].triggered_by:
                    pending.add((scenario, mode, name, duty.discharge_mode or "eventual"))
    assert found == set()
    # Why: every pending duty with no trigger in them is eventual.
    assert {mode for *_, mode in pending} == {"eventual"}
