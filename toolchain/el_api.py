"""
el_api.py
=========
Agent-facing coordination query API (Layer 3/4 bridge).

Endpoints implemented:
  GET /actors/{actor_name}/available-actions
  GET /communities/{community_name}/objective-reachable
  GET /communities/{community_name}/objective-score
  GET /obligations/{token_name}/status
  GET /tokens/{token_name}/governance
  POST /authorizations/{authorization_name}/revoke
  POST /fhir/consent-events
  GET /kripke/witness

Design reference: coordination_design_note_v3.md §9 (agent-facing query surface)
Standard reference: ISO/IEC 15414:2015 §6.4, §6.6, Annex C
"""

from __future__ import annotations

import dataclasses
import sys
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

_HERE = Path(__file__).resolve().parent
_REPO_ROOT = _HERE.parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from el_engine import (
    enroll, enroll_role_fillers, grant_token, initial_state, token_from_spec, TransitionRecord,
)
from el_engine import _embargo_coverage, _embargo_covers  # AM-102
from el_engine import _role_refusal  # AM-114
from el_engine import _declaration_action_names  # AM-115
from el_engine import _declaration_actions
from el_engine import DeadlineClock, not_judged_date_burdens  # 2.1.0-9
from el_engine import discharging_actions, precondition_text  # 2.1.0-14
from el_engine import _standing_names  # 2.1.0-20
from el_engine import _permit_usable  # 2.5.0-1
from el_engine import deadline_text, _has_date_shape, _has_deadline_magnitude, _spec_token  # 2.5.0-1
from el_engine import _build_any_discharged_groups, _build_obligation_descriptors  # 2.6.0-6, 2.6.0-7
from el_kripke import (
    ObligationState,
    build_kripke_from_runtime,
    build_kripke_model,
    extract_witness_path,
    find_normative_policies_for_token,
)
from el_parser import parse
from el_runtime import Runtime
from fhir_event_handler import (
    handle_consent_event,
    handle_medication_dispense_event,
    handle_procedure_event,
    PATIENT_DATA_AUTHORIZATION,
)
from fhir_mapper import EncounterContext


# ── Runtime initialisation ────────────────────────────────────────────────────

_SCENARIO = _REPO_ROOT / "scenarios" / "gp_referral" / "gp_referral_scenario.el"
_KRIPKE_HORIZON = 10


def _resolve_deadline_scale(deadline_scale: Optional[int]) -> int:
    """AM-110/AM-111: the k for a request — the caller's deadline_scale if
    given (400 below 1), else the active scenario's configured k
    (_SCENARIO_DEADLINE_SCALE)."""
    if deadline_scale is None:
        return _SCENARIO_DEADLINE_SCALE.get(_active_scenario, 1)
    if deadline_scale < 1:
        raise HTTPException(
            status_code=400,
            detail=f"deadline_scale must be an integer >= 1, got {deadline_scale}.",
        )
    return deadline_scale


def _serialize_path(path: Optional[list]) -> Optional[List[PathStep]]:
    if not path:
        return None
    return [
        PathStep(
            step=world.step,
            label=label,
            obligation_states={k: v.name for k, v in world.obligation_dict().items()},
            actor_states={k: v.name for k, v in world.actor_dict().items()},
        )
        for world, label in path
    ]


def _build_gp_referral_runtime() -> Runtime:
    """
    Parse the GP-referral scenario and initialise a Runtime with actors enrolled
    and tokens granted to their actual holders.

    build_from_federation() is not used: ReferralFederation's members are
    Community elements, not Domain elements, so its actor-collection step
    produces nothing and no tokens are granted. build_from_spec() has a
    documented gap for Commitment/Delegation-assigned tokens. We enrol
    explicitly, matching the scenario's accountability structure.

    Role assignments:
      GPClinician fills gpClinicianRole (declared at GPPracticeCommunity line 250;
        confirmed against the file — no explicit fills_role declaration exists,
        only assignment_policy requirements and on_join/on_leave effects).
      SpecialistClinician fills specialistRole (declared at SpecialistCommunity
        line 319; same gap — no fills_role declaration, inferred from holds +
        delegated_from + assignment_policy).
      SpecialistAIAgent does not fill a community role; it is delegated_from
        SpecialistClinician (AM-30b) and receives
        patientRecordAccessPermitByAuthorization directly, matching
        patientDataAuthorization.to_agent in the scenario (AM-31b split the
        permit; SpecialistClinician separately receives
        patientRecordAccessPermitByRole below).
      GPPracticeParty and SpecialistParty are parties (principals), not role-fillers.

    Token grants:
      GPClinician         — referralInitiationBurden, clinicalHandoverBurden
      SpecialistParty     — assessmentSchedulingBurden
      SpecialistClinician — referralResponseBurden, patientRecordAccessPermitByRole
      SpecialistAIAgent   — patientRecordAccessPermitByAuthorization

    NOTE: the actor name string literals below are hardcoded, not resolved
    against `spec` — they must be kept in sync by hand with
    scenarios/gp_referral/gp_referral_scenario.el whenever its party/agent
    declarations change. This is the model/runtime drift CLAUDE.md §6.1
    warns against ("two parallel representations of the standard that have
    to be kept in sync manually"). AM-30b (2026-07-02) is the first time
    this drift actually occurred, when SpecialistClinicianAgent was renamed
    to SpecialistClinician in the scenario file without this builder being
    updated at the same time.
    """
    result = parse(_SCENARIO, validate=False)
    if not result.ok:
        raise RuntimeError(f"GP-referral parse failed: {result.errors}")

    spec = result.model
    state = initial_state()

    state = enroll(state, "GPPracticeParty")
    state = enroll(state, "GPClinician",         role_name="gpClinicianRole")
    state = enroll(state, "SpecialistParty")
    state = enroll(state, "SpecialistClinician",  role_name="specialistRole")
    state = enroll(state, "SpecialistAIAgent")
    state, _ = enroll_role_fillers(state, spec)  # AM-114: none stated in this scenario

    for token_name, holder in [
        ("referralInitiationBurden",   "GPClinician"),
        ("clinicalHandoverBurden",     "GPClinician"),
        ("assessmentSchedulingBurden", "SpecialistParty"),
        ("referralResponseBurden",              "SpecialistClinician"),
        ("patientRecordAccessPermitByRole",     "SpecialistClinician"),
        ("patientRecordAccessPermitByAuthorization", "SpecialistAIAgent"),
    ]:
        state = grant_token(state, token_from_spec(spec, token_name, holder, state.tick))

    return Runtime(state, spec)


_EREFERRAL_SCENARIO = _REPO_ROOT / "scenarios" / "ereferral" / "ereferral_model.el"


def _build_ereferral_runtime() -> Runtime:
    """
    Parse the eReferral scenario and initialise a Runtime with actors enrolled
    and tokens granted to their actual holders.

    Role assignments:
      GPClinician fills referringClinicianRole
      SpecialistClinician fills referredToSpecialistRole
      SpecialistAIAgent fills aiExaminationRole

    Token grants:
      GPClinician         — referralBurden (strict)
      SpecialistClinician — examinationBurden (eventual)
      SpecialistAIAgent   — aiExaminationBurden (eventual),
                            patientRecordAccessPermit
    """
    result = parse(_EREFERRAL_SCENARIO, validate=False)
    if not result.ok:
        raise RuntimeError(f"eReferral parse failed: {result.errors}")

    spec = result.model
    state = initial_state(spec)   # 2.1.0-4: seeds policy_values

    state = enroll(state, "GPPractice")
    state = enroll(state, "GPClinician",         role_name="referringClinicianRole")
    state = enroll(state, "SpecialistPractice")
    state = enroll(state, "SpecialistClinician",  role_name="referredToSpecialistRole")
    state = enroll(state, "SpecialistAIAgent",    role_name="aiExaminationRole")
    state, _ = enroll_role_fillers(state, spec)  # AM-114: none stated in this scenario

    for token_name, holder in [
        ("referralBurden",            "GPClinician"),
        ("acknowledgementBurden",     "SpecialistClinician"),
        ("examinationBurden",         "SpecialistClinician"),
        ("aiExaminationBurden",       "SpecialistAIAgent"),
        ("patientRecordAccessPermit", "SpecialistAIAgent"),
    ]:
        state = grant_token(state, token_from_spec(spec, token_name, holder, state.tick))

    return Runtime(state, spec)


_REFERRAL_SCENARIO = _REPO_ROOT / "scenarios" / "referral" / "referral_scenario.el"
_EREQUESTING_CLAIMING_SCENARIO = _REPO_ROOT / "scenarios" / "erequesting_claiming" / "erequesting_claiming_scenario.el"


def _build_referral_runtime(encounter_context: Optional[EncounterContext] = None) -> Runtime:
    """
    Parse the unified referral scenario (candidate reference scenario,
    scenarios/README.md) and initialise a Runtime with actors enrolled and
    tokens granted to their actual holders.

    Two actors fill TWO roles each, in different communities simultaneously
    (GPClinician: standing gpClinicianRole in GPPracticeCommunity + episode
    referringRole in ReferralEpisodeCommunity; SpecialistClinician: standing
    specialistRole in SpecialistPracticeCommunity + episode referredToRole).
    Patient fills THREE roles concurrently (patientRole in both standing
    communities, episodePatientRole in the episode) — confirmed safe:
    get_available_actions() below works purely off token.holder, never
    role_name, so multiple ActorState entries per actor_name do not
    interfere with any existing endpoint.

    Role assignments:
      GPClinician         fills gpClinicianRole (GPPracticeCommunity, standing)
                          and referringRole (ReferralEpisodeCommunity, episode)
      SpecialistClinician fills specialistRole (SpecialistPracticeCommunity,
                          standing) and referredToRole (ReferralEpisodeCommunity,
                          episode)
      SpecialistAIAgent   fills aiExaminationRole (ReferralEpisodeCommunity)
      Patient             fills patientRole in BOTH standing communities and
                          episodePatientRole (ReferralEpisodeCommunity)
      GPPractice is a party (principal), not a role-filler. SpecialistPractice
      fills practiceOversightRole (SpecialistPracticeCommunity, standing) —
      its own organisational escalation/notification role, distinct from
      specialistRole (SpecialistClinician's clinical membership). Added
      2026-08-20 so notify_gp_of_non_response has a role to attach to
      (§6.3/§7.8.1 — an Action only exists inside a RoleDecl; see
      docs/CONCEPTS_INDEX.md's role-attachment conformance-check finding).

    Token grants:
      GPClinician         — referralInitiationBurden, clinicalHandoverBurden
      SpecialistClinician — referralResponseBurden, assessmentSchedulingBurden,
                            patientRecordAccessPermitByRole
      SpecialistAIAgent   — patientRecordAccessPermitByAuthorization,
                            aiExaminationBurden

    NOTE: same drift risk as the other two builders (CLAUDE.md §6.1) — these
    actor/token name string literals must be kept in sync by hand with
    scenarios/referral/referral_scenario.el. Covered by
    tests/test_scenario_builders.py once registered below.

    NOTE: ReferralNetworkFederation (the standing federation) has no
    satisfaction condition declared — objective-reachable will correctly
    report has_satisfaction_condition=False for it, not a failure.
    ReferralEpisodeCommunity does have one (all_discharged(referralBurdenGroup)).

    encounter_context: optional [R26-R29] grounding from a FHIR Encounter
    (see fhir_mapper.extract_encounter_context). When provided,
    referring_practitioner/gp_practice below are taken from it instead of
    the "GPClinician"/"GPPractice" scenario defaults — grounding the GP
    side of the referral only; SpecialistClinician, SpecialistAIAgent,
    SpecialistPractice, and Patient are unaffected (Encounter scopes the
    referring/GP side per R26-R29, not the specialist side).
    """
    result = parse(_REFERRAL_SCENARIO, validate=False)
    if not result.ok:
        raise RuntimeError(f"Referral scenario parse failed: {result.errors}")

    spec = result.model
    state = initial_state(spec)   # 2.1.0-4: seeds policy_values

    referring_practitioner = (
        encounter_context.referring_practitioner if encounter_context
        else "GPClinician"
    )
    gp_practice = (
        encounter_context.gp_practice if encounter_context
        else "GPPractice"
    )

    state = enroll(state, gp_practice)
    state = enroll(state, referring_practitioner, role_name="gpClinicianRole")
    state = enroll(state, referring_practitioner, role_name="referringRole")
    state = enroll(state, "SpecialistPractice",  role_name="practiceOversightRole")
    state = enroll(state, gp_practice, role_name="gpPracticeOversightRole")
    state = enroll(state, "SpecialistClinician", role_name="specialistRole")
    state = enroll(state, "SpecialistClinician", role_name="referredToRole")
    state = enroll(state, "SpecialistAIAgent",   role_name="aiExaminationRole")
    state = enroll(state, "Patient",             role_name="patientRole")
    state = enroll(state, "Patient",             role_name="episodePatientRole")
    state, _ = enroll_role_fillers(state, spec)  # AM-114: none stated in this scenario

    for token_name, holder in [
        ("referralInitiationBurden",   referring_practitioner),
        ("clinicalHandoverBurden",     referring_practitioner),
        ("referralResponseBurden",     "SpecialistClinician"),
        ("assessmentSchedulingBurden", "SpecialistClinician"),
        ("patientRecordAccessPermitByRole",          "SpecialistClinician"),
        ("patientRecordAccessPermitByAuthorization", "SpecialistAIAgent"),
        ("aiExaminationBurden",        "SpecialistAIAgent"),
    ]:
        state = grant_token(state, token_from_spec(spec, token_name, holder, state.tick))

    return Runtime(state, spec)


