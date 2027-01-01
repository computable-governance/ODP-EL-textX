# FHIR R4 → DSL-EL Governance Mapping Specification

**Version:** 1.1 — August 2026 (R23-R32 sections added; ground-truthed against
live code and full commit history)  
**Authors:** ComputableGovernance Research Programme  
**Status:** Draft — for inclusion in EDOC 2026 submission

---

## 1. Purpose

This document specifies the formal mapping between FHIR R4 resources and
ODP-EL governance constructs (ISO/IEC 15414:2015). It extends Table 2 of
the position paper "DSL + LLM as Complementary Layers" (May 2026) from a
conceptual comparison to a validated, implemented transformation.

The mapping is implemented in `fhir_mapper.py` and validated end-to-end:
a FHIR R4 Bundle is transformed into a DSL-EL `.el` specification, which
is then parsed, semantically validated, and run through the Layer 4
Kripke verifier (`el_kripke.py`).

---

## 2. Architectural Context

```
FHIR R4 Server (Layer 1 — data layer)
  Consent, ServiceRequest, Task, Practitioner, Organization, Patient, Device
        │
        │  fhir_mapper.py  (Mediator — translation layer)
        ▼
DSL-EL Specification (Layer 2 — governance layer)
  party, agent, burden, permit, embargo, commitment, delegation, authorization
        │
        ├──► el_validator.py  (structural consistency)
        ├──► el_reasoner.py   (accountability chain queries)
        └──► el_kripke.py     (modal verification + BDI recommendation)
```

**Key principle:** FHIR records *what* happened (data layer). DSL-EL specifies
*who is accountable* and *what must happen* (governance layer). The mapping
makes the governance layer computable from the data layer.

---

## 3. Mapping Rules

### 3.1 Demographic Resources → Object Declarations

| ID  | FHIR Source | FHIR Element | DSL-EL Target | Notes |
|-----|-------------|--------------|---------------|-------|
| R01 | Organization | Organization.name | `party` | Data controller; root of accountability chain |
| R02 | Patient | Patient.name | `party` | Data subject; not in delegation chain |
| R03 | Practitioner | Practitioner.qualification | `party` or `agent` | Agent if appears as Task.owner; party otherwise |
| R04 | Device | Device.deviceName | `agent` | AI system acting under delegation |

**R03 elaboration:** A Practitioner who requests services (appears in
`ServiceRequest.requester`) is a party — accountable in their own right.
A Practitioner who fulfils tasks (appears in `Task.owner`) is an agent —
acting on behalf of the requesting party.

---

### 3.2 ServiceRequest → Commitment and Burden

| ID  | FHIR Element | DSL-EL Target | Notes |
|-----|--------------|---------------|-------|
| R05 | ServiceRequest | `CommitmentDecl` | Root of the accountability chain |
| R06 | ServiceRequest.requester | `CommitmentDecl.by` | Party making the commitment |
| R07 | ServiceRequest.code / .note | obligation text + `burden` token | Note text preferred; code.text as fallback |
| R08 | ServiceRequest.occurrenceDateTime | `deadline` on burden | Converted to abstract step count by Kripke builder |

**R07 elaboration:** If the ServiceRequest note contains keywords "consent",
"inform", or "seek", the generated burden receives `discharge_mode: strict`
and `priority: critical`. This implements the governance intent that consent
obligations are non-deferrable.

