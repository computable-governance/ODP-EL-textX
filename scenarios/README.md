# Scenario Catalog

Purpose: before building a new scenario to explore a concept, check here
first — a prior attempt may already exist. Maintained alongside
docs/CONCEPTS_INDEX.md (which tracks concepts; this tracks scenario files).

**Maturity tiers:**
- **Probe** — built to validate one specific construct or decision;
  disposable by design. Success means its lesson gets absorbed into the
  grammar/reference scenario, after which the probe is not expected to be
  touched again.
- **Candidate reference scenario** — under active construction, not yet
  verified against its own test suite or the full set of settled
  modelling decisions in docs/CONCEPTS_INDEX.md; intended to become a
  reference scenario once promoted. Promotion criteria: passes its own
  test suite (built following tests/README.md's Layer 4/5/6 pattern) and
  correctly applies every settled decision current in the concept index.
- **Reference scenario** — the settled, maintained embodiment of current
  modelling decisions. Carries tests. Changes go through the AM discipline.
  There should be few of these.
- **Demo** — derived from a reference scenario, packaged for an audience
  (board widget, presentation). May simplify but must never contradict
  the reference scenario it derives from.
- **Historical** — predates the current grammar/design generation; kept
  for record, not actively used.
- **Superseded** — was a reference scenario or probe, replaced by a newer
  one; kept for record/history, not actively extended.

| File | Tier | Grammar | First / last commit | Purpose |
|---|---|---|---|---|
| `consent/consent.odpl` | Historical | v1 | 2024-08-26 | Generic Grantor/Grantee consent pattern. Predates v2 grammar entirely. |
| `consent/consent_scenario.el` | Reference | v2 | 2026-06-01 → 2026-09-23 (AM-21–24, AM-97) | Clinical AI consent chain (GPPracticeParty → SpecialistAgent → AIDiagnosticAgent), `discharge_mode: strict` AF/EF demonstration. EDOC 2026 primary demonstration (per CLAUDE.md §9). |
| `ecommerce/ecommerce_scenario.el` | Reference | v2 | 2026-06-01 → 2026-12-26 | A widget seller, its electronic system, its customers and its suppliers: the non-clinical reference scenario. It follows the first worked example of the ODP enterprise language standard (ISO/IEC 15414): the e-commerce system of a widget seller. A customer firm's computer system places an order under a revocable authority, the seller's shipping subsystem delivers, and the firm, not its system, owes the payment. Also covers: three ways to break a rule (a same-day shipment missed, an obstructed audit, a salary record shown without a permit); receiving goods as two chains and a join; an investigation that stops a supplier assignment; a quarantined supplier system; a restocking fee; a supplier role filled by an action; and an auditor kept out of the customer role. Known warnings: 7, explained below. What runs, what is specification only and what is verified: see "E-commerce: what runs and what is verified" below. Tests: `tests/test_ecommerce_scenario.py` (engine, accountability, API routes), `tests/test_ecommerce_kripke.py` (verifier, sizes pinned). Not in the API's built-in list; the tests add it for one test at a time. |
| `consent/federation_consent_scenario.el` | Probe | v2 | 2026-06-06 (single commit) | Proved AM-25's federation grammar extension. Contained the domain/federation/party pattern (both clinicians as `party`) later forgotten and re-derived 2026-07-05. Patterns absorbed into `referral/referral_scenario.el` (see below); this file itself is not expected to be touched again. |
| `gp_referral/gp_referral_scenario.el` | **Superseded** | v2 | 2026-06-16 → 2026-07-02 (AM-18 through AM-31b + drift fixes) | Standing communities + federation, no episodic community, GPClinician modelled as agent not party. Was the board-facing UI's backend until superseded by `referral/referral_scenario.el` (confirmed: `el_api.py`'s `_active_scenario` default is now `"referral"`, not `"gp_referral"`). Kept for record only — not modified further, not a fix target. |
| `ereferral/ereferral_model.el` | Probe | v2 | 2026-06-23 → 2026-08-18 | Explored `CommunityObject` (AM-26) and Creation-style community (`ReferralEpisodeCommunity`, prose-only trigger). Predates AM-31 series — no patient authorization/revocation, no permit split. Patterns fully absorbed into `referral/referral_scenario.el`, now Reference status. |
| `referral/referral_scenario.el` | **Reference (promoted from candidate 2026-07-07)** | v2 | 2026-07-07 → 2026-09-09 (last: AM-78) | Unified referral model, intended to supersede both `gp_referral_scenario.el` and `ereferral_model.el`. Standing `ReferralNetworkFederation` (GPPracticeCommunity + SpecialistPracticeCommunity via CommunityObject) separate from created `ReferralEpisodeCommunity` (plain community, not federation — individuals cannot be federation members per §7.5.2; established via AM-33's `established_by`). Both clinicians as party (HPI-I); two-hop clinician-to-clinician delegation (GPClinician → SpecialistClinician → SpecialistAIAgent) with layered principal_of/delegated_from accountability; aiExaminationBurden/specialistToAIDelegation; patient authorization/revocation/permit split carried forward from `gp_referral_scenario.el`. Wired into toolchain/el_api.py as a registered scenario (`_build_referral_runtime`), alongside `gp_referral`/`ereferral` — and is now the board UI's backend (`_active_scenario` default is `"referral"`). 17 tests passing: scenario-builder construction, revocation (AM-31b guarantee under the new structure), compelled/detectable AF/EF for all three burdens, PatientDataAuthorshipDomain/PatientDataConsentDomain structure (split 2026-07-22 from the original single PatientDataDomain), two-hop delegation chain. Promotion criteria (this file's own tier definition) satisfied 2026-07-07.|
| `specialist_pool/specialist_pool_scenario.el` | Probe | v2 | 2026-08-22 (single commit, AM-58) | First named `any_discharged`/`SUPERSEDED` collective-obligation demonstration — Zoran Milosevic's own formalization of a challenge the standard's supporting literature (Linington et al.) names as explicitly unsolved. Two equivalent on-call specialists; either discharging satisfies the community, the other supersedes. Proved AM-57's live-engine sibling supersession end-to-end (Kripke layer already had it; engine didn't until AM-57). Deliberately not folded into `referral_scenario.el` — that scenario exercises `all_discharged` only and is kept untouched by design. 3 tests passing (`tests/test_specialist_pool_scenario.py`); independently re-verified 2026-08-23 (`docs/CONCEPTS_INDEX.md`, "TokenGroup/any_discharged coordination semantics" — RESOLVED). |
| `vendor/ai_vendor_probe.el` | Probe | v2 | 2026-08-23 (single commit, AM-59) | Closes the AM-40 loop — first live exercise of role-based `Domain` syntax (`controlling_role`/`controlled_role`, `via=[Federation]` provenance). Models EU AI Act provider/deployer split (mirrored by GDPR controller/processor, HIPAA covered-entity/business-associate) as two constructs: a standing peer contract federation per vendor plus a subordination domain for deployed agents, with N=2 vendors proving the multi-peer case (per Pieter van Schalkwyk's industrial N-peer motivating case). 3 tests passing (`tests/test_ai_vendor_probe_scenario.py`). |
| `erequesting_claiming/erequesting_claiming_scenario.el` | Probe | v2 | 2026-08-24 (AM-60–63; renamed same day from `referral_claiming_scenario.el`) | Accept-side sibling of `specialist_pool_scenario.el`'s discharge-side demonstration — first named demonstration of pool claiming (`claimable`/`lapsed` TokenStates, Kripke C1 transition). Closes two gaps DN_003 exposed empirically before AM-60–62 landed: `Evaluation` had zero runtime handlers, and the live engine had no `pending → active` activation step at all. Grounded directly in AU eRequesting's own out-of-scope item, "claiming of diagnostic requests by fillers." 9 tests passing (`tests/test_erequesting_claiming_scenario.py`). |
| `fhir/generated_governance.el` | Generated (not hand-maintained) | v2 | Regenerated by `toolchain/fhir_mapper.py` | Machine-generated from `ai_diagnostic_bundle.json`. Golden-file tested (tests/test_fhir_mapper_golden.py). Do not edit manually. |
| `probes/transfer_probe.el` | Probe | v2 | 2026-09-14 (AM-82) | First and only live exercise of the `transfer` DeonticEffect (§6.4.7/§7.8.7) anywhere in this repo's scenarios — `referral_scenario.el` never uses it. One Burden happy-path transfer (roleA → roleB) plus every Rule T9 skip case in one file (no `from_role`, ambiguous `from_role`, unfilled `to_role`, Permit-kind token), all gated behind one strict burden to also exercise T9's `strict_burden_blocks()` guard. Role membership is assigned in Python (`el_engine.enroll()`), not in the grammar — there is no actor-to-role binding construct. 8 tests passing (`tests/test_hybrid_t9_transfer.py`). |
| `terms_of_engagement/external_agent_access_scenario.el` | Demo | v2 | 2026-09-25 → 2026-09-27 (AM-114, AM-115) | Tier-1 terms of engagement for external AI agents (unilateral contract community; security, normative and deontic policies side by side). Shows: role fillers (AM-114); the watchdog declarer, investigator and escalation roles (AM-115); static bounded response (`refusalRecordBurden` (strict) holds; `refusalReviewBurden` and `incidentNotificationBurden` (eventual) fail); "refusal is final" blocking. Tests: `tests/test_am115_terms_of_engagement.py`, `tests/test_am99a_bounded_response.py`. |
| `terms_of_engagement/public_data_portal_scenario.el` | Demo | v2 | 2026-09-25 → 2026-09-27 (AM-114, AM-115) | Sibling of external_agent_access_scenario.el, modelled on the Medicare portal incident: an external agent reading a public statistics portal, with non-public files embargoed from entry. Verdicts agree in both builders; in hybrid mode the counterexample for the eventual burdens is still the revoke/reinstate cycle (see `docs/CONCEPTS_INDEX.md`, "Hybrid AF counterexample is the revoke/reinstate cycle at any deadline scale"). Tests: `tests/test_public_data_portal_scenario.py`. |
| `procurement_tender/procurement_tender_scenario.el` | Probe (contributed, for review) | v2 | 2026-10-18 | Public-sector tender with two bidders: bids as `claimable` burdens with a runtime accept by the awarded bidder; the award fills a contractor role (`effect fill`) whose `on_join` grants carry the contractor's duties, written once, with `excludes_role` keeping the panel and probity roles out of it; strict panel sign-off with a probity officer as declarer; "no award before sign-off" as a permit created by the sign-off; single award by an embargo the award activates; public liability cover checked at award (comparison precondition on an `amount` policy) and kept for the term (one standing duty, ended when the buyer certifies completion); post-award incident notification (eventual, "24 hours" from the incident) and subcontracting approval with revocation. Records the release limits it runs into (verifier and standing duties, a role filled by an action and never left, `destroy`/`create` semantics, verifier claiming). 22 tests passing (`tests/test_procurement_tender_scenario.py`). |

## E-commerce: what runs and what is verified

**Runs in the engine:** roles and who fills them, actions and their
preconditions, burdens, permits, embargoes, deadlines, violation responses,
declared breaches, revoking the ordering authority, and assigning a supplier.

**Specification only** (parsed and validated; the engine and the verifier do
not read it): invariants, processes and steps, interactions between
communities, the control a domain has over its objects, capability and
relation rules, normative policies, the prescriptions, the top-level
declarations, the evaluation, and the creation and ending of the just-in-time
community, whose roles are filled from the start.

**Limits to know before reading results**

- *Reported facts.* "Before 4 PM", "within 24 hours of the scheduled shipping"
  and "more than 60 days late" are facts the caller reports with the action.
  The engine does not work them out. The same holds for the join of the two
  receiving chains.
- *Same day is 8 hours.* The same-day duty has the deadline "8 hours" from
  acceptance. That is exact for an order accepted at 4 PM, and stricter than
  the same day for one accepted earlier.
- *Back-order policy.* The value and its envelope are validated, and the
  shipping manager's act of setting the policy runs, but it does not change
  the value: the public syntax has no act that sets a policy.
- *The restocking fee.* The debt is created; the amount is not computed.
- *Granting tokens.* `Runtime.build_from_spec()` does not grant what the
  commitments, delegations and authorizations give. The caller grants those
  tokens, as the tests do.
- *Actions in a domain's role.* The engine does not see them: it accepts such
  an action from anyone and applies none of its effects. The act that
  quarantines a supplier system is therefore in `systemCommunity`, not in the
  security domain.

**The seven warnings, all accepted**

- `[W-burden-not-modelled]`, five times: `sameDayShipmentBurden`,
  `replenishBurden`, `adjustInventoryBurden`, `adjustOrdersBurden` and
  `restockingFeeBurden`. An action creates each of them and no commitment
  does, so the static build has no obligation for them. This is deliberate:
  with all of them in it the static model would be far larger. A hybrid build
  sees each one once its action has run.
- `[W-instances-not-modelled]`: `customerRole` allows several customers, and
  the engine and verifier treat it as one role.
- `[W-fill-not-modelled]`: the verifier does not model `widgetSupplierRole`
  being filled by an action.

**Verified**

| Build | Covers | States/transitions at horizon 10 |
|---|---|---|
| Static | The order line: order, deliver, pay | 143/142; 274/273 at the large time scale |
| Static, delivery made strict (a variant in the tests) | The same; delivery is then guaranteed, payment is not | 24/23; 29/28 at the large time scale |
| Hybrid, from the start | The order line and a revoked ordering authority | 418/799; 791/1,496 at the large time scale |
| Hybrid, order placed | The same, with delivery due | 829/1,848; 1,558/3,439 at the large time scale |
| Hybrid, order accepted | The same-day duty beside the order line | 1,698/4,829 |
| Hybrid, goods arrived, receiving only | The two chains and the warehouse objective | 174/454; 368/1,014 at the large time scale |
| Hybrid, goods arrived beside the order line | Size only | 7,597/22,835 |

As written, with every duty `eventual`, delivery and payment can happen but
are not guaranteed. At the large time scale one step stands for 4,800
minutes, so that every deadline falls within the horizon.

**Not verified**

- *Too big to check.* No test builds these; the sizes were measured once.
  - Every duty live at once: 27,168/132,626. At the large time scale the
    build had not finished after 50 seconds, so its size is not known.
  - The large time scale once an order is accepted: 34,170/97,168.
  - The large time scale once goods arrive beside the order line:
    28,684/93,644.
- *Outside the verifier.* The declared breaches, the investigation, the
  quarantine and the supplier assignment. The engine tests cover them.
- *Not checked by a verifier test.* The replenishment and restocking-fee
  duties, which the engine tests cover, and the market-analysis duty, whose
  event comes from outside and is never raised in the model.

---

**Reconciliation, resolved:** `gp_referral_scenario.el` and
`ereferral_model.el` independently explored overlapping territory
(referral governance) with divergent structure. `referral/referral_scenario.el`
reached Reference status 2026-07-07 (own test suite complete, wired into
toolchain/el_api.py) and supersedes both — see docs/CONCEPTS_INDEX.md for
the specific concepts each predecessor got right that were carried
forward. The board UI has since switched backends: `el_api.py`'s
`_active_scenario` default is `"referral"`, not `"gp_referral"`.