# Scenario registry — maps scenario name to its builder function
def _build_erequesting_claiming_runtime() -> Runtime:
    """
    Parse erequesting_claiming_scenario.el (AM-60-63) and initialise a
    Runtime with both diagnostic providers enrolled and both claim burdens
    granted, states pulled from the spec's own DeonticToken declarations
    via token_from_spec() (both 'claimable' in the .el file) — matching
    the other three builders' pattern exactly, not hand-duplicated.

    NOTE: same drift risk as the other three builders (CLAUDE.md §6.1) —
    these actor/token name string literals must be kept in sync by hand
    with scenarios/erequesting_claiming/erequesting_claiming_scenario.el.
    Covered by tests/test_scenario_builders.py once registered below.
    """
    result = parse(_EREQUESTING_CLAIMING_SCENARIO, validate=False)
    if not result.ok:
        raise RuntimeError(f"erequesting_claiming parse failed: {result.errors}")

    spec = result.model
    state = initial_state(spec)   # 2.1.0-4: seeds policy_values

    state = enroll(state, "DiagnosticProviderA", role_name="eligibleProviderA")
    state = enroll(state, "DiagnosticProviderB", role_name="eligibleProviderB")
    state, _ = enroll_role_fillers(state, spec)  # AM-114: none stated in this scenario

    for token_name, holder in [
        ("providerAClaimBurden", "DiagnosticProviderA"),
        ("providerBClaimBurden", "DiagnosticProviderB"),
    ]:
        state = grant_token(state, token_from_spec(spec, token_name, holder, state.tick))

    return Runtime(state, spec)


_PUBLIC_DATA_PORTAL_SCENARIO = _REPO_ROOT / "scenarios" / "terms_of_engagement" / "public_data_portal_scenario.el"
_EXTERNAL_AGENT_ACCESS_SCENARIO = _REPO_ROOT / "scenarios" / "terms_of_engagement" / "external_agent_access_scenario.el"

# AM-114: the role fillers come from each scenario's `fills` statements,
# enrolled through join_role(), whose on_join transfers grant the agent's two
# embargoes in their declared states. Listed here: the parties that fill no
# role, and the grants that follow the Commitment/Delegation/Authorization
# chains (build_from_spec() makes none of these; no `holds` in bodies).
_PUBLIC_DATA_PORTAL_ACTORS = ["DataAgency"]
_PUBLIC_DATA_PORTAL_GRANTS = [
    ("refusalRecordBurden", "AgencyGateway"),
    ("refusalReviewBurden", "AgencySecurityContact"),
    ("incidentNotificationBurden", "AgentOperator"),
    ("publishedDatasetReadPermit", "ExternalAIAgent"),
    ("aggregateQueryPermit", "ExternalAIAgent"),
    ("violationDeclarationPermit", "AgencyViolationWatchdog"),  # AM-115
]
_EXTERNAL_AGENT_ACCESS_ACTORS = ["ProviderOrg"]
_EXTERNAL_AGENT_ACCESS_GRANTS = [
    ("refusalRecordBurden", "ProviderAPIGateway"),
    ("refusalReviewBurden", "ProviderSecurityContact"),
    ("incidentNotificationBurden", "VendorOrg"),
    ("serviceRequestSubmitPermit", "VendorReferralAgent"),
    ("patientLookupPermit", "VendorReferralAgent"),
    ("violationDeclarationPermit", "ProviderViolationWatchdog"),  # AM-115
]


def _terms_of_engagement_runtime(path, spec, actors, grants) -> Runtime:
    if spec is None:
        result = parse(path, validate=False)
        if not result.ok:
            raise RuntimeError(f"{path.name} parse failed: {result.errors}")
        spec = result.model
    state = initial_state(spec)   # 2.1.0-4: seeds policy_values
    for actor in actors:
        state = enroll(state, actor)
    state, _ = enroll_role_fillers(state, spec)
    for token, holder in grants:
        state = grant_token(state, token_from_spec(spec, token, holder, 0))
    return Runtime(state, spec)


def _build_public_data_portal_runtime(spec=None) -> Runtime:
    """AM-112: the public data portal terms-of-engagement scenario, all five
    actors enrolled, every token granted at tick 0. `spec` lets tests reuse
    an already-parsed model; the API parses the file."""
    return _terms_of_engagement_runtime(_PUBLIC_DATA_PORTAL_SCENARIO, spec,
                                        _PUBLIC_DATA_PORTAL_ACTORS, _PUBLIC_DATA_PORTAL_GRANTS)


def _build_external_agent_access_runtime(spec=None) -> Runtime:
    """AM-112: the external agent access terms-of-engagement scenario; as
    _build_public_data_portal_runtime."""
    return _terms_of_engagement_runtime(_EXTERNAL_AGENT_ACCESS_SCENARIO, spec,
                                        _EXTERNAL_AGENT_ACCESS_ACTORS, _EXTERNAL_AGENT_ACCESS_GRANTS)


_SCENARIO_BUILDERS = {
    "gp_referral": _build_gp_referral_runtime,
    "ereferral":   _build_ereferral_runtime,
    "referral":    _build_referral_runtime,
    "erequesting_claiming": _build_erequesting_claiming_runtime,
    "public_data_portal": _build_public_data_portal_runtime,
    "external_agent_access": _build_external_agent_access_runtime,
}

# AM-111: each scenario's configured deadline scale factor k (AM-110), the
# default for the endpoints that report k (GET /obligations/{token}/status,
# GET /kripke/witness); their deadline_scale query parameter overrides it.
# Stated here, never derived at runtime: the values are what
# el_kripke.suggest_deadline_scale(spec, _KRIPKE_HORIZON) gave when one step
# became one minute (AM-111), so every deadline fits below the horizon.
# Update deliberately when a scenario's deadlines change. Every other
# endpoint builds at k = 1.
_SCENARIO_DEADLINE_SCALE = {
    "gp_referral": 2240,          # "14 days" = 20160 steps → 9
    "ereferral":   1,             # no deadline with a magnitude
    "referral":    2240,          # "14 days" = 20160 steps → 9
    "erequesting_claiming": 27,   # "4 hours" = 240 steps → 9
    "public_data_portal": 480,    # "72 hours" = 4320 steps → 9
    "external_agent_access": 480, # "72 hours" = 4320 steps → 9
}
assert set(_SCENARIO_DEADLINE_SCALE) == set(_SCENARIO_BUILDERS)

# 2.1.0-9: each scenario's DeadlineClock (one fixed UTC offset), or None.
# Without a clock a date deadline is never judged: POST /check-violations
# reports it under not_judged. No shipped scenario has a date deadline, so
# none has a clock.
_SCENARIO_CLOCK: Dict[str, Optional[DeadlineClock]] = {
    "gp_referral": None,
    "ereferral":   None,
    "referral":    None,
    "erequesting_claiming": None,
    "public_data_portal": None,
    "external_agent_access": None,
}
assert set(_SCENARIO_CLOCK) == set(_SCENARIO_BUILDERS)


def _new_runtime(name: str) -> Runtime:
    """2.1.0-9: the scenario's runtime, with its clock (if any)."""
    runtime = _SCENARIO_BUILDERS[name]()
    runtime._clock = _SCENARIO_CLOCK[name]
    return runtime

# Scenario registry — maps scenario name to its .el file path, for
# spec-only mode (build_kripke_model over the parsed model directly,
# no live Runtime). _SCENARIO/_EREFERRAL_SCENARIO/_REFERRAL_SCENARIO are
# the same path constants each builder above already parses from.
_SCENARIO_PATHS = {
    "gp_referral": _SCENARIO,
    "ereferral":   _EREFERRAL_SCENARIO,
    "referral":    _REFERRAL_SCENARIO,
    "erequesting_claiming": _EREQUESTING_CLAIMING_SCENARIO,
    "public_data_portal": _PUBLIC_DATA_PORTAL_SCENARIO,
    "external_agent_access": _EXTERNAL_AGENT_ACCESS_SCENARIO,
}

# Active scenario name and community name for objective queries
_active_scenario: str = "referral"
_active_community: str = "ReferralEpisodeCommunity"

_runtime = _new_runtime("referral")

# Board-display side-store (AM-34 follow-up): fhir_provenance is stamped onto
# ConsentEventResponse per-call but never persisted on WorldState/TokenInstance
# (TokenInstance is a fixed-field frozen dataclass — see el_engine.py). Keyed
# by embargo token_name so GET /debug/tokens can surface which revocation, if
# any, was FHIR-triggered. Reset alongside _runtime in reset_runtime() /
# switch_scenario().
_fhir_provenance_by_token: Dict[str, str] = {}


# ── FastAPI application ───────────────────────────────────────────────────────