**R06 elaboration (fixed 2026-08-30):** ODP-EL accountability convention
puts `commitment.by` at the organisational/practice level, not the
individual clinician — `_resolve_commitment_accountable_party`
(`fhir_mapper.py`) resolves `ServiceRequest.requester` accordingly. A
`requester` referencing a `PractitionerRole` directly (standard AU Core
practice) is looked up via a direct `by_ref` dict lookup and resolved in
three tiers: (a) `PractitionerRole.organization` set — resolves cleanly
to that organisation, no warning; (b) no `.organization` — falls back to
the `PractitionerRole`'s own `.practitioner` reference, with a warning
(safe: R03 declares every `Practitioner` present in the bundle as an
object regardless of role); (c) the `PractitionerRole` isn't in the
bundle at all, or has neither field set — falls back to the raw
reference, with a warning that it may not resolve to any declared
object (same worst-case risk the pre-existing `Practitioner`-only
fallback already accepted). A `requester` referencing a `Practitioner`
directly is resolved via a bundle-wide `PractitionerRole` search
(unchanged). See `docs/CONCEPTS_INDEX.md`'s "PractitionerRole-as-
requester crashes validation entirely" (2026-08-30) for the real
ConnectedCare data that surfaced the original gap — see
`tests/test_fhir_mapper_practitioner_role_requester.py`.

