"""
2.6.0-7, 2.6.0-8 and the declared strict duty — answers the status route withholds because
the model cannot support them (parity rows R37, R38 and R8).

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


def _build_once_per_scenario(monkeypatch, name):
    """The route builds the model again for each duty asked about; keep the first."""
    build, models = getattr(el_api, name), {}

    def once(source, **kwargs):
        if el_api._active_scenario not in models:
            models[el_api._active_scenario] = build(source, **kwargs)
        return models[el_api._active_scenario]
    monkeypatch.setattr(el_api, name, once)


def test_shipped_scenarios_withheld_for_this_reason(monkeypatch):
    _build_once_per_scenario(monkeypatch, "build_kripke_model")
    _build_once_per_scenario(monkeypatch, "build_kripke_from_runtime")
    found = set()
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
            found |= {(scenario, mode, name) for name in names[mode]
                      if _status(name, mode).status == DECLARED}
    assert found == {(scenario, mode, "refusalRecordBurden")
                     for scenario in ("external_agent_access", "public_data_portal")
                     for mode in MODES}