app = FastAPI(
    title="ODP-EL Agent Coordination API",
    description=(
        "Read-only coordination query endpoints for agents operating under "
        "ODP Enterprise Language governance (ISO/IEC 15414:2015)."
    ),
    version="2.7.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Response models ───────────────────────────────────────────────────────────

class AvailableAction(BaseModel):
    action: str
    reason: str            # "obligated" | "obligated_blocked" (AM-103) |
                           # "obligated_not_role" (AM-114) | "permitted"
    token: str             # burden or permit name that makes this action available
    deadline: Optional[str] = None


class AvailableActionsResponse(BaseModel):
    actor: str
    available_actions: List[AvailableAction]


class ObjectiveReachableResponse(BaseModel):
    community: str
    objective_reachable: bool
    has_satisfaction_condition: bool  # False means spec declares no condition; EF result is vacuously false
    worlds_checked: int
    proposition: str   # "objective_satisfied:<community_name>"
    modal_operator: str  # always "EF"
    horizon: int


class PathStep(BaseModel):
    step: int
    label: str
    obligation_states: Dict[str, str]
    actor_states: Dict[str, str]


class ObligationStatusResponse(BaseModel):
    token_name: str
    holder: str
    chain: List[str]
    obligation_text: str
    # 2.1.0-20: null for a standing duty (the verifier does not model it).
    # 2.5.0-1: null for a strict burden any of whose discharging actions needs
    # a permit with a duration or date limit (the model has no permit time, R28).
    # 2.5.0-2: null for one whose permit a violation response suspends or expires (R31).
    # 2.6.0-6 to 2.6.0-8: null in the cases of _reported_answers() (R36 to R38);
    # `detectable` can be null there too.
    # Null too, when computed true, for a strict burden that an action can declare
    # violated, for an eventual burden beside such a strict one (R8), and for a
    # strict burden that is pending with no trigger (R37).
    compelled: Optional[bool]     # AF satisfied — architecturally guaranteed
    detectable: Optional[bool]    # EF satisfied — possible on at least one path
    # AM-104: which property `compelled` reports — "AF" from w0, or
    # "AG(pending→AF)" (bounded response, AM-99a) for a triggered_by burden.
    modal_operator: str
    # AM-104: None, or why the verdict is false without a counterexample:
    # "not triggered within horizon" (bounded response only) / "not
    # resolved within horizon" (bounded response, and since AM-107 AF too:
    # the answer depends on what happens after the horizon). Never set
    # when compelled is True. When compelled is null: "standing duty: not
    # modelled" (2.1.0-20), "permit time limit: not modelled" (2.5.0-1),
    # "permit suspension or expiry by a response: not modelled" (2.5.0-2), one
    # of the five *_NOT_MODELLED texts of 2.6.0-6 to 2.6.0-8 (the one for a
    # superseded or lapsed burden is also set when only `detectable` is null),
    # "violation declaration of the burden: not modelled" (R8), "time passing
    # after a strict duty is declared violated: not modelled" (R8) or
    # "activation of the burden: not modelled" (R37).
    status: Optional[str] = None
    horizon: int                  # AM-104: steps explored beyond the anchored world
    # AM-110: deadline scale factor k the model was built with (1 = unscaled;
    # by default the active scenario's configured k, AM-111); path steps
    # after the anchored world are scaled, k unscaled steps each.
    deadline_scale: int = 1
    # AM-112: "hybrid" (anchored to the current runtime state) or "spec"
    # (static model of the active scenario's .el file, from its initial state).
    mode: str = "hybrid"
    worlds_checked: int
    # 2.1.0-14: the preconditions of the burden's discharging actions, as
    # "<action>: <precondition>". The verifier assumes they all hold; empty
    # when there are none.
    assumes_preconditions: List[str] = []
    # 2.1.0-20: true for a standing duty: its term end and breach are not in
    # the model, so status says "standing duty: not modelled" and no verdict
    # or path is given.
    standing: bool = False
    counterexample_path: Optional[List[PathStep]] = None  # present iff AF failed
    witness_path: Optional[List[PathStep]] = None          # present iff detectable


class NormativePolicyEnforcementInfo(BaseModel):
    mode: Optional[str] = None     # EnforcementMode: 'optimistic' | 'pessimistic' | None (unset)
    unpoliced: bool = False


class NormativePolicyInfo(BaseModel):
    name: str
    description: Optional[str] = None
    source: str                    # citation — mandatory on NormativePolicy
    url: Optional[str] = None      # AM-43 — optional link for the citation
    kind: str                      # legislation | regulation | standard | guideline | contractual
    enforcement: Optional[NormativePolicyEnforcementInfo] = None


class TokenGovernanceResponse(BaseModel):
    token_name: str
    governing_element: Optional[str] = None   # Community/Domain/Federation name, or None if unresolved
    normative_policies: List[NormativePolicyInfo]


class ScoredObligation(BaseModel):
    obligation: str
    state: str           # DISCHARGED | PENDING | VIOLATED | EXPIRED | SUPERSEDED | WAITING
    priority_weight: float


class ObjectiveScoreResponse(BaseModel):
    community: str
    objective_score: Optional[float]  # null when has_satisfaction_condition=false
    has_satisfaction_condition: bool
    breakdown: List[ScoredObligation]
    worlds_checked: int
    horizon: int


class AlternativeAction(BaseModel):
    action_label: str
    q_value: float
    immediate_reward: float
    v_star_successor: float


class RecommendedActionResponse(BaseModel):
    community: str
    current_world: dict
    recommended_action: str
    q_value: float
    immediate_reward: float
    v_star_successor: float
    alternatives: List[AlternativeAction]
    gamma: float


class ExecuteActionRequest(BaseModel):
    action_name: str
    facts: dict = {}


class ExecuteActionResponse(BaseModel):
    tick: int
    actor_name: str
    action_name: str
    outcome: str
    discharged: List[str]
    effects: List[str]
    violations: List[str]
    reason: Optional[str]
    updated_world: dict
    new_recommended_action: str
    new_q_value: float
    new_objective_score: float
    objective_reachable: bool


class RevokeAuthorizationResponse(BaseModel):
    tick: int
    authority: str                 # the party that revoked (auth.authority.name)
    authorization_name: str
    outcome: str
    effects: List[str]             # e.g. ["superseded permit 'X'", "activated embargo 'Y'"]
    updated_world: dict
    new_objective_score: float
    objective_reachable: bool


class ReinstateAuthorizationResponse(BaseModel):
    tick: int
    authority: str                 # the party that reinstated (auth.authority.name)
    authorization_name: str
    outcome: str
    effects: List[str]             # e.g. ["activated permit 'X'", "lifted embargo 'Y'"] — empty if already active
    updated_world: dict
    new_objective_score: float
    objective_reachable: bool


class CheckViolationsRequest(BaseModel):
    """2.1.0-21: optional body of POST /check-violations: the values the
    adapter reports for the standing duties' keeps conditions, as text
    ("25000000.00 AUD", "8.5%"). Not stored."""
    facts: dict = {}


class StandingVerdict(BaseModel):
    """2.1.0-21: one standing duty judged at this check."""
    token: str
    holder: str
    verdict: str     # kept | breached | met | not judged
    text: str        # the comparison, the end, or why it was not judged


class NotJudgedEntry(BaseModel):
    """2.1.0-9: an active eventual burden whose date deadline was not judged.
    2.5.0-1: or an active or pending permit whose date deadline was not judged."""
    token: str
    holder: str
    reason: str


class CheckViolationsResponse(BaseModel):
    tick: int
    outcome: str                   # 'violation' | 'ok'
    violations: List[str]          # Burden names transitioned to 'violated' this call
    effects: List[str]
    updated_world: dict
    new_objective_score: float
    objective_reachable: bool
    as_at: Optional[str] = None    # 2.1.0-9: the as_at used, ISO 8601, or null
    not_judged: List[NotJudgedEntry] = []   # 2.1.0-9: date deadlines not judged
    standing: List[StandingVerdict] = []    # 2.1.0-21: standing duties judged


class FireViolationResponsesResponse(BaseModel):
    tick: int
    fired: List[str]                # ViolationResponse names fired this call
    effects: List[str]
    updated_world: dict
    new_objective_score: float
    objective_reachable: bool


class AdvanceClockRequest(BaseModel):
    ticks: int


class AdvanceClockResponse(BaseModel):
    tick: int
    outcome: str
    effects: List[str]              # single line, e.g. "clock advanced 8 tick(s): 0 → 8"
    reason: Optional[str] = None    # set when outcome == 'blocked' (AM-49)
    updated_world: dict
    new_objective_score: float
    objective_reachable: bool


class ConsentEventResponse(BaseModel):
    fhir_consent_id: str
    fhir_status: str
    fhir_provenance: str
    action_taken: str              # "revoked" | "reinstated" | "already_active" | "already_expired" | "blocked" | "no_op"
    message: str                   # for "blocked", carries the engine's reason
    # populated unless action_taken == "no_op" (mirrors RevokeAuthorizationResponse)
    tick: Optional[int] = None
    authority: Optional[str] = None
    authorization_name: Optional[str] = None
    outcome: Optional[str] = None
    effects: Optional[List[str]] = None
    updated_world: Optional[dict] = None
    new_objective_score: Optional[float] = None
    objective_reachable: Optional[bool] = None


class ProcedureEventResponse(BaseModel):
    fhir_procedure_id: str
    fhir_status: str
    fhir_provenance: str
    action_taken: str              # "discharged" | "already_discharged" | "blocked" | "no_op" | "unknown_burden"
    message: str                   # for "blocked", carries the engine's reason
    # populated only when action_taken in ("discharged", "already_discharged",
    # "blocked") (mirrors ConsentEventResponse's gating — burden_name is only ever
    # derived for "unknown_burden" too, but is deliberately withheld here
    # as well, same as ConsentEventResponse withholds authorization_name
    # on its own no-op case; the derived name still appears in `message`)
    burden_name: Optional[str] = None
    tick: Optional[int] = None
    authority: Optional[str] = None
    outcome: Optional[str] = None
    effects: Optional[List[str]] = None
    updated_world: Optional[dict] = None
    new_objective_score: Optional[float] = None
    objective_reachable: Optional[bool] = None


class MedicationDispenseEventResponse(BaseModel):
    fhir_medication_dispense_id: str
    fhir_status: str
    fhir_provenance: str
    action_taken: str              # "discharged" | "already_discharged" | "blocked" | "no_op" | "unknown_burden"
    message: str                   # for "blocked", carries the engine's reason
    # populated only when action_taken in ("discharged", "already_discharged",
    # "blocked") — same gating as ProcedureEventResponse.
    burden_name: Optional[str] = None
    tick: Optional[int] = None
    authority: Optional[str] = None
    outcome: Optional[str] = None
    effects: Optional[List[str]] = None
    updated_world: Optional[dict] = None
    new_objective_score: Optional[float] = None
    objective_reachable: Optional[bool] = None


class ScenarioSwitchResponse(BaseModel):
    active_scenario: str
    community: str
    message: str


class ScenarioListResponse(BaseModel):
    available_scenarios: List[str]
    active_scenario: str
    active_community: str


# ── Endpoint 1: GET /actors/{actor_name}/available-actions ────────────────────

@app.get(
    "/actors/{actor_name}/available-actions",
    response_model=AvailableActionsResponse,
    summary="Return the actions an actor can take right now",
    description=(
        "Synthesises available actions from the actor's current permits, "
        "embargoes, and active obligations. Each entry is tagged 'obligated' "
        "(an active burden requires the action), 'obligated_not_role' (an active "
        "burden requires it, but the actor fills no role declaring the action, so "
        "the engine's Step 2 would refuse it — AM-114), 'obligated_blocked' (an "
        "active burden requires it, but an active embargo the actor holds covers "
        "it, so the engine's Step 5 would refuse it) or 'permitted' (an active "
        "permit within its time limit grants it, the actor fills a role "
        "declaring it, and no embargo blocks it). Reads directly from the current "
        "Layer 3 runtime state — no Kripke "
        "model is needed for this endpoint."
    ),
)
def get_available_actions(actor_name: str) -> AvailableActionsResponse:
    state = _runtime.current_state()

    # 404 if actor is not enrolled in the current runtime
    enrolled = {a.actor_name for a in state.actors}
    if actor_name not in enrolled:
        raise HTTPException(
            status_code=404,
            detail=f"Actor '{actor_name}' is not enrolled in the current runtime.",
        )

    # Collect the actor's active embargoes. Coverage follows el_engine.py's
    # Step 5 rule (AM-102, _embargo_coverage()): the Actions naming the
    # embargo via inhibited_by_embargo, else its for_action, else every action.
    active_embargoes = [
        tok for tok in state.tokens
        if tok.holder == actor_name and tok.kind == "embargo" and tok.state == "active"
    ]
    coverage = _embargo_coverage(_runtime._spec)

    def _is_embargoed(action_name: str) -> bool:
        return any(
            _embargo_covers(coverage, t.token_name, t.for_action, action_name)
            for t in active_embargoes
        )

    actions: List[AvailableAction] = []
    declaration_actions = _declaration_action_names(_runtime._spec)  # AM-115

    for tok in state.tokens:
        if tok.holder != actor_name:
            continue
        if tok.state != "active":
            continue
        if not tok.for_action:
            continue  # token carries no action association — nothing to surface

        # AM-114: the engine's Step 2 refuses an actor that fills no role
        # declaring the action (checked before the embargo, as in advance()).
        out_of_role = _role_refusal(_runtime._spec, state, actor_name, tok.for_action) is not None

        if tok.kind == "burden":
            # AM-103: an obligation whose action an embargo covers is kept,
            # marked blocked, so a stuck obligation stays visible; AM-114:
            # likewise one whose holder fills no role declaring its action.
            if out_of_role:
                reason = "obligated_not_role"
            elif _is_embargoed(tok.for_action):
                reason = "obligated_blocked"
            else:
                reason = "obligated"
            actions.append(AvailableAction(
                action=tok.for_action,
                reason=reason,
                token=tok.token_name,
                deadline=tok.deadline,
            ))
        elif tok.kind == "permit":
            # AM-114: a permit whose action the holder may not perform (no
            # role declaring it) is omitted, like an embargoed one. AM-115:
            # so is a declaration permit — execute-action (advance()) refuses
            # a declaration; it is made through declare_violation().
            if tok.for_action in declaration_actions:
                continue
            # 2.5.0-1: an active permit past its time limit is not listed,
            # since the use check refuses it; a date-form limit is not judged
            # here, as at use.
            if (_permit_usable(tok, state.tick)
                    and not _is_embargoed(tok.for_action) and not out_of_role):
                actions.append(AvailableAction(
                    action=tok.for_action,
                    reason="permitted",
                    token=tok.token_name,
                    deadline=None,
                ))

    # Dedupe by action name. The specific cause this was written for
    # (scenario-builder pre-seed + grammar `create` effect both granting the
    # same burden to the same holder) is now fixed at the source — see the
    # idempotency guard in el_engine.py's `create` handler and the
    # 2026-08-20 CONCEPTS_INDEX.md finding. Kept deliberately as
    # defense-in-depth: any other path that grants the same (token_name,
    # holder) pair twice — e.g. a duplicated tuple in a builder's own
    # token-grant list, or build_from_federation()'s Commitment/Delegation
    # auto-grant walking reaching the same delegate twice — would still go
    # through this endpoint's token loop, not the create-effect guard.
    # First occurrence wins.
    seen_actions: set[str] = set()
    deduped: List[AvailableAction] = []
    for a in actions:
        if a.action in seen_actions:
            continue
        seen_actions.add(a.action)
        deduped.append(a)

    return AvailableActionsResponse(actor=actor_name, available_actions=deduped)


# ── Endpoint 2: GET /communities/{community_name}/objective-reachable ─────────

@app.get(
    "/communities/{community_name}/objective-reachable",
    response_model=ObjectiveReachableResponse,
    summary="Check whether a community's objective is still reachable from current runtime state",
    description=(
        "Builds a Kripke model anchored to the current Layer 3 runtime state "
        "(hybrid mode: build_kripke_from_runtime) and runs EF on "
        "objective_satisfied:<community_name>. Returns whether the community's "
        "declared satisfaction condition can still be met on at least one future "
        "path from here. has_satisfaction_condition=false means the spec declares "
        "no SatisfactionCondition for this community — the EF result is vacuously "
        "false, not a reachability failure. 404 for an unknown community name."
    ),
)
def get_objective_reachable(community_name: str) -> ObjectiveReachableResponse:
    # Collect all declared community-type elements for 404 check
    known_communities = {
        el.name
        for el in _runtime._spec.elements
        if type(el).__name__ in ("Community", "Federation", "Domain")
    }
    if community_name not in known_communities:
        raise HTTPException(
            status_code=404,
            detail=f"Community '{community_name}' is not declared in the current spec.",
        )

    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)
    prop = f"objective_satisfied:{community_name}"
    has_condition = community_name in km.satisfaction_conditions
    reachable = km.EF(km.initial, prop)

    return ObjectiveReachableResponse(
        community=community_name,
        objective_reachable=reachable,
        has_satisfaction_condition=has_condition,
        worlds_checked=len(km.worlds),
        proposition=prop,
        modal_operator="EF",
        horizon=_KRIPKE_HORIZON,
    )