**R06 holds-clause emission (fixed 2026-08-30):** the same accountable
party resolved above for `commitment.by` is now also granted the burden
directly — a `holds <burden>` clause is emitted inside that party's
declared object body, but only when the resolved el_id actually names a
declared `ELObject` (checked at map time, since demographics — R01/R02/
R03/R04 — are always mapped before `ServiceRequest`s). When it doesn't
(the tier (c) dangling case above), the burden is left ungranted — never
fabricate a holder the bundle doesn't support — and an `[R06] UNRESOLVED
holder` tag is added to the burden's own description instead. This
closes `docs/CONCEPTS_INDEX.md`'s "Mapper-generated burdens are declared
but never granted (no live TokenInstance)" (2026-08-30) for this path —
`Runtime.build_from_spec()` now produces a real, live `TokenInstance` for
every burden whose accountable party resolves cleanly. **Scoped to
R05-R08 only** — R16/R17 (`Consent` → `permit`/`embargo` via
`Authorization`, §3.4 below) has the identical underlying gap (confirmed,
not assumed: even the hand-authored `referral_scenario.el` cannot use a
`holds` clause for an `Authorization`-granted permit — `el_api.py`'s
scenario builders hand-maintain a hardcoded `grant_token()` list instead)
and remains unfixed, deliberately out of scope for this pass. See
`tests/test_fhir_mapper_holds_clause.py`.

**Pathology-stage worked example (2026-09-22):** R05-R08 against a
pathology-context `ServiceRequest` — requester is the pathology provider
org itself, not a GP practice referring outward — was previously only
exercised indirectly. `tests/test_fhir_mapper_pathology_stage1_composition.py`
(ConnectedCare Stage 1) proves R05-R08 fires correctly for this stage AND
that R40 (§3.17)'s holder resolution genuinely chains onto this rule's
`Commitment.by` output, not just structurally similar output produced
independently. No mapper code changed — both rules were already generic.

---

### 3.3 Task → Delegation Chain

| ID  | FHIR Element | DSL-EL Target | Notes |
|-----|--------------|---------------|-------|
| R09 | Task | `DelegationDecl` | One delegation per Task |
| R10 | Task.requester | `DelegationDecl.from` | Delegator (principal) |
| R11 | Task.owner | `DelegationDecl.to` | Delegate (agent) |
| R12 | Task.basedOn → ServiceRequest | traces to root commitment | Used to resolve obligation text and burden token |
| R13 | Task.partOf → Task | `sub_delegation_allowed: true` on parent | The *parent* delegation must allow sub-delegation |
| R14 | Task.restriction.period.end | `duration` on delegation | Deadline for task completion |
| R15 | Task.status | observation note | Maps to ObligationState: requested→PENDING, completed→DISCHARGED, failed→VIOLATED |

**R13 elaboration:** When a Task references a parent via `partOf`, the *parent*
Task's delegation is marked `sub_delegation_allowed: true`. The child Task then
creates a valid sub-delegation. This correctly implements §7.10.1 of ISO 15414.

**R15 elaboration:** Task.status is not directly encoded in the generated spec
(which represents the governance structure, not runtime state). It is recorded
as a comment and available for hybrid mode Kripke initialisation.

---

### 3.4 Consent → Tokens and Authorization

| ID  | FHIR Element | DSL-EL Target | Notes |
|-----|--------------|---------------|-------|
| R16 | Consent.provision.type = permit | `permit` token + `AuthorizationDecl` | One permit per provision |
| R17 | Consent.provision.type = deny | `embargo` token | Prohibition on the named action |
| R18 | Consent (creation act) | `AuthorizationDecl` | Consent is a formal speech act, not just a state |
| R19 | Consent.performer | `AuthorizationDecl.to_agent` | Agent receiving the authorization |
| R20 | Consent.organization | `AuthorizationDecl.authority` | Organization granting the authorization |
| R21 | Consent.provision.period | `deadline` on token | Consent validity window |
| R22 | Consent.status = inactive | `DeclarationDecl` | Withdrawal is a formal declaration |

**R16/R18 distinction:** FHIR records `provision.type = permit` as a state.
DSL-EL treats the corresponding consent act as an `AuthorizationDecl` —
a speech act with formal deontic consequences. This is the core of the
"consent as formal act" finding in Table 2 of the position paper.

**R17 elaboration:** Sub-provisions (`provision.provision[]`) within a Consent
resource map to additional embargo tokens. This handles the common pattern
of a top-level permit with specific purpose-based denials (e.g., permit for
treatment but deny for research).

**R22 elaboration:** When `Consent.status = inactive`, a `DeclarationDecl`
is generated. This makes withdrawal a traceable governance event — the
declaration discharges the accountability obligation to maintain consent.

---

### 3.5 Contract → Federation (R23+R24, merged)

| ID  | FHIR Element | DSL-EL Target | Notes |
|-----|--------------|----------------|-------|
| R23+R24 | Contract.signer[]/.term[]/.rule[] | `contract federation` block + `community_object` declarations | Merged rule, supersedes earlier OrganizationAffiliation-/Consent.policyRule-based proposals |

**Elaboration:** implemented as `extract_federation_from_contract()`
(AM-35). `Contract.signer[]` → `member:`/`represented_by`;
`Contract.term[]`/`.rule[]` → commented `normative_policy` stubs (not
auto-resolved to full `NormativePolicy` declarations). Standalone
extraction, deliberately not wired into `el_api.py`'s runtime bootstrap —
federation membership is standing structure, not a runtime event.

---

### 3.6 Domain — the R25 non-mappable case

| ID  | FHIR Element | DSL-EL Target | Notes |
|-----|--------------|----------------|-------|
| R25 | Organization.partOf | `DomainDecl` | Not mappable — see elaboration |

**Elaboration:** `Organization.partOf` expresses hierarchy;
`PatientDataDomain`-style domains model controller/controlled
relationships ACROSS independent legal entities — not a hierarchy. No
FHIR-side interface exists for this relationship shape at all — nothing
to map from, not merely unimplemented. Confirmed 2026-07-09; never given
a standalone write-up until this document.

---

### 3.7 Encounter → Episode Grounding (R26-R29)

| ID  | FHIR Element | DSL-EL Target | Notes |
|-----|--------------|----------------|-------|
| R26 | Encounter.participant[type=ATND] | `referring_practitioner` | AM-37 |
| R27 | Encounter.serviceProvider | `gp_practice` | AM-37 |
| R28 | Encounter.episodeOfCare[0] | `episode_reference` | Traceability only; AM-37 |
| R29 | Encounter.status=finished | fires `encounterConcluded` event via `Runtime.fire_event()`, activating `triggered_by`-gated tokens | AM-39 |

**Elaboration:** delivered in two parts. AM-37 grounds actor identity (GP
side only — `SpecialistClinician`/`SpecialistAIAgent`/`Patient`
untouched). AM-39 separately grounds token lifecycle state, reusing the
AM-22 `triggered_by` mechanism via a new direct-call `Runtime.fire_event()`
path. Flag explicitly: `handle_encounter_event()`
(`fhir_event_handler.py`) is real and unit-tested, but has NO wired API
endpoint — unlike R30/R31, there is no `/fhir/encounter-events` route in
`el_api.py`. State this as an open integration point, not as complete.

---

### 3.8 Consent lifecycle at runtime (R30/R31)

| ID  | FHIR Element | DSL-EL Target | Notes |
|-----|--------------|----------------|-------|
| R31 | Consent.status active→inactive | `Runtime.revoke_authorization()` | AM-34, fully implemented |
| R30 | Consent.status active, post-bootstrap | `Runtime.reinstate_authorization()` | originally bootstrap-only no-op (AM-34), Option B (live grant/reinstate) fully implemented 2026-08-13 |

**Elaboration:** both wired to `POST /fhir/consent-events`, and
independently reachable via `POST /authorizations/{name}/revoke` and
`.../reinstate`. R30's live-grant path was for a time a documented no-op;
resolved by extending hybrid-mode Kripke construction to read live
Permit/Embargo state, closing a structural gap that had made BOTH grant
and revoke unverifiable by either Kripke builder — not an R30-only fix.
106/106 tests passing at landing.

---

### 3.9 Deferred Rules

| ID  | FHIR Resource | Rationale for deferral |
|-----|---------------|------------------------|
| R32 | AuditEvent | Renamed from the original R23 (see AM-38, a pure `fhir_mapping_table.md` renumbering with no code change). Belongs to the governance ledger (future work) |
| —   | Bidirectional mapping | DSL speech act → FHIR update requires running FHIR server |
| —   | FHIR R5 differences | R4 is current HL7 Australia eRequesting target |

---

### 3.10 ServiceRequest triggered by Encounter discharge (R33)

| ID  | FHIR Element | DSL-EL Target | Notes |
|-----|--------------|----------------|-------|
| R33 | ServiceRequest.encounter (→ Encounter.status=finished, .period.end) + ServiceRequest.authoredOn | `Burden.triggered_by` → new `EventDecl` | R33a (static provenance) implemented 2026-08-29 — see tests/test_fhir_mapper_r33_triggered_by.py. R33b (live/masking variant) remains out of scope, future work |

**Elaboration:** when a `ServiceRequest`'s `.encounter` reference resolves
to an `Encounter` already `status: finished` at or before the
`ServiceRequest`'s own `authoredOn` timestamp, the `Burden` R07 already
generates for that `ServiceRequest` gains a `triggered_by` reference to a
newly-emitted `EventDecl` representing the discharge — provenance
recording *why* the burden exists, not masking (the burden stays
`state: active`, unchanged). Restores the causality DN_008 flagged as
lost: today's R07-only output gives no trace of why a follow-up
obligation was created. Full worked example, grounding in the actual
grammar syntax, and the static (R33a, specified here) vs. live (R33b,
direct structural sibling of R31, not scoped for implementation)
sub-case distinction: `docs/design_notes/R33_triggered_by_rule_spec.md`.

---

### 3.11 Composition/DiagnosticReport → Artefact Provenance (R34)

| Rule | FHIR source | DSL-EL target | Notes |
|------|-------------|----------------|-------|
| R34 | ServiceRequest.supportingInfo → Composition (forward direction) / DiagnosticReport.basedOn → ServiceRequest (reverse direction — DiagnosticReport has no supportingInfo field) | `artefact_object` declaration + enrichment of the existing R07 burden's description | DN_008 Option A implemented 2026-08-29 — see tests/test_fhir_mapper_r34_artefact_provenance.py. Provenance only; does not wire `ArtefactRef` (that construct only exists inside an Action, which this ServiceRequest pipeline never emits — corrects DN_009 §2.1-2.2's stated approach). DN_008 Option B (mapping Composition's SHALL:handle/SHOULD:display FHIR Obligation extensions into new Burden/Permit tokens on the receiving clinician) remains out of scope, future work. |

---

### 3.12 Encounter → Process/Step (R35)

| Rule | FHIR source | DSL-EL target | Notes |
|------|-------------|----------------|-------|
| R35 | Encounter.period.start/.end + any bundle resource's `.encounter.reference` naming the Encounter (ServiceRequest today; resource-type-agnostic, so Procedure or others pick up a Step with no mapper change) | `Process` (§7.8.5) — `initiates`/`terminates` narrative text embedding the raw timestamps, one `Step` per referencing resource (`actor`/`artefact` free-text refs) | DN_009 §2.3 implemented 2026-08-30 — see tests/test_fhir_mapper_r35_process.py. Only `status: finished` and `status: in-progress` Encounters with a `period.start` qualify (the other FHIR statuses are pre-occurrence, transient, or never actually occurred); an Encounter with no referencing resource in the bundle emits no `Process` at all (grammar requires `steps+=Step+`, at least one). An in-progress Encounter (no `period.end`) still emits a `Process`, with `terminates` set to explicit "not yet concluded" phrasing rather than a fabricated or empty value. |

---

### 3.13 Condition → Description Enrichment (R36)

| Rule | FHIR source | DSL-EL target | Notes |
|------|-------------|----------------|-------|
| R36 | ServiceRequest.reasonReference → Condition | Enrichment of the existing R07 burden's `description` — no new object, no new dataclass | DN_009 §2.4 implemented 2026-08-30 — see tests/test_fhir_mapper_r36_condition_enrichment.py. Condition is a proposition (X.902 §6.2), not an object filling any action role — deliberately no `artefact_object` declaration, unlike R34. Enriches `token.description` (the burden), not `Commitment.description`, for consistency with R33a/R34's established enrichment target — diverges from DN_009 §2.4's literal wording, which named "Commitment" loosely. Scoped to `ServiceRequest.reasonReference` only: this mapper has no `_map_procedure` (Procedure-discharge, DN_009 §2.5, remains future work), so there is no other burden to enrich. `reasonCode` (inline `CodeableConcept`, no resource to resolve) is out of scope. |

---

### 3.14 Procedure → Fulfilment Provenance (R37a, static half of DN_009 §2.5)

| Rule | FHIR source | DSL-EL target | Notes |
|------|-------------|----------------|-------|
| R37a | Procedure.status=completed + Procedure.basedOn → ServiceRequest | Enrichment of the existing R07 burden's `description` — no new object, no new dataclass, **no `token.state` change** | DN_009 §2.5 (static half) implemented 2026-08-30 — see tests/test_fhir_mapper_r37a_procedure_fulfilment.py. Corrects DN_009 §2.5's literal wording ("a mapper rule connecting Procedure.status: completed to a discharge call"): confirmed via grep that `grammar/v2/el_grammar.tx`'s `TokenState` rule permits only `active`\|`pending`\|`claimable` as an AUTHORED state — `discharged` is a runtime-only outcome state and cannot be written into generated `.el` source at all, so no static mechanism can pre-discharge a burden from `map_bundle()`. R37a is therefore pure provenance, the same shape as R33a/R34/R36. Only `status: "completed"` qualifies (confirmed against the real AU Procedure profile's `event-status` binding — `not-done` is the explicit negative; the rest are incomplete/erroneous states). **R37b** (the actual state transition, live, future work): a bridge endpoint calling `Runtime.discharge_burden()` (AM-68) against a live `WorldState` — entirely disjoint from this static code path, mirroring R33a/R33b's established static-vs-live split. |

---

### 3.15 MedicationRequest → Commitment + Burden, MedicationDispense → Fulfilment (R38, R38a, R38b)

| Rule | FHIR source | DSL-EL target | Notes |
|------|-------------|----------------|-------|
| R38 | MedicationRequest | `CommitmentDecl` + `burden` token + `holds` clause | Touchpoint 5 (medicines management) implemented 2026-08-30 — see tests/test_fhir_mapper_r38_medication_request.py. Mirrors R05-R08's `ServiceRequest` pipeline exactly, under one rule number rather than four (mirrors the R37a/R37b precedent of no bare intermediate number for a single resource type's mapping). `.requester` resolved via `_resolve_commitment_accountable_party` (AM-71) unchanged — confirmed against the real `au-medicationrequest` profile that its target types (`Practitioner`\|`PractitionerRole`\|`Organization`\|`Patient`\|`RelatedPerson`\|`Device`) are identical to `ServiceRequest.requester`'s, `PractitionerRole` included. Burden granted via the AM-72 holds-clause pattern unchanged. Obligation text from `medicationCodeableConcept` (`medicationReference`, a separate `Medication` resource, not handled). No deadline mapping — no FHIR-side field expresses an SLA-style discharge deadline for a `MedicationRequest` either (`dispenseRequest.validityPeriod` is a different concept, the repeat-supply authorisation window); same accepted gap as R08. |
| R38a | MedicationDispense.status=completed + MedicationDispense.authorizingPrescription → MedicationRequest | Enrichment of the R38 burden's `description` — no new object, no new dataclass, **no `token.state` change** | Static half, mirrors R37a exactly — same `TokenState` grammar exclusion (`discharged` not authorable). Confirmed against the real `au-medicationdispense` profile: the linking field is **`.authorizingPrescription`, not `.basedOn`**; `MedicationDispense.status` has its own value set (`medicationdispense-status`), distinct from `Procedure`'s `event-status` — `declined` is this enum's explicit negative (the rest are incomplete/erroneous states). |
| R38b | (live bridge) | `Runtime.discharge_burden()` (AM-68) via `POST /fhir/medication-dispense-events` | Live half, mirrors R37b exactly — `fhir_event_handler.handle_medication_dispense_event()`, same dynamic `burden_name` derivation (`f"{_sanitize_id(f'MedicationRequest/{mr_id}')}Obligation"`), no fixed-name constant, same `discharged`/`already_discharged`/`blocked`/`unknown_burden` split (`blocked`, 2.6.0-4: the engine refused, because nobody has claimed the burden or it is a standing duty; 2.7.1-4: also because the burden is violated or superseded), `KeyError` caught inside the handler (not propagated — no fixed target an endpoint could pre-check, mirrors R37b's own reasoning). |

**Deliberately deferred, not built this pass:** the eCDS interaction/duplication-check governance question (who's accountable for catching a cross-plan medication conflict) — see `docs/CONCEPTS_INDEX.md`'s corresponding open finding; a genuinely novel design question, not a mechanical mapping. The "ePrescription Exchange" party is mapped as a plain `Organization` (R01), no special modelling — nothing in `_map_organization` needed adjustment.

---

### 3.16 Observation (progress/PROM score) → Burden + violation_response escalation (R39)

| Rule | FHIR source | DSL-EL target | Notes |
|------|-------------|----------------|-------|
| R39 | Observation | `CommitmentDecl` + `burden` token (governance-policy deadline) + `violation_response` (escalate) | Touchpoint 6 (recovery/allied health) implemented 2026-08-30 — see tests/test_fhir_mapper_r39_observation_review.py. No AU-specific Observation profile exists anywhere in `~/fhir-docker-folder/package/` (confirmed by a full search) — grounded against the real base FHIR R4 core package instead (`hl7.fhir.r4.core#4.0.1`). Holder resolved via `.basedOn` → `ServiceRequest` → that `ServiceRequest`'s own already-resolved `Commitment.by` (reused, not recomputed) — **not** `.performer` directly: the base profile confirms `.performer`'s target types include `Patient` (a self-reported PROM commonly has the patient as performer), which would incorrectly obligate the patient to review their own score. `.performer` is used only as a fallback when `.basedOn` doesn't resolve, itself run through `_resolve_commitment_accountable_party`. `deadline: "7 days"` is a **genuine governance-policy constant, not derived from any FHIR field** — a real clinical-governance rule layered on top of the data, unlike R08's blank-deadline gap. `discharge_mode` must stay `eventual`, never `strict` — `check_live_violations()` (`el_engine.py`) explicitly skips every `strict` burden. One rule number, no static/live split like R37/R38 — no new live bridge needed: `check_live_violations()`/`fire_violation_responses()` are already-existing, generic engine functions. `escalate_to` resolves to the accountable party of whichever `ServiceRequest` has the earliest `.authoredOn` in the bundle (the referral that started the patient's journey), computed once per bundle. The escalation-notice burden mirrors `escalationNoticeBurden` in the real `referral_scenario.el` exactly (`state: active`, `discharge_mode: strict`, `priority: critical`, no `holds` clause — `fire_violation_responses()` grants it dynamically only when it fires). When neither `.basedOn` nor `.performer` resolves to anything at all, nothing is created for that `Observation` — a blank `commitment.by:` would be a textX **parse** failure (a mandatory cross-reference), not just a validator warning, distinct from AM-71/AM-72's "reference exists but doesn't resolve" tiers. |

