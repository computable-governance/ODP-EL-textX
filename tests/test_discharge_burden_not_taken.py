"""
Layer 3 — discharge_burden() records work only on a burden somebody has
taken (2.6.0-4). A claimable or lapsed copy is left as it is; if every copy
is claimable or lapsed the call is refused and no time passes. The FHIR
Procedure and MedicationDispense handlers and routes answer 'blocked', also
when the engine refuses a standing duty.
"""
import pytest

from el_parser import parse_string
from el_runtime import Runtime
from fhir_event_handler import handle_medication_dispense_event, handle_procedure_event

_POOL = """
enterprise specification PoolByJoining
party PathologistA
party PathologistB
party PathologistC
burden reportDuty { for_action: "writeReport" state: claimable deadline: "60 minutes" }
community Lab {
    objective: "Each report is written"
    on_join pathologist transfer reportDuty
    PathologistA fills pathologist
    PathologistB fills pathologist
    PathologistC fills pathologist
    role pathologist { instances: 3 action writeReport { actor: pathologist } }
}
"""

_STANDING = """
enterprise specification StandingDuty
party Insurer { holds reportDuty }
burden reportDuty { standing keeps: "cover" >= 5 state: active }
community Lab { objective: "Cover is kept" }
"""

_OFFER_A, _OFFER_B = "providerAClaimBurden", "providerBClaimBurden"

_PROCEDURE = {"id": "event-1", "status": "completed",
              "basedOn": [{"reference": "ServiceRequest/401"}]}
_DISPENSE = {"id": "event-1", "status": "completed",
             "authorizingPrescription": [{"reference": "MedicationRequest/401"}]}
_FHIR = [
    pytest.param(handle_procedure_event, _PROCEDURE, id="procedure"),
    pytest.param(handle_medication_dispense_event, _DISPENSE, id="dispense"),
]
_ROUTES = [
    pytest.param("procedure_event", _PROCEDURE, id="procedure"),
    pytest.param("medication_dispense_event", _DISPENSE, id="dispense"),
]


def _runtime(text, burden="reportDuty"):
    result = parse_string(text.replace("reportDuty", burden), validate=True)
    assert result.ok, result.errors
    return Runtime.build_from_spec(result.model)


def _claiming_runtime():
    import el_api
    return el_api._SCENARIO_BUILDERS["erequesting_claiming"]()


def _copies(rt, burden="reportDuty"):
    return {t.holder: t.state for t in rt.current_state().tokens if t.token_name == burden}


def _assert_refused(rt, call):
    """The call is refused and changes neither a token nor the time."""
    before = rt.current_state()
    record = call()
    assert record.outcome == "blocked"
    assert (record.discharged, record.effects, record.token_events) == ((), (), ())
    assert rt.current_state().tokens == before.tokens
    assert rt.current_state().tick == before.tick
    return record


def test_an_open_offer_is_refused_and_stays_open():
    rt = _claiming_runtime()
    record = _assert_refused(rt, lambda: rt.discharge_burden(_OFFER_B))
    assert record.actor_name == "system"
    assert record.reason == (f"nobody has taken '{_OFFER_B}', so there is no work to record: "
                             "'DiagnosticProviderB' holds it claimable")
    assert rt.claim(_OFFER_B, "DiagnosticProviderB").outcome == "ok"


def test_a_lapsed_offer_is_refused_and_the_claimed_one_is_recorded():
    rt = _claiming_runtime()
    rt.claim(_OFFER_A, "DiagnosticProviderA")
    record = _assert_refused(rt, lambda: rt.discharge_burden(_OFFER_B))
    assert record.reason.endswith("'DiagnosticProviderB' holds it lapsed")
    record = rt.discharge_burden(_OFFER_A)
    assert (record.outcome, record.discharged) == ("ok", (_OFFER_A,))
    assert _copies(rt, _OFFER_B) == {"DiagnosticProviderB": "lapsed"}


def test_three_unclaimed_copies_are_refused_naming_each_holder():
    rt = _runtime(_POOL)
    record = _assert_refused(rt, lambda: rt.discharge_burden("reportDuty"))
    for holder in ("PathologistA", "PathologistB", "PathologistC"):
        assert f"'{holder}' holds it claimable" in record.reason


def test_only_the_claimed_copy_is_discharged_and_its_holder_is_named():
    rt = _runtime(_POOL)
    rt.claim("reportDuty", "PathologistB")
    record = rt.discharge_burden("reportDuty")
    assert (record.outcome, record.actor_name) == ("ok", "PathologistB")
    assert record.effects == ("discharged burden 'reportDuty' (holder(s): PathologistB)",)
    assert [(e.holder, e.event) for e in record.token_events] == [("PathologistB", "discharged")]
    assert _copies(rt) == {"PathologistA": "claimable", "PathologistB": "discharged",
                           "PathologistC": "claimable"}


def test_a_repeated_report_is_ok_and_leaves_the_open_offers():
    rt = _runtime(_POOL)
    rt.claim("reportDuty", "PathologistB")
    rt.advance("writeReport", "PathologistB")
    before = _copies(rt)
    record = rt.discharge_burden("reportDuty")
    assert (record.outcome, record.discharged, record.effects) == ("ok", (), ())
    assert record.actor_name == "PathologistB"   # who did the work, not the first copy's holder
    assert _copies(rt) == before
    assert sorted(before.values()) == ["claimable", "claimable", "discharged"]


@pytest.mark.parametrize("handler, event", _FHIR)
def test_fhir_handler_answers_blocked_for_an_unclaimed_duty(handler, event):
    rt = _runtime(_POOL, "Id401Obligation")
    before = _copies(rt, "Id401Obligation")
    result = handler(event, rt)
    assert result.action_taken == "blocked"
    assert "nobody has taken 'Id401Obligation'" in result.message
    assert result.burden_name == "Id401Obligation"
    assert result.transition.outcome == "blocked"
    assert _copies(rt, "Id401Obligation") == before


@pytest.mark.parametrize("handler, event", _FHIR)
def test_fhir_handler_answers_blocked_for_a_standing_duty(handler, event):
    """Before, a refusal was reported as 'already_discharged'."""
    rt = _runtime(_STANDING, "Id401Obligation")
    result = handler(event, rt)
    assert result.action_taken == "blocked"
    assert "is a standing duty" in result.message
    assert _copies(rt, "Id401Obligation") == {"Insurer": "active"}


@pytest.mark.parametrize("route, event", _ROUTES)
def test_fhir_route_answers_blocked_with_the_unchanged_world(monkeypatch, route, event):
    import el_api
    rt = _runtime(_POOL, "Id401Obligation")
    monkeypatch.setattr(el_api, "_runtime", rt)
    monkeypatch.setattr(el_api, "_active_community", "Lab")
    response = getattr(el_api, route)(event)
    assert (response.action_taken, response.outcome) == ("blocked", "blocked")
    assert response.burden_name == "Id401Obligation"
    assert response.effects == []
    assert "nobody has taken" in response.message
    assert response.updated_world is not None
    assert set(_copies(rt, "Id401Obligation").values()) == {"claimable"}