# ── Endpoint: GET /obligations/{token_name}/status ────────────────────────────

@app.get(
    "/obligations/{token_name}/status",
    response_model=ObligationStatusResponse,
    summary="Check whether an obligation is compelled (AF) or merely detectable (EF)",
    description=(
        "Builds a Kripke model anchored to the current Layer 3 runtime state "
        "and runs both check_obligation (AF) and check_permission (EF) on the "
        "named burden token. 'compelled' means the obligation is guaranteed to "
        "discharge on every possible future path — architecturally enforced, "
        "violation unreachable. 'detectable' means it can discharge on at "
        "least one path, but is not guaranteed — the system will observe "
        "failure if it happens, but cannot by itself prevent it. "
        "'modal_operator' names the property 'compelled' reports: 'AF' from "
        "the anchored world, or 'AG(pending→AF)' — the bounded response "
        "property — for a burden with triggered_by. 'status' is set when the "
        "verdict is false for lack of evidence rather than a counterexample: "
        "'not triggered within horizon' (bounded response) or 'not resolved "
        "within horizon' (either property, AM-107: some path reaches the "
        "horizon undischarged and none fails outright); 'compelled' is then "
        "false and 'counterexample_path' absent. A counterexample, when "
        "present, ends at a genuine failure (violation, dead end below the "
        "horizon, or cycle). 'horizon' is the number of steps explored beyond "
        "the anchored world. 'deadline_scale' (query, AM-110) builds the "
        "model with every enforceable deadline d scaled to ceil(d / k), so "
        "deadlines beyond the horizon become checkable; it defaults to the "
        "active scenario's configured k (AM-111) and the response reports "
        "the k used. 'mode' (AM-112): 'hybrid' (default) anchors the model "
        "to the current runtime state; 'spec' builds the static model of the "
        "active scenario's .el file (build_kripke_model), independent of "
        "the runtime, and the token is looked up among the spec's declared "
        "DeonticTokens instead of the runtime's; the response reports the "
        "mode used. 400 for an unknown mode. Only applies "
        "to burden-kind tokens (obligations); 400 for permit/embargo tokens, "
        "404 for an unknown token name. 2.1.0-14: 'assumes_preconditions' "
        "lists the preconditions of the actions that discharge the burden, "
        "as '<action>: <precondition>'. The verifier assumes they all hold: "
        "for a strict burden 'compelled' can be true while the engine "
        "refuses the discharge because a precondition is false or not "
        "established. Empty when there are none. 2.5.0-1: for a strict burden "
        "any of whose discharging actions requires a permit with a duration "
        "or date limit, in both modes and elapsed or not, 'compelled' is null "
        "and 'status' is 'permit time limit: not modelled': the model has no "
        "permit time, so it can offer a discharge the engine refuses. "
        "'detectable', 'modal_operator' and the paths stay as computed, so "
        "they can still show a refused path. 2.5.0-2: likewise, for a strict "
        "burden any of whose discharging actions requires a permit granted "
        "by an Authorization that any violation response names in suspends "
        "or expires, in both modes and whether or not the response has fired, "
        "'compelled' is null and 'status' is 'permit suspension or expiry by "
        "a response: not modelled': the verifier does not read these clauses. "
        "A permit named only in revokes is not covered. 2.7.0: five further "
        "cases, each with its own 'status'. Both answers are null for a burden "
        "that a violation response creates, that has another origin and that a "
        "delegation passes on ('second duty a violation response creates: not "
        "modelled'). A computed true is null, for either answer, on a "
        "superseded or lapsed burden in hybrid mode ('superseded or lapsed "
        "duty: not modelled'). A computed 'compelled' true is null for a "
        "burden only on offer ('claim of the burden: not modelled'), beside a "
        "strict burden on offer, superseded or lapsed ('time passing beside a "
        "strict duty not in force: not modelled'), and for a member of an "
        "any_discharged group with another member still open ('alternative "
        "duty done first: not modelled'). In these last four a computed false "
        "stays, and a burden already discharged keeps its answers. "
        "'witness_path' is absent when 'detectable' is null. 2.7.1: a computed "
        "'compelled' true is also null for a strict burden that some action in "
        "the specification declares violated (declares_violation_of), in both "
        "modes and whether or not the declaration would be accepted now "
        "('violation declaration of the burden: not modelled'): the model has "
        "no step for a declaration. It is null as well for an eventual burden "
        "beside such a strict burden that is neither discharged nor violated "
        "yet ('time passing after a strict duty is declared violated: not "
        "modelled'): the strict burden stops the model's time, but a "
        "declaration lets time pass again, so the eventual burden can be "
        "violated. It is null as well for a strict burden that is pending with "
        "no triggered_by ('activation of the burden: not modelled'): the model "
        "reads it as in force, but in the engine it is not in force until "
        "something activates it; in hybrid mode the computed answer is given "
        "once it is active. In these three cases a computed false stays, a "
        "burden already discharged keeps its answer, and 'detectable' and the "
        "paths stay as computed."
    ),
)
def get_obligation_status(
    token_name: str, deadline_scale: Optional[int] = None, mode: str = "hybrid",
) -> ObligationStatusResponse:
    if mode not in ("hybrid", "spec"):
        raise HTTPException(
            status_code=400,
            detail=f"Unknown mode '{mode}'. Must be 'hybrid' or 'spec'.",
        )
    deadline_scale = _resolve_deadline_scale(deadline_scale)
    if mode == "hybrid":
        kinds = {t.token_name: t.kind for t in _runtime.current_state().tokens}
        where = "the current runtime state"
    else:
        result = parse(_SCENARIO_PATHS[_active_scenario], validate=False)
        if not result.ok:
            raise RuntimeError(f"{_active_scenario} parse failed: {result.errors}")
        spec = result.model
        kinds = {el.name: el.kind for el in spec.elements
                 if type(el).__name__ == "DeonticToken"}
        where = f"the '{_active_scenario}' spec"
    if token_name not in kinds:
        raise HTTPException(
            status_code=404,
            detail=f"Token '{token_name}' is not present in {where}.",
        )
    if kinds[token_name] != "burden":
        raise HTTPException(
            status_code=400,
            detail=(
                f"Token '{token_name}' is a {kinds[token_name]}, not a burden — "
                "compelled/detectable status only applies to obligations."
            ),
        )

    if mode == "hybrid":
        km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON,
                                       deadline_scale=deadline_scale)
    else:
        km = build_kripke_model(spec, horizon=_KRIPKE_HORIZON,
                                deadline_scale=deadline_scale)
    af_verdict = km.check_obligation(token_name)
    ef_verdict = km.check_permission(token_name)
    # 2.1.0-14: what the verdict assumes — the verifier takes every
    # precondition of the discharging actions to hold.
    source_spec = _runtime._spec if mode == "hybrid" else spec
    assumes = [f"{action.name}: {precondition_text(p)}"
               for action in discharging_actions(source_spec, token_name)
               for p in action.preconditions]
    if token_name in _standing_names(source_spec):
        # 2.1.0-20: the verifier does not model a standing duty's term end or
        # breach (its T1 would discharge it at any step), so no verdict.
        return ObligationStatusResponse(
            token_name=token_name,
            holder=af_verdict.holder,
            chain=af_verdict.chain,
            obligation_text=af_verdict.obligation_text,
            compelled=None,
            detectable=None,
            modal_operator=af_verdict.modal_operator,
            status=STANDING_NOT_MODELLED,
            horizon=_KRIPKE_HORIZON,
            deadline_scale=af_verdict.deadline_scale,
            mode=mode,
            worlds_checked=af_verdict.worlds_checked,
            assumes_preconditions=assumes,
            standing=True,
        )

    # 2.5.0-1: the model has no permit time (parity row R28), so `compelled`
    # is withheld for such a burden. 2.5.0-2: likewise for a permit a violation
    # response suspends or expires (parity row R31). 2.6.0-6 to 2.6.0-8: further
    # cases, two of which withhold `detectable` too (R36 to R38), and a
    # strict burden that an action can declare violated, or an eventual one
    # beside it (R8), and a strict burden that is pending with no trigger (R37).
    # Everything else stays as computed.
    compelled, detectable, withheld = _reported_answers(
        source_spec, km, token_name,
        _runtime.current_state().tokens if mode == "hybrid" else None,
        af_verdict.satisfied, ef_verdict.satisfied)
    return ObligationStatusResponse(
        token_name=token_name,
        holder=af_verdict.holder,
        chain=af_verdict.chain,
        obligation_text=af_verdict.obligation_text,
        compelled=compelled,
        detectable=detectable,
        modal_operator=af_verdict.modal_operator,
        status=withheld or af_verdict.status,
        horizon=_KRIPKE_HORIZON,
        deadline_scale=af_verdict.deadline_scale,
        mode=mode,
        worlds_checked=af_verdict.worlds_checked,
        assumes_preconditions=assumes,
        counterexample_path=_serialize_path(af_verdict.counterexample_path) if not af_verdict.satisfied else None,
        witness_path=_serialize_path(ef_verdict.witness_path) if detectable else None,
    )


# ── Endpoint: GET /tokens/{token_name}/governance ──────────────────────────────

@app.get(
    "/tokens/{token_name}/governance",
    response_model=TokenGovernanceResponse,
    summary="Return the NormativePolicy citations governing a token, if any",
    description=(
        "Resolves the Community/Domain/Federation that governs the named "
        "token, and returns that element's normative_policies (AM-28/AM-41) "
        "— citations of externally-grounded instruments: legislation, "
        "regulation, standard, guideline, contractual. Two resolution paths "
        "are tried in order: (1) the role-action favoured_by traversal, for "
        "burden tokens; (2) a fallback for a token that is the "
        "grants_permit or on_revocation_embargo target of some "
        "Authorization, resolved via that Authorization's domain_scope. "
        "Most tokens will still not resolve to a governing element or any "
        "citation — a burden with no favoured_by reference, or a "
        "permit/embargo referenced by no Authorization (e.g. only via a "
        "role action's requires_permit/inhibited_by_embargo — see "
        "el_kripke.find_normative_policies_for_token's KNOWN LIMITATION) — "
        "both yield an empty normative_policies list. That is a normal "
        "outcome, not an error — 404 is reserved for a token name that "
        "does not exist in the current runtime state at all."
    ),
)
def get_token_governance(token_name: str) -> TokenGovernanceResponse:
    tokens = _runtime.current_state().tokens
    if not any(t.token_name == token_name for t in tokens):
        raise HTTPException(
            status_code=404,
            detail=f"Token '{token_name}' is not present in the current runtime state.",
        )

    element, policies = find_normative_policies_for_token(_runtime._spec, token_name)

    return TokenGovernanceResponse(
        token_name=token_name,
        governing_element=getattr(element, "name", None),
        normative_policies=[
            NormativePolicyInfo(
                name=p.name,
                description=getattr(p, "description", None),
                source=p.source,
                url=getattr(p, "url", None),
                kind=p.kind,
                enforcement=(
                    NormativePolicyEnforcementInfo(
                        mode=getattr(p.enforcement, "mode", None),
                        unpoliced=getattr(p.enforcement, "unpoliced", False),
                    )
                    if getattr(p, "enforcement", None) is not None
                    else None
                ),
            )
            for p in policies
        ],
    )