---

### 3.17 Observation.interpretation (critical) → strict/critical notification burden (R40)

| Rule | FHIR source | DSL-EL target | Notes |
|------|-------------|----------------|-------|
| R40 | Observation.interpretation | `EventDecl` (`triggered_by` causal link) + `CommitmentDecl` + `burden` token (`discharge_mode: strict`, `priority: critical`) | Implemented 2026-09-22 — see tests/test_fhir_mapper_r40_critical_interpretation.py. **Static** (mapper-only; fires at map time from the Observation's own coded field, no runtime-event dimension — distinct from R33b/R37b/R38b's live-bridge half). No grammar change: reuses the `burden`/`EventDecl`/`triggered_by`/`discharge_mode`/`priority` constructs exactly as R07/R33/R39 already emit them. Scoped to critical-tier `interpretation` codes only — `HH` (Critical high), `LL` (Critical low), `AA` (Critical abnormal), confirmed against the real `v3-ObservationInterpretation` CodeSystem (`hl7.fhir.r4.core#4.0.1`); plain abnormal (`H`/`L`/`A`) and absent `.interpretation` both deliberately do not trigger. Holder resolution is **identical to R39, reused rather than reimplemented**: `.basedOn` → `ServiceRequest` → that `ServiceRequest`'s own already-resolved `Commitment.by` is PRIMARY; `.performer` (run through `_resolve_commitment_accountable_party`) is only a fallback when `.basedOn` doesn't resolve. Same empty-string guard as R39 — when neither resolves to anything at all, nothing is created for that `Observation` (a blank `commitment.by:` would be a textX parse failure, not a validator warning). The causal link is R33's shape, not R39's: a new `EventDecl` (`<el_id>CriticalResult`) is emitted and the burden's `triggered_by` points at it, recording *why* the notification obligation exists — provenance, the burden's `state` is unaffected. The burden itself is R07's strict/critical shape, not R39's `eventual`/`normal` review burden — a critical result demands immediate action. No `violation_response`/escalation chain (unlike R39) — out of scope for this rule. **R05-R08 composition proof:** `tests/test_fhir_mapper_pathology_stage1_composition.py` (ConnectedCare Stage 1 pathology) confirms this rule's `.basedOn` path genuinely resolves to R05-R08's own `Commitment.by` for a real pathology-context `ServiceRequest`, distinguished from a deliberately different `.performer`-fallback organisation in the same fixture — not just isomorphic output proven independently (§3.2). |

