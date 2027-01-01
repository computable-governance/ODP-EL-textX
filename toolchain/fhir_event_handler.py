"""
fhir_event_handler.py
======================
Layer 1 -> Layer 3 bridge: FHIR R4 Consent/Encounter resource events ->
runtime authorization/token state changes.

Standard reference: ISO/IEC 15414:2015 §6.6.4 (Authorization), §6.4/§7.8
(DeonticToken lifecycle, AM-22 triggered_by/EventDecl). AM-31
(Runtime.revoke_authorization, toolchain/el_engine.py) and Runtime.fire_event()
(toolchain/el_engine.py/el_runtime.py, built on the AM-22 triggered_by
mechanism) are the underlying engine primitives this module calls into —
this module does not duplicate that logic, it only decides when to call it
from a FHIR event.

Scope (rule numbers per FHIR_ODP_EL_Positioning_Notes):

R31 — Consent.status: active -> inactive (implemented here in full).
  A FHIR Consent resource transitioning to status "inactive" represents
  patient withdrawal of consent. handle_consent_event() calls
  Runtime.revoke_authorization("patientDataAuthorization") directly
  (in-process; this module does not itself make an HTTP call) — the same
  engine path already exercised by POST /authorizations/{name}/revoke in
  el_api.py. This supersedes patientRecordAccessPermitByAuthorization and
  activates patientRecordAccessEmbargo (see AM-31, AM-31b). The FHIR
  Consent.id is carried through as fhir_provenance on the result. A refused
  revoke reports "blocked", and a revoke of a permit already expired, which
  changes nothing, reports "already_expired" (2.5.0-1).

R30 — Consent.status: active (Option B, live grant/reinstate; implemented
  here in full, 2026-08-13).
  A FHIR Consent bundle with status="active" received AFTER runtime
  construction calls Runtime.reinstate_authorization(authorization_name)
  directly (in-process, the same pattern R31 already established for
  revoke). reinstate_authorization() (AM-31 mirror, el_engine.py) handles
  both directions with a single branch: if the permit was previously
  granted (most likely 'superseded' from a prior revoke), it is
  transitioned back to 'active'; if it was never granted at all, it is
  instantiated and granted fresh to the Authorization's to_agent. Either
  way, if an on_revocation embargo is currently 'active' for this
  authorization, it is transitioned to 'lifted' — a state distinct from
  'superseded' (which means a Permit lost governance to an Embargo, the
  opposite relationship). The FHIR Consent.id is carried through as
  fhir_provenance on the result, mirroring R31. A refused reinstate, under
  a strict burden or of a permit expired for every holder, reports
  "blocked" (2.5.0-1): a fresh active Consent does not restore an expired
  permit.
  A FHIR Consent bundle with status="active" received BEFORE runtime
  construction still determines the initial authorization state via
  build_from_spec()/build_from_federation() or the hand-written scenario
  builders in el_api.py, as before — this section only concerns events
  arriving after construction.

R26-R29 probe — Encounter.status: finished -> fires 'encounterConcluded'
  event (probe-tier; see docs/CONCEPTS_INDEX.md "Toolchain implementation
  priority sequencing", item #1). handle_encounter_event() calls
  Runtime.fire_event() directly (in-process), activating any token whose
  triggered_by matches the fired event name — currently only
  referralInitiationBurden in scenarios/referral/referral_scenario.el,
  via the AM-22 triggered_by/EventDecl mechanism (el_engine.py Step 7c /
  _activate_triggered_tokens(), shared with action-driven emits).

  Unlike R31's revoke_authorization(), fire_event() never raises for an
  unrecognised event name — a mismatched or unwired event is silently a
  no-op at the engine level (empty triggered set, empty effects log).
  handle_encounter_event() does NOT collapse this into the same
  action_taken as a genuine activation: it inspects the returned
  TransitionRecord.effects and reports three distinct outcomes —
    "fired"           — event fired AND at least one token's triggered_by
                         matched (transition.effects non-empty).
    "fired_no_match"  — event genuinely fired via Runtime.fire_event()
                         (tick advances, a ledger entry is recorded) but no
                         token was activated, so transition.effects is
                         empty: either no token has triggered_by set to this
                         event name, or none that does is still pending
                         (AM-100 part 2 — e.g. a repeated event after the
                         token was discharged).
                         This is the case that would otherwise be a silent
                         no-op if action_taken were not distinguished from
                         "fired".
    "no_op"           — status is not "finished"/"cancelled"/
                         "entered-in-error"; fire_event() is never called
                         at all, and transition stays None.
  event_name/transition are set for both "fired" and "fired_no_match"
  (fire_event() was actually called in both cases); only "no_op" leaves
  them None.

  status="cancelled"/"entered-in-error" raise ValueError — no clinical
  decision occurred; this is a bootstrap-time integrity gap, not a
  recoverable no-op (mirrors extract_encounter_context's existing error
  philosophy, fhir_mapper.py).

  This is a probe-only wiring of the fire_event()/triggered_by mechanism —
  it does NOT implement the full Encounter.status-driven token-state
  seeding design (status -> state mapping table, deadline computation,
  etc.) tracked as item #1 in docs/CONCEPTS_INDEX.md's priority
  sequencing; that remains future work.

R37b — Procedure.status: completed -> discharges the burden its ordering
  ServiceRequest created (DN_009 §2.5, live half; R37a, fhir_mapper.py, is
  the static provenance-only half). handle_procedure_event() calls
  Runtime.discharge_burden() (AM-68) directly (in-process).

  Architecturally different from R31/R30/R26-R29 above: those all target a
  single, fixed, scenario-specific name (PATIENT_DATA_AUTHORIZATION,
  ENCOUNTER_CONCLUDED_EVENT) — "one well-known target, this event either
  matches it or doesn't." R37b cannot work that way: which burden to
  discharge depends on which ServiceRequest the incoming Procedure
  fulfils, so there is no fixed-name constant here. burden_name is
  derived dynamically per call: burden_name =
  f"{_sanitize_id(f'ServiceRequest/{sr_id}')}Obligation" — the exact same
  naming convention fhir_mapper.py's R05/R07 rule uses to generate the
  burden in the first place (fhir_mapper.py's _map_service_request).

  _sanitize_id is imported directly from fhir_mapper, not duplicated.
  This codebase has two live precedents for the import-vs-duplicate
  choice: el_kripke.py imports _build_obligation_descriptors/
  _parse_deadline_steps directly from el_engine.py (Layer 4 depending on
  Layer 3's actual computation), while el_engine.py deliberately
  duplicates _build_group_index from el_kripke.py "per the Layer 3/Layer
  4 independence architecture" (AM-57) rather than import it. That
  independence principle is specifically about keeping the two CORE
  domain-independent governance layers decoupled from each other — it
  does not apply here: fhir_mapper.py and fhir_event_handler.py are both
  Layer 1 (FHIR-specific) modules already, sibling bridges, not
  independent core layers. More importantly, burden_name here isn't a
  self-contained algorithm computed fresh from each caller's own model
  (like _build_group_index is) — it must stay byte-identical to a name
  fhir_mapper.py already burned into a previously-generated .el file. A
  duplicated copy of _sanitize_id could silently drift from the real one
  (e.g. a future regex fix), making every live discharge attempt fail to
  find its target with no warning beyond a generic "unknown_burden". This
  matches the el_kripke/el_engine import precedent far more closely than
  the AM-57 duplication one: import, don't duplicate.

  status == "completed" AND .basedOn resolves to a ServiceRequest
  reference is the only qualifying case — same status-qualification
  finding as R37a (fhir_mapper.py), confirmed there against the real AU
  Procedure profile's event-status binding: "not-done" is the explicit
  negative, the rest (preparation/in-progress/on-hold/stopped/
  entered-in-error/unknown) are incomplete or erroneous states. Reused
  here, not re-derived.

R38b — MedicationDispense.status: completed -> discharges the burden its
  authorizing MedicationRequest created (touchpoint 5, medicines
  management; R38a, fhir_mapper.py, is the static provenance-only half).
  handle_medication_dispense_event() calls Runtime.discharge_burden()
  (AM-68) directly — structurally identical to R37b (same dynamic
  burden_name derivation, no fixed-name constant, same
  discharged/already_discharged/blocked/unknown_burden split, same KeyError
  caught inside the handler rather than propagated), with two field-level
  differences confirmed against the real au-medicationdispense profile,
  not assumed:
    - The linking field is .authorizingPrescription, not .basedOn.
    - burden_name is derived from the MedicationRequest id:
      f"{_sanitize_id(f'MedicationRequest/{mr_id}')}Obligation" — the
      same naming convention fhir_mapper.py's R38 rule uses to generate
      the burden in the first place (_map_medication_request).
  status == "completed" is the only qualifying case —
  MedicationDispense.status has its own value set (medicationdispense-
  status), distinct from Procedure's event-status: "declined" is this
  enum's explicit negative (mirroring "not-done"'s role), the rest
  (preparation/in-progress/cancelled/on-hold/stopped/entered-in-error/
  unknown) are incomplete or erroneous states. Confirmed against the real
  AU MedicationDispense profile during R38's own grounding, reused here.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from el_engine import TransitionRecord
from el_runtime import Runtime
from fhir_mapper import _sanitize_id

# Scenario-specific: the single patient-consent Authorization declared in
# scenarios/referral/referral_scenario.el (and gp_referral_scenario.el).
# Passed as a default parameter rather than hardwired so callers targeting
# a different scenario's authorization name can override it.
PATIENT_DATA_AUTHORIZATION = "patientDataAuthorization"

# Scenario-specific: the single Encounter-triggered event declared in
# scenarios/referral/referral_scenario.el (GPPracticeCommunity's events
# list, R26-R29 probe). Passed as a default parameter rather than hardwired
# so callers targeting a different scenario's event name can override it.
ENCOUNTER_CONCLUDED_EVENT = "encounterConcluded"


@dataclass(frozen=True)
class ConsentEventResult:
    """Outcome of feeding one FHIR Consent resource to handle_consent_event()."""
    fhir_consent_id: str
    fhir_status: str
    action_taken: str              # "revoked" | "reinstated" | "already_active" | "already_expired" | "blocked" | "no_op"
    message: str                   # for "blocked", carries the engine's reason
    fhir_provenance: str           # == fhir_consent_id; carried for API-layer stamping
    authorization_name: Optional[str] = None   # set unless action_taken == "no_op"
    transition: Optional[TransitionRecord] = None   # set unless action_taken == "no_op"


@dataclass(frozen=True)
class ProcedureEventResult:
    """Outcome of feeding one FHIR Procedure resource to handle_procedure_event().

    action_taken is one of "discharged" | "already_discharged" | "blocked" |
    "no_op" | "unknown_burden" — see handle_procedure_event()'s docstring for
    exactly what each means. burden_name is set whenever a burden name was
    actually derived ("discharged", "already_discharged", "blocked",
    "unknown_burden") — only "no_op" leaves it None, since no ServiceRequest
    reference (or no qualifying status) means there was nothing to derive a
    name from.
    """
    fhir_procedure_id: str
    fhir_status: str
    action_taken: str              # "discharged" | "already_discharged" | "blocked" | "no_op" | "unknown_burden"
    message: str                   # for "blocked", carries the engine's reason
    fhir_provenance: str           # == fhir_procedure_id; carried for API-layer stamping
    burden_name: Optional[str] = None                # None only when action_taken == "no_op"
    transition: Optional[TransitionRecord] = None     # set only for "discharged"/"already_discharged"/"blocked"


@dataclass(frozen=True)
class MedicationDispenseEventResult:
    """Outcome of feeding one FHIR MedicationDispense resource to
    handle_medication_dispense_event().

    action_taken is one of "discharged" | "already_discharged" | "blocked" |
    "no_op" | "unknown_burden" — structurally identical to
    ProcedureEventResult (see the module docstring's R38b section).
    burden_name is set whenever a burden name was actually derived
    ("discharged", "already_discharged", "blocked", "unknown_burden") —
    only "no_op" leaves it None.
    """
    fhir_medication_dispense_id: str
    fhir_status: str
    action_taken: str              # "discharged" | "already_discharged" | "blocked" | "no_op" | "unknown_burden"
    message: str                   # for "blocked", carries the engine's reason
    fhir_provenance: str           # == fhir_medication_dispense_id; carried for API-layer stamping
    burden_name: Optional[str] = None                # None only when action_taken == "no_op"
    transition: Optional[TransitionRecord] = None     # set only for "discharged"/"already_discharged"/"blocked"


@dataclass(frozen=True)
class EncounterEventResult:
    """Outcome of feeding one FHIR Encounter resource to handle_encounter_event().

    action_taken is one of "fired" | "fired_no_match" | "no_op" — see the
    module docstring's R26-R29 probe section for exactly what each means.
    event_name/transition are set for "fired" and "fired_no_match" alike
    (fire_event() was actually called in both); only "no_op" leaves them None.
    """
    fhir_encounter_id: str
    fhir_status: str
    action_taken: str              # "fired" | "fired_no_match" | "no_op"
    message: str
    fhir_provenance: str           # == fhir_encounter_id; carried for API-layer stamping
    event_name: Optional[str] = None                # None only when action_taken == "no_op"
    transition: Optional[TransitionRecord] = None    # None only when action_taken == "no_op"


def _blocked_consent_result(
    consent_id: str, status: str, authorization_name: str, tr: TransitionRecord,
) -> ConsentEventResult:
    """2.5.0-1: the result of a Consent event the engine refused. Nothing
    changed; the message carries the engine's reason."""
    return ConsentEventResult(
        fhir_consent_id=consent_id,
        fhir_status=status,
        action_taken="blocked",
        message=(
            f"Consent '{consent_id}' status={status}: authorization "
            f"'{authorization_name}' unchanged, refused: {tr.reason}"
        ),
        fhir_provenance=consent_id,
        authorization_name=authorization_name,
        transition=tr,
    )


def handle_consent_event(
    consent: dict,
    runtime: Runtime,
    authorization_name: str = PATIENT_DATA_AUTHORIZATION,
) -> ConsentEventResult:
    """
    Apply a FHIR R4 Consent resource event to `runtime`.

    2.5.0-1: on both branches below, outcome "blocked" is tested first and
    reports action_taken "blocked", with the engine's reason in the message.
    The engine refuses during a strict freeze, and refuses a reinstate when
    every instance of the permit is expired.

    status == "inactive" (R31): revokes `authorization_name` via
      Runtime.revoke_authorization(), which supersedes the permit it
      grants and activates its on_revocation embargo. If every instance
      is expired the revoke changes nothing and the state's tick does not
      move; that reports "already_expired", with the engine's note lines.
    status == "active" (R30 Option B): (re-)establishes `authorization_name`
      via Runtime.reinstate_authorization(). reinstate_authorization()
      never raises for an already-active permit, so this branch inspects
      the returned TransitionRecord.effects to distinguish a genuine
      reinstatement ("reinstated") from a call that found the permit
      already active with nothing to change ("already_active") — the same
      effects-inspection mechanism handle_encounter_event() (below) uses
      to distinguish "fired" from "fired_no_match", verified by reading
      that function directly. There is no API endpoint wrapping
      handle_encounter_event() to compare against, so this is a mechanism
      match at the handler level only, not a verified match to any
      existing API response shape — el_api.py's decision to give
      "already_active" the same full response shape as "reinstated"
      (tick/authority/outcome all populated) was made on its own merits
      (a real TransitionRecord exists either way), not against precedent.
      Every label on these two branches carries the real transition on
      the result; only the true no-op below (status not
      "active"/"inactive") leaves transition as None.
    any other status: no-op; not a recognised event by this handler.

    Raises ValueError if the Consent resource is missing 'id' or 'status'.
    Raises KeyError if authorization_name is not declared in the runtime's
    spec, or has no on_revocation embargo — the same failure mode as
    Runtime.revoke_authorization() itself (AM-31); callers (e.g. the
    POST /fhir/consent-events endpoint) are expected to translate this to
    an error response the same way revoke_authorization_endpoint() does.
    """
    consent_id = consent.get("id")
    status = consent.get("status")
    if not consent_id:
        raise ValueError("Consent resource missing required 'id' field")
    if not status:
        raise ValueError("Consent resource missing required 'status' field")

    if status == "inactive":
        tr = runtime.revoke_authorization(authorization_name)
        if tr.outcome == "blocked":
            return _blocked_consent_result(consent_id, status, authorization_name, tr)
        # An applied revoke moves the state past the record's tick.
        if runtime.current_state().tick == tr.tick:
            return ConsentEventResult(
                fhir_consent_id=consent_id,
                fhir_status=status,
                action_taken="already_expired",
                message=(
                    f"Consent '{consent_id}' status=inactive: the permit of "
                    f"authorization '{authorization_name}' is already expired "
                    f"— nothing changed; {'; '.join(tr.effects)}."
                ),
                fhir_provenance=consent_id,
                authorization_name=authorization_name,
                transition=tr,
            )
        return ConsentEventResult(
            fhir_consent_id=consent_id,
            fhir_status=status,
            action_taken="revoked",
            message=(
                f"Consent '{consent_id}' status=inactive: revoked "
                f"authorization '{authorization_name}'."
            ),
            fhir_provenance=consent_id,
            authorization_name=authorization_name,
            transition=tr,
        )

    if status == "active":
        tr = runtime.reinstate_authorization(authorization_name)
        if tr.outcome == "blocked":
            return _blocked_consent_result(consent_id, status, authorization_name, tr)
        if tr.effects:
            return ConsentEventResult(
                fhir_consent_id=consent_id,
                fhir_status=status,
                action_taken="reinstated",
                message=(
                    f"Consent '{consent_id}' status=active: reinstated "
                    f"authorization '{authorization_name}', "
                    f"{'; '.join(tr.effects)}."
                ),
                fhir_provenance=consent_id,
                authorization_name=authorization_name,
                transition=tr,
            )
        return ConsentEventResult(
            fhir_consent_id=consent_id,
            fhir_status=status,
            action_taken="already_active",
            message=(
                f"Consent '{consent_id}' status=active: authorization "
                f"'{authorization_name}' was already active — nothing "
                "changed."
            ),
            fhir_provenance=consent_id,
            authorization_name=authorization_name,
            transition=tr,
        )

    return ConsentEventResult(
        fhir_consent_id=consent_id,
        fhir_status=status,
        action_taken="no_op",
        message=(
            f"Consent '{consent_id}' status='{status}' is not handled by "
            "this event handler (only 'active' and 'inactive' are wired; "
            "R31 handles 'inactive', R30 handles 'active' as a no-op)."
        ),
        fhir_provenance=consent_id,
    )


def handle_encounter_event(
    encounter: dict,
    runtime: Runtime,
    event_name: str = ENCOUNTER_CONCLUDED_EVENT,
) -> EncounterEventResult:
    """
    Apply a FHIR R4 Encounter resource event to `runtime`.

    status == "finished" (R26-R29 probe): fires `event_name` (default
      'encounterConcluded') via Runtime.fire_event(). Runtime.fire_event()
      never raises for an unmatched event name, so this branch inspects the
      returned TransitionRecord.effects to distinguish a genuine activation
      ("fired") from a fire that matched no token's triggered_by
      ("fired_no_match") — see module docstring for full detail. Both
      outcomes carry the real transition on the result; only the true
      no-op below (status not "finished") leaves transition as None.
    status == "cancelled" or "entered-in-error": raises ValueError — no
      clinical decision occurred; this is a bootstrap-time integrity gap,
      not a recoverable no-op (mirrors extract_encounter_context's
      existing error philosophy, fhir_mapper.py).
    any other status (planned/arrived/triaged/in-progress/onleave/unknown):
      no-op; not yet handled by this handler. fire_event() is not called.

    Raises ValueError if the Encounter resource is missing 'id' or 'status',
    or if status is 'cancelled'/'entered-in-error'.
    """
    encounter_id = encounter.get("id")
    status = encounter.get("status")
    if not encounter_id:
        raise ValueError("Encounter resource missing required 'id' field")
    if not status:
        raise ValueError("Encounter resource missing required 'status' field")

    if status == "finished":
        tr = runtime.fire_event(event_name, source=f"fhir:Encounter/{encounter_id}")
        if tr.effects:
            return EncounterEventResult(
                fhir_encounter_id=encounter_id,
                fhir_status=status,
                action_taken="fired",
                message=(
                    f"Encounter '{encounter_id}' status=finished: fired event "
                    f"'{event_name}', activating: {'; '.join(tr.effects)}."
                ),
                fhir_provenance=encounter_id,
                event_name=event_name,
                transition=tr,
            )
        return EncounterEventResult(
            fhir_encounter_id=encounter_id,
            fhir_status=status,
            action_taken="fired_no_match",
            message=(
                f"Encounter '{encounter_id}' status=finished: fired event "
                f"'{event_name}', but no pending token has "
                f"triggered_by='{event_name}' — nothing was activated."
            ),
            fhir_provenance=encounter_id,
            event_name=event_name,
            transition=tr,
        )

    if status in ("cancelled", "entered-in-error"):
        raise ValueError(
            f"Encounter '{encounter_id}' status='{status}': no clinical "
            "decision occurred — this is a bootstrap-time integrity gap, "
            "not a recoverable no-op (mirrors extract_encounter_context's "
            "error philosophy, fhir_mapper.py)."
        )

    return EncounterEventResult(
        fhir_encounter_id=encounter_id,
        fhir_status=status,
        action_taken="no_op",
        message=(
            f"Encounter '{encounter_id}' status='{status}' is not handled "
            "by this event handler (only 'finished' fires an event; "
            "'cancelled' and 'entered-in-error' raise ValueError)."
        ),
        fhir_provenance=encounter_id,
    )


def handle_procedure_event(
    procedure: dict,
    runtime: Runtime,
) -> ProcedureEventResult:
    """
    Apply a FHIR R4 Procedure resource event to `runtime` — R37b, the live
    half of DN_009 §2.5's static/live split (R37a, fhir_mapper.py, is the
    static provenance-only half; see this module's docstring for the full
    architectural comparison against R31/R30/R26-R29's fixed-name shape).

    status == "completed" with a .basedOn reference to a ServiceRequest:
      derives burden_name = f"{_sanitize_id(f'ServiceRequest/{sr_id}')}Obligation"
      (the same naming convention fhir_mapper.py's R05/R07 rule uses) and
      calls Runtime.discharge_burden() (AM-68).
        - TransitionRecord.discharged non-empty -> "discharged" (a real
          transition happened).
        - TransitionRecord.discharged empty (AM-68's no-op signal — the
          burden was already discharged, or had no live TokenInstance at
          all) -> "already_discharged". AM-68 does not distinguish those
          two sub-cases at the engine level; neither does this handler.
        - TransitionRecord.outcome 'blocked' -> "blocked", with the engine's
          reason in the message (2.6.0-4): nobody has taken the burden
          (every instance claimable or lapsed), it is a standing duty, or
          the report came too late (no instance open, one violated or
          superseded). Nothing changed.
        - discharge_burden() raises KeyError (burden_name not declared as
          a DeonticToken at all, or declared with a kind other than
          'burden') -> "unknown_burden". Caught here, not propagated —
          unlike handle_consent_event's fixed authorization_name (checked
          once, up front, by the endpoint's own known_auths lookup before
          this handler is ever called), burden_name is derived fresh on
          every call from whatever ServiceRequest this Procedure happens
          to reference, so "not declared" is a normal per-call outcome
          here, not a precondition the caller could have checked in
          advance.
    status != "completed", or no basedOn -> ServiceRequest reference at
      all: "no_op" — mirrors R37a's own status-qualification finding (see
      module docstring).

    Raises ValueError if the Procedure resource is missing 'id' or 'status'.
    """
    procedure_id = procedure.get("id")
    status = procedure.get("status")
    if not procedure_id:
        raise ValueError("Procedure resource missing required 'id' field")
    if not status:
        raise ValueError("Procedure resource missing required 'status' field")

    if status != "completed":
        return ProcedureEventResult(
            fhir_procedure_id=procedure_id,
            fhir_status=status,
            action_taken="no_op",
            message=(
                f"Procedure '{procedure_id}' status='{status}' is not "
                "'completed' — not handled by this event handler (only a "
                "completed Procedure can trigger a discharge attempt)."
            ),
            fhir_provenance=procedure_id,
        )

    sr_ref = next(
        (
            ref_dict.get("reference", "")
            for ref_dict in procedure.get("basedOn", [])
            if ref_dict.get("reference", "").startswith("ServiceRequest/")
        ),
        None,
    )
    if sr_ref is None:
        return ProcedureEventResult(
            fhir_procedure_id=procedure_id,
            fhir_status=status,
            action_taken="no_op",
            message=(
                f"Procedure '{procedure_id}' status=completed, but has no "
                "basedOn reference to a ServiceRequest — nothing to "
                "discharge."
            ),
            fhir_provenance=procedure_id,
        )

    sr_id = sr_ref.split("/", 1)[1]
    burden_name = f"{_sanitize_id(f'ServiceRequest/{sr_id}')}Obligation"

    try:
        tr = runtime.discharge_burden(burden_name)
    except KeyError as e:
        return ProcedureEventResult(
            fhir_procedure_id=procedure_id,
            fhir_status=status,
            action_taken="unknown_burden",
            message=(
                f"Procedure '{procedure_id}' status=completed, based on "
                f"{sr_ref}, but burden '{burden_name}' is not declared in "
                f"the current spec: {e}"
            ),
            fhir_provenance=procedure_id,
            burden_name=burden_name,
        )

    if tr.discharged:
        return ProcedureEventResult(
            fhir_procedure_id=procedure_id,
            fhir_status=status,
            action_taken="discharged",
            message=(
                f"Procedure '{procedure_id}' status=completed: discharged "
                f"burden '{burden_name}' ({'; '.join(tr.effects)})."
            ),
            fhir_provenance=procedure_id,
            burden_name=burden_name,
            transition=tr,
        )

    if tr.outcome == "blocked":   # 2.6.0-4
        return ProcedureEventResult(
            fhir_procedure_id=procedure_id,
            fhir_status=status,
            action_taken="blocked",
            message=(
                f"Procedure '{procedure_id}' status=completed: burden "
                f"'{burden_name}' unchanged, refused: {tr.reason}"
            ),
            fhir_provenance=procedure_id,
            burden_name=burden_name,
            transition=tr,
        )

    return ProcedureEventResult(
        fhir_procedure_id=procedure_id,
        fhir_status=status,
        action_taken="already_discharged",
        message=(
            f"Procedure '{procedure_id}' status=completed: burden "
            f"'{burden_name}' was already discharged (or never granted) — "
            "nothing changed."
        ),
        fhir_provenance=procedure_id,
        burden_name=burden_name,
        transition=tr,
    )


def handle_medication_dispense_event(
    dispense: dict,
    runtime: Runtime,
) -> MedicationDispenseEventResult:
    """
    Apply a FHIR R4 MedicationDispense resource event to `runtime` — R38b,
    the live half of touchpoint 5's static/live split (R38a, fhir_mapper.py,
    is the static provenance-only half; see this module's docstring for the
    full comparison against R37b, which this mirrors structurally).

    status == "completed" with an .authorizingPrescription reference to a
      MedicationRequest: derives burden_name =
      f"{_sanitize_id(f'MedicationRequest/{mr_id}')}Obligation" (the same
      naming convention fhir_mapper.py's R38 rule uses) and calls
      Runtime.discharge_burden() (AM-68) — same discharged/
      already_discharged/blocked/unknown_burden split as handle_procedure_event(),
      same reasoning throughout (see that function's docstring; not
      repeated here).
    status != "completed", or no authorizingPrescription -> MedicationRequest
      reference at all: "no_op" — mirrors R38a's own status-qualification
      finding (see module docstring).

    Raises ValueError if the MedicationDispense resource is missing 'id'
    or 'status'.
    """
    dispense_id = dispense.get("id")
    status = dispense.get("status")
    if not dispense_id:
        raise ValueError("MedicationDispense resource missing required 'id' field")
    if not status:
        raise ValueError("MedicationDispense resource missing required 'status' field")

    if status != "completed":
        return MedicationDispenseEventResult(
            fhir_medication_dispense_id=dispense_id,
            fhir_status=status,
            action_taken="no_op",
            message=(
                f"MedicationDispense '{dispense_id}' status='{status}' is "
                "not 'completed' — not handled by this event handler (only "
                "a completed MedicationDispense can trigger a discharge "
                "attempt)."
            ),
            fhir_provenance=dispense_id,
        )

    mr_ref = next(
        (
            ref_dict.get("reference", "")
            for ref_dict in dispense.get("authorizingPrescription", [])
            if ref_dict.get("reference", "").startswith("MedicationRequest/")
        ),
        None,
    )
    if mr_ref is None:
        return MedicationDispenseEventResult(
            fhir_medication_dispense_id=dispense_id,
            fhir_status=status,
            action_taken="no_op",
            message=(
                f"MedicationDispense '{dispense_id}' status=completed, but "
                "has no authorizingPrescription reference to a "
                "MedicationRequest — nothing to discharge."
            ),
            fhir_provenance=dispense_id,
        )

    mr_id = mr_ref.split("/", 1)[1]
    burden_name = f"{_sanitize_id(f'MedicationRequest/{mr_id}')}Obligation"

    try:
        tr = runtime.discharge_burden(burden_name)
    except KeyError as e:
        return MedicationDispenseEventResult(
            fhir_medication_dispense_id=dispense_id,
            fhir_status=status,
            action_taken="unknown_burden",
            message=(
                f"MedicationDispense '{dispense_id}' status=completed, "
                f"based on {mr_ref}, but burden '{burden_name}' is not "
                f"declared in the current spec: {e}"
            ),
            fhir_provenance=dispense_id,
            burden_name=burden_name,
        )

    if tr.discharged:
        return MedicationDispenseEventResult(
            fhir_medication_dispense_id=dispense_id,
            fhir_status=status,
            action_taken="discharged",
            message=(
                f"MedicationDispense '{dispense_id}' status=completed: "
                f"discharged burden '{burden_name}' ({'; '.join(tr.effects)})."
            ),
            fhir_provenance=dispense_id,
            burden_name=burden_name,
            transition=tr,
        )

    if tr.outcome == "blocked":   # 2.6.0-4
        return MedicationDispenseEventResult(
            fhir_medication_dispense_id=dispense_id,
            fhir_status=status,
            action_taken="blocked",
            message=(
                f"MedicationDispense '{dispense_id}' status=completed: burden "
                f"'{burden_name}' unchanged, refused: {tr.reason}"
            ),
            fhir_provenance=dispense_id,
            burden_name=burden_name,
            transition=tr,
        )

    return MedicationDispenseEventResult(
        fhir_medication_dispense_id=dispense_id,
        fhir_status=status,
        action_taken="already_discharged",
        message=(
            f"MedicationDispense '{dispense_id}' status=completed: burden "
            f"'{burden_name}' was already discharged (or never granted) — "
            "nothing changed."
        ),
        fhir_provenance=dispense_id,
        burden_name=burden_name,
        transition=tr,
    )