# ── Endpoint 3: GET /communities/{community_name}/objective-score ─────────────

@app.get(
    "/communities/{community_name}/objective-score",
    response_model=ObjectiveScoreResponse,
    summary="Score a community's objective against the current runtime state",
    description=(
        "Builds a Kripke model anchored to the current Layer 3 runtime state "
        "(hybrid mode: build_kripke_from_runtime) and evaluates "
        "utility_for_objective(community_name, initial_world). Returns a "
        "weighted score in [-1.0, +1.0] reflecting obligation outcomes in the "
        "current world, plus a per-obligation breakdown showing each member's "
        "state and priority weight. has_satisfaction_condition=false means the "
        "spec declares no SatisfactionCondition for this community — "
        "objective_score is null (not a failure; the objective is simply "
        "unscored). 404 for an unknown community name."
    ),
)
def get_objective_score(community_name: str) -> ObjectiveScoreResponse:
    known_communities = {
        el.name
        for el in _runtime._spec.elements
        if type(el).__name__ in ("Community", "Federation", "Domain")
    }
    if community_name not in known_communities:
        raise HTTPException(
            status_code=404,
            detail=f"Community '{community_name}' is not declared in the current spec.",
        )

    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)
    has_condition = community_name in km.satisfaction_conditions

    if not has_condition:
        return ObjectiveScoreResponse(
            community=community_name,
            objective_score=None,
            has_satisfaction_condition=False,
            breakdown=[],
            worlds_checked=len(km.worlds),
            horizon=_KRIPKE_HORIZON,
        )

    score = km.utility_for_objective(community_name, km.initial)
    _operator, member_ids = km.satisfaction_conditions[community_name]
    obl_dict = km.initial.obligation_dict()

    breakdown: List[ScoredObligation] = []
    for oid in member_ids:
        state = obl_dict.get(oid)
        if state is None:
            continue  # obligation not tracked in the initial world
        desc = km.obligation_descriptors.get(oid)
        weight = desc.priority_weight if desc else 0.5
        breakdown.append(ScoredObligation(
            obligation=oid,
            state=state.name,
            priority_weight=weight,
        ))

    return ObjectiveScoreResponse(
        community=community_name,
        objective_score=score,
        has_satisfaction_condition=True,
        breakdown=breakdown,
        worlds_checked=len(km.worlds),
        horizon=_KRIPKE_HORIZON,
    )


# ── Endpoint 4: GET /communities/{community_name}/recommended-action ──────────

@app.get(
    "/communities/{community_name}/recommended-action",
    response_model=RecommendedActionResponse,
    summary="Return the Bellman-optimal recommended first action for a community",
    description=(
        "Builds a Kripke model anchored to the current Layer 3 runtime state "
        "(hybrid mode: build_kripke_from_runtime) and runs Bellman value iteration "
        "(§C.4, Level 3). Returns the greedy-optimal first action from the current "
        "world, its Q-value, and all alternative first actions ranked by Q-value. "
        "recommended_action='' means no actions are available from the current world "
        "(terminal state). An edge that discharges a standing duty is never offered, "
        "and Q-values are computed without such edges (the engine never takes them). "
        "gamma is the discount factor applied per decision step. "
        "404 for an unknown community name."
    ),
)
def get_recommended_action(
    community_name: str,
    gamma: float = 0.9,
) -> RecommendedActionResponse:
    known_communities = {
        el.name
        for el in _runtime._spec.elements
        if type(el).__name__ in ("Community", "Federation", "Domain")
    }
    if community_name not in known_communities:
        raise HTTPException(
            status_code=404,
            detail=f"Community '{community_name}' is not declared in the current spec.",
        )

    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)

    current_world = {
        "step": km.initial.step,
        "obligations": {
            oid: state.name
            for oid, state in sorted(km.initial.obligation_states)
        },
        "actors": {
            actor: status.name
            for actor, status in sorted(km.initial.actor_states)
        },
    }

    standing = _standing_names(_runtime._spec)   # 2.1.0-20
    V = _without_standing_discharges(km, standing).bellman_values(gamma=gamma)  # 2.1.0-23

    candidates = []
    for succ in km.ordered_successors(km.initial):  # AM-107
        label = km.labels.get((km.initial, succ), "→")
        if _standing_discharge_label(label, standing):
            continue   # the engine never discharges a standing duty by an act
        imm = km.utility(succ)
        v_s = V.get(succ, 0.0)
        candidates.append((label, imm + gamma * v_s, imm, v_s))

    if not candidates:
        return RecommendedActionResponse(
            community=community_name,
            current_world=current_world,
            recommended_action="",
            q_value=0.0,
            immediate_reward=0.0,
            v_star_successor=0.0,
            alternatives=[],
            gamma=gamma,
        )

    # AM-107: ties by label, not by the successor set's hash order.
    candidates.sort(key=lambda x: (-x[1], x[0]))
    recommended_label, q_val, imm_reward, v_star_succ = candidates[0]

    alternatives = [
        AlternativeAction(
            action_label=c[0], q_value=c[1],
            immediate_reward=c[2], v_star_successor=c[3],
        )
        for c in candidates[1:]
    ]

    return RecommendedActionResponse(
        community=community_name,
        current_world=current_world,
        recommended_action=recommended_label,
        q_value=q_val,
        immediate_reward=imm_reward,
        v_star_successor=v_star_succ,
        alternatives=alternatives,
        gamma=gamma,
    )


# ── Endpoint 5: POST /actors/{actor_name}/execute-action ──────────────────────

@app.post(
    "/actors/{actor_name}/execute-action",
    response_model=ExecuteActionResponse,
    summary="Execute an action for an actor and advance the runtime state",
    description=(
        "Calls Runtime.advance(action_name, actor_name, facts) to mutate "
        "the singleton runtime state, then re-queries the Kripke model to "
        "return the updated world state, new recommended action, new "
        "objective score, and whether the objective is still reachable. "
        "outcome is 'ok', 'blocked', or 'violation'."
    ),
)
def execute_action(
    actor_name: str,
    body: ExecuteActionRequest,
) -> ExecuteActionResponse:
    tr = _runtime.advance(body.action_name, actor_name, body.facts or {})

    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)

    updated_world = {
        "step": km.initial.step,
        "obligations": {
            oid: state.name
            for oid, state in sorted(km.initial.obligation_states)
        },
        "actors": {
            actor: status.name
            for actor, status in sorted(km.initial.actor_states)
        },
    }

    standing = _standing_names(_runtime._spec)   # 2.1.0-20
    V = _without_standing_discharges(km, standing).bellman_values(gamma=0.9)  # 2.1.0-23
    candidates = []
    for succ in km.ordered_successors(km.initial):  # AM-107
        label = km.labels.get((km.initial, succ), "→")
        if _standing_discharge_label(label, standing):
            continue   # the engine never discharges a standing duty by an act
        imm = km.utility(succ)
        v_s = V.get(succ, 0.0)
        candidates.append((label, imm + 0.9 * v_s, imm, v_s))

    if candidates:
        candidates.sort(key=lambda x: (-x[1], x[0]))  # AM-107: ties by label
        new_rec = candidates[0][0]
        new_q = candidates[0][1]
    else:
        new_rec = ""
        new_q = 0.0

    score = km.utility_for_objective(_active_community, km.initial)

    prop = f"objective_satisfied:{_active_community}"
    reachable = km.EF(km.initial, prop)

    return ExecuteActionResponse(
        tick=tr.tick,
        actor_name=tr.actor_name,
        action_name=tr.action_name,
        outcome=tr.outcome,
        discharged=list(tr.discharged),
        effects=list(tr.effects),
        violations=list(tr.violations),
        reason=tr.reason,
        updated_world=updated_world,
        new_recommended_action=new_rec,
        new_q_value=round(new_q, 4),
        new_objective_score=round(score, 4),
        objective_reachable=reachable,
    )


# ── Endpoint: POST /authorizations/{authorization_name}/revoke ────────────────

@app.post(
    "/authorizations/{authorization_name}/revoke",
    response_model=RevokeAuthorizationResponse,
    summary="Revoke a revocable authorization and advance the runtime state",
    description=(
        "Calls Runtime.revoke_authorization(authorization_name) to withdraw a "
        "revocable authorization: supersedes the permit it granted, and "
        "activates its on_revocation embargo, blocking further use of the "
        "permitted action by its former holder. Then re-queries the Kripke "
        "model for the updated world state, objective score, and reachability. "
        "This is the runtime enactment of patient consent withdrawal in the "
        "GP-referral scenario (PatientParty revoking patientDataAuthorization). "
        "404 if the authorization is not declared; 400 if it has no "
        "on_revocation embargo (i.e. is not meaningfully revocable)."
    ),
)
def revoke_authorization_endpoint(authorization_name: str) -> RevokeAuthorizationResponse:
    # 404 check: authorization must be declared in the current spec
    known_auths = {
        el.name
        for el in _runtime._spec.elements
        if type(el).__name__ == "Authorization"
    }
    if authorization_name not in known_auths:
        raise HTTPException(
            status_code=404,
            detail=f"Authorization '{authorization_name}' is not declared in the current spec.",
        )

    try:
        tr = _runtime.revoke_authorization(authorization_name)
    except KeyError as e:
        # revoke_authorization raises KeyError if there's no on_revocation embargo
        raise HTTPException(
            status_code=400,
            detail=f"Authorization '{authorization_name}' is not revocable: {e}",
        )

    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)
    updated_world = {
        "step": km.initial.step,
        "obligations": {
            oid: state.name for oid, state in sorted(km.initial.obligation_states)
        },
        "actors": {
            actor: status.name for actor, status in sorted(km.initial.actor_states)
        },
    }
    score = km.utility_for_objective(_active_community, km.initial)
    prop = f"objective_satisfied:{_active_community}"
    reachable = km.EF(km.initial, prop)

    return RevokeAuthorizationResponse(
        tick=tr.tick,
        authority=tr.actor_name,   # revoke_authorization sets actor_name = auth.authority.name
        authorization_name=authorization_name,
        outcome=tr.outcome,
        effects=list(tr.effects),
        updated_world=updated_world,
        new_objective_score=round(score, 4),
        objective_reachable=reachable,
    )


@app.post(
    "/authorizations/{authorization_name}/reinstate",
    response_model=ReinstateAuthorizationResponse,
    summary="Reinstate a revocable authorization and advance the runtime state",
    description=(
        "Calls Runtime.reinstate_authorization(authorization_name) to (re-)establish "
        "a revocable authorization: (re-)activates the permit it grants — reusing the "
        "existing token if previously revoked, or granting fresh if none exists yet — "
        "and lifts its on_revocation embargo if one is currently active. Mirrors "
        "POST /authorizations/{authorization_name}/revoke in reverse, including the "
        "Kripke re-verification step (updated world state, objective score, "
        "reachability). Idempotent: calling this when the permit is already active "
        "returns outcome='ok' with an empty effects list rather than raising or "
        "no-op'ing silently. This is the direct-call counterpart to "
        "POST /fhir/consent-events with status='active' (R30 Option B) — same "
        "Runtime.reinstate_authorization() engine path, no FHIR envelope. 404 if the "
        "authorization is not declared; 400 if it has no on_revocation embargo (i.e. "
        "is not meaningfully revocable/reinstatable)."
    ),
)
def reinstate_authorization_endpoint(authorization_name: str) -> ReinstateAuthorizationResponse:
    # 404 check: authorization must be declared in the current spec
    known_auths = {
        el.name
        for el in _runtime._spec.elements
        if type(el).__name__ == "Authorization"
    }
    if authorization_name not in known_auths:
        raise HTTPException(
            status_code=404,
            detail=f"Authorization '{authorization_name}' is not declared in the current spec.",
        )

    try:
        tr = _runtime.reinstate_authorization(authorization_name)
    except KeyError as e:
        # reinstate_authorization raises KeyError if there's no on_revocation embargo
        raise HTTPException(
            status_code=400,
            detail=f"Authorization '{authorization_name}' is not reinstatable: {e}",
        )

    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)
    updated_world = {
        "step": km.initial.step,
        "obligations": {
            oid: state.name for oid, state in sorted(km.initial.obligation_states)
        },
        "actors": {
            actor: status.name for actor, status in sorted(km.initial.actor_states)
        },
    }
    score = km.utility_for_objective(_active_community, km.initial)
    prop = f"objective_satisfied:{_active_community}"
    reachable = km.EF(km.initial, prop)

    return ReinstateAuthorizationResponse(
        tick=tr.tick,
        authority=tr.actor_name,   # reinstate_authorization sets actor_name = auth.authority.name
        authorization_name=authorization_name,
        outcome=tr.outcome,
        effects=list(tr.effects),
        updated_world=updated_world,
        new_objective_score=round(score, 4),
        objective_reachable=reachable,
    )