---

## 4. Validation Pipeline

The generated `.el` specification is validated at three levels:

**Level 1 — Parse validation:** textX grammar checks syntax. All constructs
must conform to `el_grammar.tx`.

**Level 2 — Semantic validation:** `el_validator.py` checks the
specification against ISO/IEC 15414:2015. Key rules exercised by the FHIR
mapping:
- V-07: delegation from/to must be party or agent kind
- V-08: sub-delegation only if parent has `sub_delegation_allowed: true` (R13)
- V-10: commitment actor must be party or agent (R06)
- V-15: the token a delegation transfers has an origin: a Commitment that names it, or a Role that holds it (R12)

**Level 3 — Modal verification:** `el_kripke.py` verifies AF/EF properties.
For a consent obligation with `discharge_mode: strict` (generated by R07 when
consent keywords detected): AF(discharged) = ✓ SATISFIED.

---

## 5. Worked Example — AI Diagnostic Consent Scenario

### 5.1 FHIR Bundle Contents

`ai_diagnostic_bundle.json` contains:

| Resource | ID | Role |
|----------|----|------|
| Organization | gp-practice-001 | GP Practice (data controller) |
| Patient | patient-jane-smith | Patient (data subject) |
| Practitioner | gp-dr-chen | GP (ordering clinician) |
| Practitioner | specialist-dr-okonkwo | Specialist (Task owner → agent) |
| Device | ai-diagnostic-agent-001 | AI agent (Task owner → agent) |
| ServiceRequest | referral-sr-001 | Commitment root (R05) |
| Task | task-specialist-001 | First delegation hop (R09) |
| Task | task-ai-agent-001 | Sub-delegation (R09, R13) |
| Consent | consent-ai-diagnostic-001 | Authorization + permit + embargo (R16–R21) |

