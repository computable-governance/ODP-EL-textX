"""
2.6.0-7 and 2.6.0-8 — answers the status route withholds because the model cannot
support them (parity rows R37 and R38).

2.6.0-7, a computed `compelled: true` becomes null:
- a duty only on offer (nobody has to claim it);
- a duty beside a strict one that is on offer, superseded or lapsed (the model stops
  time for it, the engine does not);
- a duty with an open alternative in an any_discharged group (it is superseded when the
  alternative is done first).

2.6.0-8, hybrid mode, on a superseded or lapsed duty: a computed `true` becomes null,
for `compelled` and for `detectable`. The model reads such a duty as pending; the engine
lets nobody discharge it.

A computed `false` always stays. Each case is checked against the engine, and controls
show that a right `true` is still given.
"""
import contextlib
import io

import pytest

import el_api
from el_engine import grant_token, token_from_spec
from el_parser import parse_string
from el_runtime import Runtime


CLAIM = "claim of the burden: not modelled"
CLOCK = "time passing beside a strict duty not in force: not modelled"
ALTERNATIVE = "alternative duty done first: not modelled"
CLOSED = "superseded or lapsed duty: not modelled"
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
    def run(text):
        path = tmp_path / "probe.el"
        path.write_text(text, encoding="utf-8")
        result = _quiet(parse_string, text, validate=False)
        assert result.ok, result.errors
        state = _quiet(Runtime.build_from_spec, result.model).current_state()
        for name, holder in (("takeA", "SupplierA"), ("takeB", "SupplierB"), ("other", "Clerk")):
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