STANDING_NOT_MODELLED = "standing duty: not modelled"
PERMIT_TIME_NOT_MODELLED = "permit time limit: not modelled"  # 2.5.0-1
PERMIT_RESPONSE_NOT_MODELLED = "permit suspension or expiry by a response: not modelled"  # 2.5.0-2
RESPONSE_SECOND_DUTY_NOT_MODELLED = "second duty a violation response creates: not modelled"  # 2.6.0-6
CLAIM_NOT_MODELLED = "claim of the burden: not modelled"  # 2.6.0-7
STRICT_CLOCK_NOT_MODELLED = "time passing beside a strict duty not in force: not modelled"  # 2.6.0-7
ALTERNATIVE_NOT_MODELLED = "alternative duty done first: not modelled"  # 2.6.0-7
CLOSED_DUTY_NOT_MODELLED = "superseded or lapsed duty: not modelled"  # 2.6.0-8
DECLARED_VIOLATION_NOT_MODELLED = "violation declaration of the burden: not modelled"  # parity row R8
TIME_AFTER_DECLARATION_NOT_MODELLED = (
    "time passing after a strict duty is declared violated: not modelled")  # parity row R8
ACTIVATION_NOT_MODELLED = "activation of the burden: not modelled"  # parity row R37
CLOSED_STATES = ("superseded", "lapsed")


def _permit_has_time_limit(permit) -> bool:
    """2.5.0-1: the permit's declaration gives a limit the engine can apply: a
    duration with a magnitude or a date, literal or policy-fed. A limit with no
    magnitude ("thirty days", "referral episode") never elapses, so it does not
    count. Reads the declaration only; no judgement of time."""
    limit = deadline_text(permit)
    return _has_date_shape(limit) or _has_deadline_magnitude(limit)


def _response_acted_permits(spec) -> set:
    """2.5.0-2 (parity row R31): the names of the permits granted
    (grants_permit) by an Authorization that any ViolationResponse in the
    specification names in `suspends:` or `expires:`, whatever the response
    answers. Matched by permit name, not holder. `revokes:` is not read."""
    names = set()
    for el in spec.elements:
        if type(el).__name__ != "ViolationResponse":
            continue
        for auth in (list(getattr(el, "suspends", None) or [])
                     + list(getattr(el, "expires", None) or [])):
            permit = getattr(auth, "permit", None)
            if permit is not None:
                names.add(permit.name)
    return names


def _compelled_withheld(spec, token_name: str) -> Optional[str]:
    """2.5.0-1 (parity row R28): why the status route gives no `compelled` for
    this burden, or None. Set for a strict burden when any discharging action
    requires a permit with a time limit, whatever the verifier's answer and the
    burden's state, so the answer depends only on the specification.

    2.5.0-2 (parity row R31): otherwise, also set when any discharging action
    requires a permit that a violation response suspends or expires
    (_response_acted_permits()), whether or not the response has fired. A time
    limit is checked first, so its status takes precedence. A permit named only
    by `revokes:` is not covered (open finding). The responder's authority is
    not checked. State-free, so static and hybrid mode give the same answer.

    `_spec_token` reads top-level tokens only. An inline burden gets 404 from
    the route today, so it does not reach this check."""
    token = _spec_token(spec, token_name)
    if token is None or token.discharge_mode != "strict":
        return None
    for action in discharging_actions(spec, token_name):
        for req in action.deontic_requirements:
            if req.kind == "requires_permit" and req.token \
                    and _permit_has_time_limit(req.token):
                return PERMIT_TIME_NOT_MODELLED
    acted_on = _response_acted_permits(spec)
    for action in discharging_actions(spec, token_name):
        for req in action.deontic_requirements:
            if req.kind == "requires_permit" and req.token \
                    and req.token.name in acted_on:
                return PERMIT_RESPONSE_NOT_MODELLED
    return None


def _response_second_duty(spec, name: str) -> bool:
    """2.6.0-6 (parity row R36): a violation response gives the burden to its
    party, something else gives it to somebody too, and a Delegation passes it
    on. The engine then holds two copies with different holders; the model
    holds one. Reads the specification only. A response to the violation of the
    burden itself does not count: there is no second copy before that."""
    def named(ref) -> bool:
        return getattr(ref, "name", None) == name

    elements = [(type(el).__name__, el) for el in spec.elements]
    if not any(kind == "ViolationResponse" and named(getattr(el, "creates_burden", None))
               and not named(getattr(el, "violated_burden", None)) for kind, el in elements):
        return False
    other_origin = any(
        (kind == "Commitment" and named(getattr(el, "burden", None)))
        or (kind == "Authorization" and named(getattr(el, "auth_burden", None)))
        or (kind == "EnterpriseObject"
            and any(named(t) for t in getattr(el, "holds_tokens", None) or []))
        or any(getattr(j, "kind", None) == "on_join" and named(getattr(j, "token", None))
               for j in getattr(el, "join_leave_effects", None) or [])
        for kind, el in elements)
    if not other_origin:
        return False
    if any(kind == "Delegation"
           and (named(getattr(el, "burden", None))
                or any(named(t) for t in getattr(getattr(el, "token_group", None), "tokens", None) or []))
           for kind, el in elements):
        return True
    descriptor = _build_obligation_descriptors(spec).get(name)   # a Delegation matched by its text
    return descriptor is not None and len(descriptor.chain) > 1


def _start_states(spec, live) -> Dict[str, Tuple[str, str]]:
    """2.6.0-7: {burden: (state, discharge mode)} at the model's start. `live`
    is the runtime's tokens in hybrid mode, where the last copy of a name wins,
    as in build_kripke_from_runtime(); None in spec mode."""
    if live is not None:
        return {t.token_name: (t.state, t.discharge_mode) for t in live if t.kind == "burden"}
    return {t.name: (t.state or "active", t.discharge_mode or "eventual")
            for t in spec.elements
            if type(t).__name__ == "DeonticToken" and t.kind == "burden"}


def _true_withheld(spec, km, name: str, states: Dict[str, Tuple[str, str]]) -> Optional[str]:
    """2.6.0-7 (parity row R37): why a computed `compelled: true` proves
    nothing, or None. Six cases, all for a burden not discharged yet:

    - it is only on offer: the model may treat it as taken, and nobody has to
      claim it;
    - it is not a strict duty in force itself, and a strict burden that is on
      offer, superseded or lapsed is in the model as if in force. That stops
      the model's time, and not the engine's, so the deadline does run out;
    - it has an alternative in an any_discharged group that is still open. If
      that is done first, this one is superseded and never discharged;
    - it is strict and some action in the specification declares it violated
      (`declares_violation_of`, parity row R8). The model has no step for a
      declaration. Whether the engine would accept the declaration today does
      not matter, since permits and role fillers can change;
    - it is eventual, and beside it is a strict burden that some action declares
      violated, not done and not violated yet (R8 too). In the model a strict
      burden that is not done stops time. In the engine the declaration ends
      that, time passes again, and the eventual burden can be violated. The
      strict one counts while it waits for its event, and before the violation
      response that creates it has fired: so it is read from the model's start,
      not from `states`. On offer, superseded or lapsed, it belongs to the
      second case;
    - it is strict and pending with no trigger (`triggered_by`). In the engine a
      pending burden is not in force until something activates it, and no act
      discharges it before that. The model reads it as in force, so its true
      says nothing about a burden that may never be activated. `states` is the
      live state in hybrid mode, so once the burden is active the computed
      answer comes back. With a trigger the model waits for the event, as the
      engine does.

    The last three come last, so that the texts above keep their precedence."""
    start = km.initial.obligation_dict()
    if start.get(name) == ObligationState.DISCHARGED:
        return None
    if states[name][0] == "claimable":
        return CLAIM_NOT_MODELLED
    if states[name] != ("active", "strict") and any(
            other != name and mode == "strict" and state in ("claimable",) + CLOSED_STATES
            and start.get(other) == ObligationState.PENDING
            for other, (state, mode) in states.items()):
        return STRICT_CLOCK_NOT_MODELLED
    any_discharged = _build_any_discharged_groups(spec)
    for group, members in km.group_index.items():
        if group in any_discharged and name in members and any(
                other != name
                and states.get(other, ("active", ""))[0] in ("active", "pending", "claimable")
                for other in members):
            return ALTERNATIVE_NOT_MODELLED
    declared = _declaration_actions(spec)
    if states[name][1] == "strict" and name in declared:
        return DECLARED_VIOLATION_NOT_MODELLED
    if states[name][1] != "strict" and any(
            state in (ObligationState.PENDING, ObligationState.WAITING)
            and km.obligation_descriptors[other].discharge_mode == "strict"
            and states.get(other, ("", ""))[0] not in ("claimable",) + CLOSED_STATES
            for other, state in start.items() if other in declared):
        return TIME_AFTER_DECLARATION_NOT_MODELLED
    if (states[name] == ("pending", "strict")
            and not km.obligation_descriptors[name].triggered_by):
        return ACTIVATION_NOT_MODELLED
    return None


def _reported_answers(spec, km, name: str, live, compelled: bool, detectable: bool
                      ) -> Tuple[Optional[bool], Optional[bool], Optional[str]]:
    """The status route's `compelled` and `detectable` for the computed ones,
    and the status text when either is withheld (null)."""
    if _response_second_duty(spec, name):
        return None, None, RESPONSE_SECOND_DUTY_NOT_MODELLED
    withheld = _compelled_withheld(spec, name)
    states = _start_states(spec, live)
    # 2.6.0-8 (parity row R38): nobody can discharge a superseded or lapsed
    # burden, and the model reads it as pending. A computed false is right.
    if (states[name][0] in CLOSED_STATES and (compelled or detectable)
            and km.initial.obligation_dict().get(name) != ObligationState.DISCHARGED):
        return (None if compelled or withheld else False, None if detectable else False,
                CLOSED_DUTY_NOT_MODELLED)
    if withheld is None and compelled:
        withheld = _true_withheld(spec, km, name, states)
    return None if withheld else compelled, detectable, withheld


def _standing_discharge_label(label: str, standing: set) -> bool:
    """2.1.0-20: an edge label that discharges a standing duty in the model
    ("discharge:<duty> by <holder>"); the engine never makes that step."""
    head = label.split(" ", 1)[0]
    return head.startswith("discharge:") and head[len("discharge:"):] in standing


def _without_standing_discharges(km, standing: set):
    """2.1.0-23: the model without its edges that discharge a standing duty,
    for value iteration, so a Q-value never counts a step the engine never
    takes. The model itself is not changed; with no standing duty it is
    returned as it is."""
    if not standing:
        return km
    edges = {w: {s for s in succs
                 if not _standing_discharge_label(km.labels.get((w, s), ""), standing)}
             for w, succs in km.edges.items()}
    return dataclasses.replace(km, edges=edges)


def _parse_as_at(text: str) -> datetime:
    """2.1.0-9: an ISO 8601 date and time with a UTC offset; a trailing Z is
    read as +00:00 on every Python version. 422 for anything else,
    including a naive value."""
    value = text.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail=f"as_at '{text}' is not an ISO 8601 date and time. Send a UTC "
                   f"offset, with '+' encoded as %2B in a query string.",
        )
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise HTTPException(
            status_code=422,
            detail=f"as_at '{text}' has no UTC offset; add one, e.g. "
                   f"2026-12-01T00:00%2B10:00 or 2026-11-30T14:00Z.",
        )
    return parsed


# ── Endpoint: POST /check-violations ───────────────────────────────────────────