### 5.2 Generated Governance Structure

```
GpPractice001 (party)
  ├── principal_of SpecialistDrOkonkwo
  └── principal_of AiDiagnosticAgent001

SpecialistDrOkonkwo (agent)
  └── delegated_from GpPractice001

AiDiagnosticAgent001 (agent)
  └── delegated_from SpecialistDrOkonkwo

ReferralSr001Obligation (burden)
  discharge_mode: strict   ← consent keyword detected in ServiceRequest.note
  priority: critical

Delegation chain:
  GpPractice001 → SpecialistDrOkonkwo → AiDiagnosticAgent001
```

### 5.3 Layer 4 Verification Results

```
Obligation: ReferralSr001Obligation
Chain: GpPractice001 → SpecialistDrOkonkwo → AiDiagnosticAgent001
Holder: AiDiagnosticAgent001
Mode: strict   Priority: critical

AF (obligation): ✓ SATISFIED
  — AiDiagnosticAgent001 must discharge the obligation at the first
    available opportunity; no path exists where it is avoided.

EF (permission): ✓ SATISFIED
  — Discharge is achievable (witness: immediate discharge at step 0).

§C.4 Recommended action: discharge:ReferralSr001Obligation by AiDiagnosticAgent001
  Expected future utility: +1.000
```