@app.post(
    "/check-violations",
    response_model=CheckViolationsResponse,
    summary="Sweep eventual Burdens and time-limited Permits for elapsed deadlines",
    description=(
        "Calls Runtime.check_live_violations() to detect and transition to "
        "'violated' any active, discharge_mode: eventual Burden whose elapsed "
        "time (current tick minus the tick it became active: activated_at_tick "
        "if an event or activate effect activated it after grant, otherwise "
        "granted_at_tick) has reached or passed its "
        "deadline_steps. deadline_steps is resolved via the same "
        "Commitment-derived two-tier lookup build_kripke_from_runtime() uses "
        "(Commitment-derived ObligationDescriptor first, bare DeonticToken "
        "deadline-string fallback second). discharge_mode: strict Burdens are "
        "never checked or transitioned here, regardless of elapsed time — "
        "strict enforcement is a separate, still-open live-runtime gap (see "
        "docs/CONCEPTS_INDEX.md). This is an explicit trigger, not automatic: "
        "nothing else in the runtime calls it, so callers decide when a "
        "deadline sweep happens. Then re-queries the Kripke model for the "
        "updated world state, objective score, and reachability, mirroring "
        "POST /authorizations/{authorization_name}/revoke. "
        "2.1.0-9: 'as_at' (query, optional): the wall-clock time of the "
        "check, ISO 8601 with a UTC offset (send '+' as %2B; a trailing Z is "
        "accepted). A burden whose deadline is a date ('by 2026-11-30', "
        "'2026-11-30T17:00+10:00') is judged only against it, under the "
        "scenario's clock, never against the tick: violated when as_at is at "
        "or after the due time. 422 if as_at cannot be parsed, has no "
        "offset, or is earlier than the last as_at accepted (nothing is "
        "ledgered). The response echoes 'as_at' (null when absent) and lists "
        "under 'not_judged' every active eventual date burden that was not "
        "judged, with the reason (no clock, no as_at, not measured, invalid "
        "date). No shipped scenario has a clock or a date deadline. 2.1.0-21: "
        "an optional JSON body {\"facts\": {...}} carries the values the "
        "adapter reports for standing duties' keeps conditions, as text "
        "(\"25000000.00 AUD\", \"8.5%\"; a JSON number is not established). "
        "The response lists each standing duty judged under 'standing' with "
        "its verdict: kept, breached, met or not judged. 2.5.0-1: an active or "
        "pending permit whose time is up moves to 'expired'. A duration counts "
        "from the permit's first activation, so a permit never active is left "
        "alone; a date is judged as for a burden. An expiry is not a violation: "
        "it appears under 'effects' only, and the tick advances once if any "
        "permit expired. 'not_judged' also lists a date permit not judged."
    ),
)
def check_violations_endpoint(as_at: Optional[str] = None,
                              body: Optional[CheckViolationsRequest] = None,
                              ) -> CheckViolationsResponse:
    when = _parse_as_at(as_at) if as_at is not None else None
    facts = body.facts if body is not None else {}
    report: list = []
    try:
        tr = _runtime.check_live_violations(as_at=when, facts=facts, report=report)
    except ValueError as exc:   # an as_at earlier than the last one; nothing ledgered
        raise HTTPException(status_code=422, detail=str(exc))
    not_judged = [
        NotJudgedEntry(token=token, holder=holder, reason=reason)
        for token, holder, reason in not_judged_date_burdens(
            _runtime.current_state(), _runtime._spec, _runtime.clock, when)
    ]

    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)
    updated_world = {
        "step": km.initial.step,
        "obligations": {
            oid: state.name for oid, state in sorted(km.initial.obligation_states)
        },
        "actors": {
            actor: status.name for actor, status in sorted(km.initial.actor_states)
        },
    }
    score = km.utility_for_objective(_active_community, km.initial)
    prop = f"objective_satisfied:{_active_community}"
    reachable = km.EF(km.initial, prop)

    return CheckViolationsResponse(
        tick=tr.tick,
        outcome=tr.outcome,
        violations=list(tr.violations),
        effects=list(tr.effects),
        updated_world=updated_world,
        new_objective_score=round(score, 4),
        objective_reachable=reachable,
        as_at=when.isoformat() if when is not None else None,
        not_judged=not_judged,
        standing=[StandingVerdict(token=t, holder=h, verdict=v, text=x)
                  for t, h, v, x in report],
    )


# ── Endpoint: POST /fire-violation-responses ───────────────────────────────────

@app.post(
    "/fire-violation-responses",
    response_model=FireViolationResponsesResponse,
    summary="Fire declared ViolationResponses for currently-violated Burdens",
    description=(
        "Calls Runtime.fire_violation_responses() to fire each declared "
        "ViolationResponse whose on_violation_of Burden is currently VIOLATED "
        "(set by a prior POST /check-violations call — this endpoint never "
        "detects violations itself, only responds to ones already detected; "
        "kept as a separate, deliberate beat rather than folded into "
        "check-violations, so detection stays a pure, poll-safe operation). "
        "For each firing (AM-104, whether or not the response has "
        "creates_burden): grants creates_burden, if set, to obligates via the "
        "same general-purpose token_from_spec() path every other fresh-grant "
        "call uses; logs an informational escalate_to entry (no token/event "
        "fired for it — emits/§8.4 outbound notification stays deferred, see "
        "docs/CONCEPTS_INDEX.md) and a line naming the response_kind; and, for "
        "response_kind terminate, revokes the violator's Authorizations whose "
        "authority is obligates (allowed during a strict freeze). Idempotent: "
        "fires exactly once per violated instance, never again — even after "
        "its created burden is discharged. A response can also suspend or "
        "expire the permit an Authorization grants (2.5.0-2): each suspends "
        "line moves it from active to pending and each expires line from "
        "active or pending to expired, for the Authorization's to_agent or "
        "the actors filling its to_role, suspends lines first; any other "
        "instance gets a 'had no effect' line. "
        "Tick only advances when at least one response actually "
        "fires. Then re-queries the Kripke model for the updated world "
        "state, objective score, and reachability, mirroring the other "
        "mutating endpoints."
    ),
)
def fire_violation_responses_endpoint() -> FireViolationResponsesResponse:
    tr = _runtime.fire_violation_responses()

    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)
    updated_world = {
        "step": km.initial.step,
        "obligations": {
            oid: state.name for oid, state in sorted(km.initial.obligation_states)
        },
        "actors": {
            actor: status.name for actor, status in sorted(km.initial.actor_states)
        },
    }
    score = km.utility_for_objective(_active_community, km.initial)
    prop = f"objective_satisfied:{_active_community}"
    reachable = km.EF(km.initial, prop)

    return FireViolationResponsesResponse(
        tick=tr.tick,
        fired=list(tr.fired_responses),
        effects=list(tr.effects),
        updated_world=updated_world,
        new_objective_score=round(score, 4),
        objective_reachable=reachable,
    )


# ── Endpoint: POST /advance-clock ──────────────────────────────────────────────

@app.post(
    "/advance-clock",
    response_model=AdvanceClockResponse,
    summary="Let simulated time pass by N ticks, with no domain action",
    description=(
        "Calls Runtime.advance_clock(ticks) to advance WorldState.tick by "
        "exactly `ticks` — no token transitions, no discharge, no grants, no "
        "event triggering. This is the 'time passes' primitive that "
        "deadline-based violation detection needs: drive the clock forward "
        "with this, then call POST /check-violations to sweep for anything "
        "now overdue. Deliberately has no action semantics of its own — the "
        "honest alternative to burning ticks via unrelated no-op actions "
        "(e.g. N repeated /authorizations/{name}/reinstate calls), which "
        "would pollute the ledger with events that never really happened. "
        "outcome is 'ok' or 'blocked' (AM-49) — 'blocked' when one or more "
        "discharge_mode: strict Burdens are currently active and actionable; "
        "reason then names the blocking burden(s) and holder(s), and "
        "tick/world state are left unchanged. 400 if ticks < 1. Then "
        "re-queries the Kripke model for the updated world state, "
        "objective score, and reachability, mirroring the other mutating "
        "endpoints."
    ),
)
def advance_clock_endpoint(body: AdvanceClockRequest) -> AdvanceClockResponse:
    try:
        tr = _runtime.advance_clock(body.ticks)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)
    updated_world = {
        "step": km.initial.step,
        "obligations": {
            oid: state.name for oid, state in sorted(km.initial.obligation_states)
        },
        "actors": {
            actor: status.name for actor, status in sorted(km.initial.actor_states)
        },
    }
    score = km.utility_for_objective(_active_community, km.initial)
    prop = f"objective_satisfied:{_active_community}"
    reachable = km.EF(km.initial, prop)

    return AdvanceClockResponse(
        tick=tr.tick,
        outcome=tr.outcome,
        effects=list(tr.effects),
        reason=tr.reason,
        updated_world=updated_world,
        new_objective_score=round(score, 4),
        objective_reachable=reachable,
    )


# ── Endpoint: POST /fhir/consent-events ────────────────────────────────────

@app.post(
    "/fhir/consent-events",
    response_model=ConsentEventResponse,
    summary="Ingest a FHIR Consent resource event (R30/R31)",
    description=(
        "Accepts a FHIR R4 Consent resource. status='inactive' (R31) revokes "
        "patientDataAuthorization via Runtime.revoke_authorization() — the same "
        "engine path as POST /authorizations/{name}/revoke. status='active' "
        "(R30 Option B) (re-)establishes it via Runtime.reinstate_authorization() "
        "— (re-)activates the permit, lifting its on_revocation embargo if one "
        "is currently active. Both stamp the Consent.id as fhir_provenance on "
        "the result; see fhir_event_handler.py's module docstring (AM-34). A "
        "refused event reports action_taken='blocked', with the reason in "
        "message; an inactive event on a permit already expired reports "
        "'already_expired'. Neither is stamped on a token. 400 "
        "if the Consent resource is missing id/status, or the target "
        "authorization has no on_revocation embargo. 404 if the target "
        "authorization is not declared in the active spec at all."
    ),
)
def consent_event(consent: dict) -> ConsentEventResponse:
    # 404 check: mirrors revoke_authorization_endpoint's known_auths check —
    # the FHIR bridge is wired to a single fixed authorization name; if it
    # isn't declared in the active spec at all, that's "not found," not
    # "declared but not revocable" (which stays a 400 below).
    known_auths = {
        el.name
        for el in _runtime._spec.elements
        if type(el).__name__ == "Authorization"
    }
    if PATIENT_DATA_AUTHORIZATION not in known_auths:
        raise HTTPException(
            status_code=404,
            detail=f"Authorization '{PATIENT_DATA_AUTHORIZATION}' is not declared in the current spec.",
        )

    try:
        result = handle_consent_event(consent, _runtime)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except KeyError as e:
        # handle_consent_event raises KeyError if the authorization has no
        # on_revocation embargo (declared but not meaningfully revocable).
        raise HTTPException(
            status_code=400,
            detail=f"Consent event could not be applied: {e}",
        )

    if result.action_taken not in ("revoked", "reinstated", "already_active",
                                   "already_expired", "blocked"):
        return ConsentEventResponse(
            fhir_consent_id=result.fhir_consent_id,
            fhir_status=result.fhir_status,
            fhir_provenance=result.fhir_provenance,
            action_taken=result.action_taken,
            message=result.message,
        )

    # Stash fhir_provenance against the token GET /debug/tokens should
    # attribute this event to — the embargo for a revoke (the token that
    # newly became active), the permit for a reinstate or already_active
    # (the token this event targets, whether or not it actually changed
    # state). The plain POST /authorizations/{name}/revoke path never
    # writes here, so a non-FHIR revoke/reinstate shows no provenance
    # (by design). 2.5.0-1: a refused event, or one on a permit already
    # expired, is attributed to no token.
    auth_el = next(
        (el for el in _runtime._spec.elements
         if type(el).__name__ == "Authorization" and el.name == result.authorization_name),
        None,
    )
    if result.action_taken == "revoked":
        target_token_name = getattr(auth_el, "on_revocation_embargo", "") if auth_el else ""
    else:
        target_token_name = auth_el.permit.name if auth_el else ""
    if target_token_name and result.action_taken not in ("already_expired", "blocked"):
        _fhir_provenance_by_token[target_token_name] = result.fhir_provenance

    tr = result.transition
    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)
    updated_world = {
        "step": km.initial.step,
        "obligations": {
            oid: state.name for oid, state in sorted(km.initial.obligation_states)
        },
        "actors": {
            actor: status.name for actor, status in sorted(km.initial.actor_states)
        },
    }
    score = km.utility_for_objective(_active_community, km.initial)
    prop = f"objective_satisfied:{_active_community}"
    reachable = km.EF(km.initial, prop)

    return ConsentEventResponse(
        fhir_consent_id=result.fhir_consent_id,
        fhir_status=result.fhir_status,
        fhir_provenance=result.fhir_provenance,
        action_taken=result.action_taken,
        message=result.message,
        tick=tr.tick,
        authority=tr.actor_name,
        authorization_name=result.authorization_name,
        outcome=tr.outcome,
        effects=list(tr.effects),
        updated_world=updated_world,
        new_objective_score=round(score, 4),
        objective_reachable=reachable,
    )