---

## 6. Governance Gap Analysis (from Table 2 — position paper)

This mapping closes the following gaps identified in Table 2:

| Gap | How the mapping addresses it |
|-----|------------------------------|
| No formal record that the seeker was obligated | R07: ServiceRequest.note → burden token with obligation text |
| Cannot trace why a second party has access | R09–R13: Task chain → DelegationDecl chain with provenance |
| Cannot answer: who is ultimately responsible? | R06 + R12: ServiceRequest.requester + Task.basedOn → root party |
| FHIR records withdrawal; ODP-EL propagates it | R22: Consent.status=inactive → DeclarationDecl |
| Consent is a state change, not a traceable act | R18: Consent creation → AuthorizationDecl (formal speech act) |

---

## 7. Files

| File | Description |
|------|-------------|
| `fhir_mapper.py` | Python mapper implementing R01–R22 |
| `ai_diagnostic_bundle.json` | Sample FHIR R4 Bundle (AI diagnostic consent scenario) |
| `generated_governance.el` | Generated DSL-EL spec (mapper output) |
| `fhir_mapping_table.md` | This document |

---

## 8. Next Steps

1. **Bidirectional mapping:** when a DSL-EL speech act is performed (e.g.,
   delegation revoked), update the corresponding FHIR resource. This is the
   full Mediator component from the EDOC 2024 paper.

2. **AuditEvent → ledger (R32):** map FHIR AuditEvent to governance ledger
   entries once the governance ledger module is built.

3. **HL7 Australia eRequesting:** apply the mapping to the eRequesting FHIR
   profile — `ServiceRequest` for pathology/radiology orders, `Task` for
   laboratory fulfilment, `DiagnosticReport` as the output. The governance
   question is the same: who is accountable for the delegation chain?

4. **FHIR R5 extensions:** FHIR R5 Consent adds `policyBasis` and refined
   `provision` structures. Map these to DSL-EL policy declarations.