# ── Endpoint: POST /fhir/procedure-events ──────────────────────────────────

@app.post(
    "/fhir/procedure-events",
    response_model=ProcedureEventResponse,
    summary="Ingest a FHIR Procedure resource event (R37b)",
    description=(
        "Accepts a FHIR R4 Procedure resource. status='completed' with a "
        "basedOn reference to a ServiceRequest (R37b, live half of DN_009 "
        "§2.5 — R37a in fhir_mapper.py is the static provenance-only half) "
        "discharges that ServiceRequest's burden via "
        "Runtime.discharge_burden() (AM-68). Unlike POST /fhir/consent-events, "
        "there is no single fixed target: the burden name is derived "
        "dynamically per call from the ServiceRequest id, using the same "
        "naming convention fhir_mapper.py's R05/R07 rule uses to generate "
        "it. action_taken: 'discharged' (real transition), "
        "'already_discharged' (idempotent no-op — already discharged, or "
        "never granted), 'blocked' (the engine refused and nothing changed: "
        "nobody has claimed the burden, it is a standing duty, or the report "
        "came too late because the burden is violated or superseded; the "
        "message carries the reason), 'unknown_burden' (the derived burden "
        "name is not "
        "declared in the current spec), 'no_op' (status isn't 'completed', "
        "or no basedOn -> ServiceRequest reference). 400 if the Procedure "
        "resource is missing id/status."
    ),
)
def procedure_event(procedure: dict) -> ProcedureEventResponse:
    try:
        result = handle_procedure_event(procedure, _runtime)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if result.action_taken not in ("discharged", "already_discharged", "blocked"):
        return ProcedureEventResponse(
            fhir_procedure_id=result.fhir_procedure_id,
            fhir_status=result.fhir_status,
            fhir_provenance=result.fhir_provenance,
            action_taken=result.action_taken,
            message=result.message,
        )

    tr = result.transition
    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)
    updated_world = {
        "step": km.initial.step,
        "obligations": {
            oid: state.name for oid, state in sorted(km.initial.obligation_states)
        },
        "actors": {
            actor: status.name for actor, status in sorted(km.initial.actor_states)
        },
    }
    score = km.utility_for_objective(_active_community, km.initial)
    prop = f"objective_satisfied:{_active_community}"
    reachable = km.EF(km.initial, prop)

    return ProcedureEventResponse(
        fhir_procedure_id=result.fhir_procedure_id,
        fhir_status=result.fhir_status,
        fhir_provenance=result.fhir_provenance,
        action_taken=result.action_taken,
        message=result.message,
        burden_name=result.burden_name,
        tick=tr.tick,
        authority=tr.actor_name,
        outcome=tr.outcome,
        effects=list(tr.effects),
        updated_world=updated_world,
        new_objective_score=round(score, 4),
        objective_reachable=reachable,
    )


# ── Endpoint: POST /fhir/medication-dispense-events ────────────────────────

@app.post(
    "/fhir/medication-dispense-events",
    response_model=MedicationDispenseEventResponse,
    summary="Ingest a FHIR MedicationDispense resource event (R38b)",
    description=(
        "Accepts a FHIR R4 MedicationDispense resource. status='completed' "
        "with an authorizingPrescription reference to a MedicationRequest "
        "(R38b, live half of touchpoint 5's static/live split — R38a in "
        "fhir_mapper.py is the static provenance-only half) discharges "
        "that MedicationRequest's burden via Runtime.discharge_burden() "
        "(AM-68). Structurally identical to POST /fhir/procedure-events: "
        "no single fixed target, the burden name is derived dynamically "
        "per call from the MedicationRequest id, using the same naming "
        "convention fhir_mapper.py's R38 rule uses to generate it. "
        "action_taken: 'discharged' (real transition), 'already_discharged' "
        "(idempotent no-op — already discharged, or never granted), "
        "'blocked' (the engine refused and nothing changed: nobody has "
        "claimed the burden, it is a standing duty, or the report came too "
        "late because the burden is violated or superseded; the message "
        "carries the reason), "
        "'unknown_burden' (the derived burden name is not declared in the "
        "current spec), 'no_op' (status isn't 'completed', or no "
        "authorizingPrescription -> MedicationRequest reference). 400 if "
        "the MedicationDispense resource is missing id/status."
    ),
)
def medication_dispense_event(dispense: dict) -> MedicationDispenseEventResponse:
    try:
        result = handle_medication_dispense_event(dispense, _runtime)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if result.action_taken not in ("discharged", "already_discharged", "blocked"):
        return MedicationDispenseEventResponse(
            fhir_medication_dispense_id=result.fhir_medication_dispense_id,
            fhir_status=result.fhir_status,
            fhir_provenance=result.fhir_provenance,
            action_taken=result.action_taken,
            message=result.message,
        )

    tr = result.transition
    km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON)
    updated_world = {
        "step": km.initial.step,
        "obligations": {
            oid: state.name for oid, state in sorted(km.initial.obligation_states)
        },
        "actors": {
            actor: status.name for actor, status in sorted(km.initial.actor_states)
        },
    }
    score = km.utility_for_objective(_active_community, km.initial)
    prop = f"objective_satisfied:{_active_community}"
    reachable = km.EF(km.initial, prop)

    return MedicationDispenseEventResponse(
        fhir_medication_dispense_id=result.fhir_medication_dispense_id,
        fhir_status=result.fhir_status,
        fhir_provenance=result.fhir_provenance,
        action_taken=result.action_taken,
        message=result.message,
        burden_name=result.burden_name,
        tick=tr.tick,
        authority=tr.actor_name,
        outcome=tr.outcome,
        effects=list(tr.effects),
        updated_world=updated_world,
        new_objective_score=round(score, 4),
        objective_reachable=reachable,
    )


# ── Endpoint 6: POST /reset ───────────────────────────────────────────────────

@app.post(
    "/reset",
    summary="Reset the runtime to the initial state of the active scenario",
    description="Re-parses the currently active scenario (see _SCENARIO_BUILDERS"
                "[_active_scenario]) and re-enrols all actors, returning the "
                "runtime to its initial state.",
)
def reset_runtime() -> dict:
    global _runtime
    _runtime = _new_runtime(_active_scenario)
    _fhir_provenance_by_token.clear()
    return {
        "status": "reset",
        "message": f"Runtime reset to initial '{_active_scenario}' state",
    }


# ── Endpoint 7: GET /scenarios ────────────────────────────────────────────────

@app.get(
    "/scenarios",
    response_model=ScenarioListResponse,
    summary="List available scenarios and the currently active one",
)
def list_scenarios() -> ScenarioListResponse:
    return ScenarioListResponse(
        available_scenarios=list(_SCENARIO_BUILDERS.keys()),
        active_scenario=_active_scenario,
        active_community=_active_community,
    )


# ── Endpoint 8: POST /scenario/{scenario_name} ────────────────────────────────

_COMMUNITY_FOR_SCENARIO = {
    "gp_referral": "ReferralFederation",
    "ereferral":   "ReferralEpisodeCommunity",
    "referral":    "ReferralEpisodeCommunity",
    "erequesting_claiming": "DiagnosticReferralPoolCommunity",
    "public_data_portal": "ExternalAgentAccess",
    "external_agent_access": "ExternalAgentAccess",
}


# ── Debug: GET /debug/tokens ──────────────────────────────────────────────────

@app.get("/debug/tokens", summary="Return all current runtime token states")
def debug_tokens():
    return [
        {
            "holder": t.holder,
            "kind": t.kind,
            "token_name": t.token_name,
            "state": t.state,
            "for_action": t.for_action,
            "fhir_provenance": _fhir_provenance_by_token.get(t.token_name),
        }
        for t in _runtime.current_state().tokens
    ]


@app.post(
    "/scenario/{scenario_name}",
    response_model=ScenarioSwitchResponse,
    summary="Switch the active scenario and reset the runtime",
    description=(
        "Rebuilds the singleton runtime from the named scenario's builder. "
        "Known scenarios: the keys of _SCENARIO_BUILDERS, as listed by GET "
        "/scenarios. "
        "Returns 404 for an unknown scenario name."
    ),
)
def switch_scenario(scenario_name: str) -> ScenarioSwitchResponse:
    global _runtime, _active_scenario, _active_community
    if scenario_name not in _SCENARIO_BUILDERS:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown scenario '{scenario_name}'. "
                   f"Available: {list(_SCENARIO_BUILDERS.keys())}",
        )
    _runtime = _new_runtime(scenario_name)
    _active_scenario = scenario_name
    _active_community = _COMMUNITY_FOR_SCENARIO[scenario_name]
    _fhir_provenance_by_token.clear()
    return ScenarioSwitchResponse(
        active_scenario=_active_scenario,
        community=_active_community,
        message=f"Runtime switched to '{scenario_name}' scenario.",
    )


# ── Endpoint 9: GET /kripke/witness ─────────────────────────────────────────

@app.get(
    "/kripke/witness",
    summary="Extract the shortest witness path to a proposition, for the active scenario",
    description=(
        "Builds a KripkeModel for the currently active scenario (see GET "
        "/scenarios / POST /scenario/{name} to change it) -- hybrid (default) "
        "via build_kripke_from_runtime() over the shared _runtime singleton, "
        "same as every other endpoint in this API, or spec-only via "
        "build_kripke_model() over the active scenario's parsed .el file. "
        "Returns extract_witness_path()'s shortest BFS path from the initial "
        "world to the first world satisfying `proposition` (e.g. "
        "'discharged:aiExaminationBurden', 'occurred:conductAIExamination'). "
        "witness_path is [] (200, not an error) if the proposition is never "
        "satisfied on any reachable world within the horizon. 400 for an "
        "unknown mode. scenario_name in the response reports whichever "
        "scenario was actually active for this request, since (unlike every "
        "other parameter here) it isn't something the caller supplied. "
        "'deadline_scale' (AM-110) scales every enforceable deadline d to "
        "ceil(d / k); it defaults to the active scenario's configured k "
        "(AM-111) and is echoed in the response."
    ),
)
def get_witness_path(
    proposition: str, mode: str = "hybrid", deadline_scale: Optional[int] = None,
) -> Dict:
    deadline_scale = _resolve_deadline_scale(deadline_scale)
    if mode not in ("hybrid", "spec"):
        raise HTTPException(
            status_code=400,
            detail=f"Unknown mode '{mode}'. Must be 'hybrid' or 'spec'.",
        )

    if mode == "hybrid":
        km = build_kripke_from_runtime(_runtime, horizon=_KRIPKE_HORIZON,
                                       deadline_scale=deadline_scale)
        source_spec = _runtime._spec
    else:
        result = parse(_SCENARIO_PATHS[_active_scenario], validate=False)
        if not result.ok:
            raise RuntimeError(f"{_active_scenario} parse failed: {result.errors}")
        km = build_kripke_model(result.model, horizon=_KRIPKE_HORIZON,
                                deadline_scale=deadline_scale)
        source_spec = result.model

    # 2.1.0-20: no witness for a proposition that names a standing duty, or
    # for all_discharged when the model tracks one: the verifier does not
    # model a standing duty's term end or breach.
    tracked = _standing_names(source_spec) & set(km.obligation_descriptors)
    kind, _, name = proposition.partition(":")
    if (kind in ("discharged", "violated") and name in tracked) or \
            (proposition == "all_discharged" and tracked):
        raise HTTPException(
            status_code=422,
            detail=f"{STANDING_NOT_MODELLED}: '{proposition}' depends on "
                   f"{', '.join(sorted(tracked)) if not name else repr(name)}, whose term end "
                   f"and breach the verifier does not model (clause to be confirmed)")

    return {
        "scenario_name": _active_scenario,
        "deadline_scale": km.deadline_scale,  # AM-110
        "witness_path": extract_witness_path(km, target_proposition=proposition),
    }
