# CLAUDE.md — ODP-EL-textX Repository Context

This file gives Claude Code persistent context for working on this repository.
Read it at the start of every session before touching any code or grammar file.

**Before starting design or implementation work on any new scenario, construct,
or grammar feature**, run:

    grep -n "OPEN FINDING" docs/CONCEPTS_INDEX.md

and check whether any open finding relates to what's about to be built. If one
does, surface it explicitly to the user before proceeding, rather than
discovering the dependency mid-task.

---

## 1. What This Repository Is

A Python DSL implementation of the **ODP Enterprise Language (ODP-EL)**,
standardised as ISO/IEC 15414:2015 (≡ ITU-T X.911).

The DSL is the specification layer for **computable governance of agentic AI
systems**: it lets governance rules, accountability chains, deontic obligations,
and delegation structures be written in a human-readable formal language and
then parsed, validated, reasoned over, and executed by a Python toolchain.

The canonical repository is:
  https://github.com/computable-governance/ODP-EL-textX
(a fork of the now-archived igordejanovic/ODP-EL-textX; that repo's README
explicitly points here as the continuation.)

---

## 2. The Four-Layer Architecture

Defined in the EDOC 2026 paper (§3.5). This is the canonical framing — use
these layer numbers and descriptions consistently in code comments and docs.

```
Layer 1 — FHIR R4 (domain-specific data layer)
          Clinical (or other domain) data.
          Governance semantics extracted by toolchain/fhir_mapper.py.
          Q: What is the domain data saying, and what governance obligations
             does it imply?

Layer 2 — DSL-EL specification and accountability reasoning
          grammar/v2/el_grammar.tx → parsed by textX → domain objects
          toolchain/el_validator.py (errors and [W-] warnings, ISO-clause
            traced; the 2.1.0 and 2.2.0 rules end "(clause to be
            confirmed)";
            AM-18 class-name bug fixed 2026-06-14; Federation/Domain
            community-type coverage added 2026-06-14)
          toolchain/el_reasoner.py (ultimate_accountability, can_perform,
                                    policy_conflicts)
          Q: Is this governance structure consistent, and who is ultimately
             accountable?

Layer 3 — Runtime enforcement
          el_engine.py / el_runtime.py
          WorldState + stateless engine + append-only ledger.
          Q: Did each action comply with the governance rules at execution time?

Layer 4 — Kripke verification (Annex C of ISO/IEC 15414:2015)
          toolchain/el_kripke.py — pre-execution mode complete.
          CTL operators: AF (obligation), EF (permission), AG (invariant).
          Bellman planner for optimal action selection.
          AM-26/27 (2026-06-13): TokenGroup satisfaction conditions wired into
            _build_propositions(); objective_satisfied:<community> propositions
            emitted; coordination semantics P3–P6 implemented.
          Q: Across all possible futures, will obligation O inevitably
             be discharged?
```

**Important:** Layers 2, 3, and 4 are **domain-independent governance layers**.
Layer 1 is the domain-specific integration point. FHIR is the demonstration
case for clinical AI; the governance layers apply to any domain.

**Central formal finding (EDOC 2026):** EF ≠ AF — delegation creates permission
(EF: there exists a path on which the obligation discharges) but not obligation
(AF: on every possible path, the obligation discharges). The `discharge_mode:
strict` grammar construct restores AF at specification time, by suppressing the
tick transition whenever a strict obligation is actionable.

---

## 3. The Standard — ISO/IEC 15414:2015

Every grammar rule and validator check must be traceable to a standard clause.

| Section | Topic |
|---------|-------|
| §6.1    | System concepts — EnterpriseSpec |
| §6.2    | Community concepts — Community, Objective |
| §6.3    | Behaviour concepts — Role, Action, Step, Process |
| §6.4    | Deontic concepts — DeonticToken (burden/permit/embargo), ConditionalAction |
| §6.5    | Policy concepts — Policy |
| §6.6    | Accountability concepts — Commitment, Delegation, Authorization, Prescription, Declaration, Evaluation |
| §7.3    | Community structuring — CommunityInteraction |
| §7.4    | Enterprise objects — EnterpriseObject (party/agent/active_object/artefact_object/resource_object) |
| §7.5    | Common types — Domain (§7.5.1), Federation (§7.5.2) |
| §7.6    | Community lifecycle — Lifecycle |
| §7.7    | Objective rules — Objective, SubObjective |
| §7.8    | Behaviour rules — Role, Process, Step, DeonticToken lifecycle |
| §7.9    | Policy rules — Policy, Enforcement |
| §7.10   | Accountability rules — Delegation, Authorization, Commitment, etc. |
| §11     | Viewpoint correspondences — Correspondence |
| Annex B | Reference scenario — Kent library (B.2) — Thomas's regression baseline |
| Annex C | Kripke semantics (informative) — implemented in el_kripke.py |

**Deontic token types (§6.4.3–6.4.5):**
- `burden` — obligation; holder must perform the associated action
- `permit` — permission; holder is allowed to perform the associated action
- `embargo` — prohibition; holder must not perform the associated action

**Token states (§7.8.7):**
- `active` — token is in force
- `pending` — token is masked/suspended (e.g. while delegated)

---

## 4. Repository Structure (verified June 2026)

```
ODP-EL-textX/
│
├── grammar/
│   ├── v1/                     Igor Dejanovic original grammar (SoSyM 2025)
│   │   ├── odpel.tx            Core deontic perspective grammar
│   │   ├── odppolicy.tx        Change/policy perspective grammar
│   │   ├── odpel.pu / .png     PlantUML diagrams
│   │   ├── __init__.py
│   │   ├── Makefile
│   │   └── README.md
│   └── v2/                     Extended unified grammar (EDOC 2026)
│       ├── el_grammar.tx       ← PRIMARY GRAMMAR — single source of truth
│       └── README.md
│
├── toolchain/
│   ├── el_parser.py            textX metamodel construction and parsing
│   ├── el_validator.py         Semantic validator: errors and [W-] warnings
│   ├── el_reasoner.py          Accountability chain reasoner (Layer 2)
│   ├── el_kripke.py            Kripke verifier + Bellman planner (Layer 4)
│   ├── fhir_mapper.py          FHIR R4 → DSL-EL mapping, 22 rules (Layer 1)
│   ├── fhir_mapping_table.md   Mapping table documentation
│   ├── ai_diagnostic_bundle.json  FHIR bundle for consent scenario
│   └── README.md
│
├── scenarios/
│   ├── consent/
│   │   ├── consent_scenario.el   Clinical AI consent (v2 grammar)
│   │   └── consent.odpl          v1 grammar version
│   ├── ecommerce/
│   │   └── ecommerce_scenario.el Non-clinical reference scenario (v2 grammar)
│   ├── fhir/
│   │   └── generated_governance.el  Output of FHIR mapper pipeline
│   └── README.md
│
├── docs/
│   ├── DSL_DESIGN_NOTES.md
│   ├── DSL_TOOLCHAIN_REFERENCE.md
│   └── el_grammar_amendments.md
│
├── README.md
├── CHANGELOG.md
├── requirements.txt
├── PULL_REQUEST_TEMPLATE.md
└── LICENSE
```

**Grammar convention:** `.tx` is the textX file extension. Always refer to the
v2 grammar as `grammar/v2/el_grammar.tx`.

**Packaging:** there is no installable package. The packaging scaffolding
inherited from the original fork (`setup.py`, `setup.cfg`, `install-dev.sh`,
`install-test.sh`, `runtests.sh`) was removed after v2.0.0: it named an
`odpel` package that never existed, so `pip install -e .` installed nothing
importable and registered a broken textX language entry point. The toolchain
runs from source, from the repository root:
`pip install -r requirements.txt -r requirements-dev.txt`.

**Testing:** the automated test suite lives in `tests/`. See
`tests/README.md` for the layered testing strategy. Run it from the
repository root with `python -m pytest`.

**v1 grammar** (`grammar/v1/`) covers approximately 60–70% of ISO/IEC 15414
concepts, using a partitioned two-file design (`odpel.tx` + `odppolicy.tx`).
It is stable — do not modify it. It is the grammar described in the SoSyM 2025
and EDOC 2024 papers.

**v2 grammar** (`grammar/v2/el_grammar.tx`) covers approximately 95% of
ISO/IEC 15414 concepts in a single unified file. It is the grammar described
in the EDOC 2026 paper and is the active development target.

---

## 5. Grammar Structure (grammar/v2/el_grammar.tx)

### 5.1 Top-level structure
```
EnterpriseSpec → elements*=SpecElement
SpecElement    → Domain | Federation | Community | EnterpriseObject
               | DeonticToken | TokenGroup | Policy
               | Commitment | Delegation | Authorization
               | Prescription | Declaration | Evaluation
               | ViolationResponse | Correspondence
```

Order in `SpecElement` is significant (PEG matching; more-specific before
more-general where keywords overlap).

### 5.2 Order-independent bodies
`RoleBodyItem`, `ActionBodyItem`, `StepBodyItem`, `FedBodyItem`,
`DomainBodyItem` all use unified alternation rules so body items may appear
in any order. This was a deliberate design choice to avoid arpeggio PEG bugs
with cross-reference lists.

### 5.3 Cross-reference bug workaround
A confirmed arpeggio/textX bug: a comma-separated `[Rule]*` list causes
subsequent sub-rule matches to fail (textX continues consuming tokens as
cross-reference candidates). **Fix already applied**: `Federation` uses
one `member: <name>` statement per community (`MemberRef` rule) rather than
a comma-separated list. Apply the same pattern for any new multi-reference list.
`MemberRef` parses only inside a federation body; `member: X` in a plain
community is a syntax error. In 2.0.0, `member: C fills R` has no runtime
effect: neither `Runtime.build_from_spec` nor `build_from_federation` enrols
C as the filler of R. State who fills a role with `X fills role` in the
community.

### 5.4 Key cross-references (typed, not plain ID)
```
Delegation.delegator      → [EnterpriseObject]
Delegation.delegate       → [EnterpriseObject]
Delegation.burden         → [DeonticToken]
Commitment.actor          → [EnterpriseObject]
Commitment.burden         → [DeonticToken]
Authorization.authority   → [EnterpriseObject]
Authorization.permit      → [DeonticToken]
DelegatedFrom.delegator   → [EnterpriseObject]
MemberRef.community       → [Community]   (Domain satisfies this via Python inheritance)
SubObjectiveRef.objective → [SubObjective]
SatisfactionCondition.group → [TokenGroup]  (AM-27)
```

Plain `ID` fields are a known design smell. Prefer scoped cross-references
where the referenced object is declared in the same specification.

### 5.5 Layer 4 grammar constructs (EDOC 2026 additions)
Three optional attributes on `DeonticToken` bridge the DSL to the Kripke
verifier:

- `discharge_mode: strict | eventual` — `strict` suppresses the T3 (tick)
  transition when the obligation is pending and its holder is active, forcing
  immediate action so AF holds by construction. `eventual` (default) preserves
  tick; EF may hold but AF may not.
- `priority: critical | high | normal | low` — maps to weights 1.0, 0.75, 0.5,
  0.25 in the Bellman planner's utility function (Annex C.3).

`Objective` carries an optional `SatisfactionCondition` (AM-27):
- `satisfaction: all_discharged(GroupName)` — objective satisfied when every
  member of `GroupName` is DISCHARGED or SUPERSEDED.
- `satisfaction: any_discharged(GroupName)` — objective satisfied when at least
  one member is DISCHARGED.
- The Kripke verifier emits `objective_satisfied:<community>` propositions by
  evaluating these conditions against world state.

### 5.6 Grammar amendments log
`docs/el_grammar_amendments.md` tracks all confirmed and tentative amendments:
- `AM-xx` — grammar change
- `V-NEW-xx` — new validator rule (traceable to ISO clause)
- `DOC-xx` — documentation note

Consult before proposing grammar changes. Do not create duplicate amendments.
Early confirmed amendments: AM-18 (Decl suffix removal), AM-19
(JoinLeaveEffect kind capture), AM-21 (contract dissolution), AM-22 (EventDecl),
AM-23 (typed PolicyValue), AM-24 (InlineToken), AM-25 (Federation/Domain as
community types), AM-26 (TokenGroup arpeggio fix), AM-27 (SatisfactionCondition).
The last AM entry is AM-115 (section 5.8). The 2.1.0 changes follow it,
numbered 2.1.0-1 to 2.1.0-25, then the 2.2.0 changes, 2.2.0-1 to 2.2.0-13
(section 7.4), then the 2.3.0 changes, 2.3.0-1 to 2.3.0-12, then the
2.4.0 changes, 2.4.0-1 to 2.4.0-6, then the 2.4.1 changes, 2.4.1-1 and
2.4.1-2, then 2.5.0-1: a permit can carry a time limit; a new permit state,
`expired`, is written by the sweep; a use past the limit is refused; the
status route withholds `compelled` for a strict burden gated on a timed
permit; two new validator warnings. Then 2.5.0-2 (three entries): a
violation response can suspend or expire the permit an Authorization grants
(`suspends:`, `expires:`); the validator error `[response-permit-authority]`;
the status route withholds `compelled` for such a permit. Then 2.5.1-1 and
2.5.1-2: validator message text for responses that suspend or expire a
permit, and `[W-21]` skips a terminate response with `suspends:` or
`expires:`; no grammar, engine, verifier or API change. Then 2.5.2-1: the
validator warning `[W-embargo-deadline]`. Then 2.5.2-2: a role's
`instances:` line, six validator errors and two warnings on role counts,
names and `isa`, read by the validator only. Then 2.5.2-3: role references
looked up per community, `Community.role`, `each` / `one` before an effect's
role, four validator errors and one warning, static only. Then 2.6.0-1:
`decline()` records a decline and performs nothing (no action, no token
change); the strict-mode freeze still refuses it. Then 2.6.0-2: `claim()`
takes the burden (claimable to active, siblings lapsed) and performs
nothing; the action takes a separate `advance()`. The claimant must be
enrolled and fill the role, and the freeze refuses a claim. Then 2.6.0-3:
the claim step changes only copies in state `claimable`. Then 2.6.0-4:
`discharge_burden()` leaves claimable and lapsed copies alone and is refused
when there is no other copy; the FHIR Procedure and MedicationDispense
handlers answer `blocked`. Then 2.6.0-5: `effect transfer` leaves a finished
burden with its holder. Then 2.6.0-6: the descriptor of a burden a violation
response creates follows no Delegation; with another origin too, the status
route withholds both answers. Then 2.6.0-7: the status route withholds
`compelled: true` for an offer, beside a strict burden not in force, and with
an open alternative. Then 2.6.0-8: it withholds a true answer on a superseded
or lapsed burden. All of 2.6.0-N is in release 2.7.0. Then 2.7.1-1: it
withholds `compelled: true` for a strict burden that some action declares
violated. Then 2.7.1-2: also for an eventual burden beside such a strict one.
Then 2.7.1-3: also for a strict burden that is pending with no `triggered_by`
(parity row R37). Then 2.7.1-4: `discharge_burden()` discharges only active and
pending copies; a violated or superseded one stays as it is, and the call is
refused when no copy is open or discharged (parity row R34; R39 is the model's
one state for each burden name).

### 5.7 Role fulfilment (AM-114)
`obj fills role` in a Community or Federation body (§7.8.2; the AM-40
idiom) states who fills a role. An action declared in a role may be
performed only by an actor filling a role that declares it — engine
(`advance()` Step 2), both Kripke builders, and `available-actions`
(`obligated_not_role`). Fail-closed: an actor enrolled without a role
fills none, so a new runtime, fixture or probe must enrol each acting
actor with its role (`enroll(..., role_name=...)`, or state `fills` and
use `Runtime.build_from_spec()` / `enroll_role_fillers()`). Undeclared
actions stay unrestricted. The static builder stays unrestricted for a
spec with no `fills` statement (transitional; see CONCEPTS_INDEX).
A role may also be filled by an action (2.4.0-3): `effect fill R with X`
in an action body makes X fill R when the act is applied, checked at
`advance()` Step 6b (one filler, no refill, `excludes_role` both ways; a
refusal blocks the whole act) and granting R's on_join tokens in their
declared state. No leave act; the verifier does not model the fill
(parity row R27). See "Filling a role by an action" in
`docs/DSL_TOOLCHAIN_REFERENCE.md`.

### 5.8 Violation declaration (AM-115)
A strict burden is never violated by the engine's clock. An Action with
`declares_violation_of <burden>` (and a `requires_permit`, V-NEW-24) is a
declaration (§6.6.5): only `el_engine.declare_violation(state, spec,
burden, declarer, at_tick)` performs it — role, embargo and permit checks
as `advance()`, refused before the deadline judged at the watchdog's
wall-clock step `at_tick`, never by the holder, only active → violated.
It ends a Step 3.5 freeze, fires no response (call
`fire_violation_responses()` next) and stays outside the Kripke model
(T5 skips it; AF for strict burdens unchanged, so `check_obligation()` still
says true, while the status route answers `compelled: null` for such a
burden, 2.7.1-1, and for an eventual burden beside such a strict one until
the strict one is discharged or violated, 2.7.1-2; parity row R8).
ViolationResponse
`creates_burden_for_role: <Role>` grants to the role's fillers;
`revokes: <Authorization>` (one per line) lists what it withdraws
(V-NEW-23). `suspends: <Authorization>` and `expires: <Authorization>`
(2.5.0-2, one per line, after `revokes:`) move the permit that
Authorization grants to pending or to `expired`, for its `to_agent` or each
`to_role` filler only; the Authorization must be granted by `obligates`
(`[response-permit-authority]`). The verifier reads neither.

---

## 6. The textX Custom Classes Architecture

### 6.1 The problem solved
An early two-step pipeline design:

```
.odpel file → textX parser → generic AST → separate compilation step
           → typed Pydantic domain objects → Specification → engine
```

This created two parallel representations of the standard that had to be kept
in sync manually — the "hydration problem" identified by Igor Dejanovic.

### 6.2 The solution: grammar as schema
textX supports **custom classes**: Python classes registered against grammar
rules; textX instantiates them during parsing rather than creating generic
objects. This eliminates the separate compilation step:

```
.el file → textX parser (custom classes registered via classes= parameter)
        → typed domain objects instantiated directly
        → WorldState → engine
```

The grammar (`grammar/v2/el_grammar.tx`) is the single source of truth.
Domain objects derive from the grammar, not from UML diagrams independently.

### 6.3 Implementation pattern
```python
# In toolchain/el_parser.py
from el_domain import DOMAIN_CLASSES

mm = metamodel_from_file('grammar/v2/el_grammar.tx', classes=DOMAIN_CLASSES)
model = mm.model_from_file('scenarios/consent/consent_scenario.el')
# model.elements now contains typed domain objects, not generic textX objects
```

Class attribute names align exactly with grammar rule attribute names.
Object processors (post-parse hooks, P1–P10) handle post-parse work:
dissolving body wrappers, splitting unified item lists into typed sublists,
injecting enum defaults, unwrapping thin grammar artefacts.

**P3 process_role() dissolves HoldsToken wrappers**
After P3 runs, `role.holds_tokens` contains `DeonticToken` objects directly,
not `HoldsToken` wrapper objects. Code that traverses role token membership
must use `_obj_name(ht)` directly on each item — not `_obj_name(getattr(ht,
'token', None))`. The wrapper is dissolved at parse time; the `.token`
attribute is None on all items after processing.
Discovered during V-16a implementation (commit 3aae4be).

### 6.4 Implementation roadmap — all steps complete as of 2026-06-06

| Step | Status | Task |
|------|--------|------|
| Prep | ✓ | Create CLAUDE.md |
| 1 | ✓ | Grammar audit: rule → class mapping table (STEP1_grammar_audit.md) |
| 2 | ✓ | Write `toolchain/el_domain.py`: 64+ typed domain classes |
| 3 | ✓ | Modify `el_parser.py`: register classes via `classes=`, AM-18 grammar renames, _ELNode fix |
| 4 | ✓ | Implement object processors P1–P10 in `el_parser.py` |
| 5 | ✓ | Adapt engine to run over grammar-derived domain classes (`el_engine.py`) |
| 6 | ✓ | Kripke hybrid mode: anchor initial Kripke world to current WorldState |
| 7 | ✓ | Federation extension: federation specifications and multi-hop delegation chains (cross-community interactions are parsed, no effect) |
| 8 | ✓ | Federation scenario, community_tag actor state, build_from_federation |

**Post-step-8 work (2026-06-13/14):**
- AM-26: TokenGroup arpeggio fix + TokenGroupMember rule
- AM-27: SatisfactionCondition on Objective; Kripke propositions extended
- Kripke P3–P6 coordination semantics implemented
- el_validator.py: AM-18 class-name bug fixed; V-05 (AM-21 contract) and V-09
  (P2 body dissolution) structural bugs fixed; V-01 extended to Federation;
  V-12 extended to include Domain in all_communities index

**Next task (2026-06-06):** GP-referral scenario (see §9 and §13); built 2026-06-16 (§13.1), since superseded (§9).

---

## 7. The Runtime Engine (Layer 3)

### 7.1 Architecture
- **Stateless engine** — `(WorldState, Action) → (WorldState, TransitionRecord)`
- **Immutable WorldState** — frozen Pydantic objects, copy-on-write
- **Append-only ledger** — accountability tracing over TransitionRecords
- **Specification abstraction** — clean boundary between static model and execution
- **Seven-step execution pipeline** — expiry → initiator → discharge key →
  preconditions → embargo sweep → permit check → effect application

### 7.2 What to retain
- WorldState, ledger design, Specification abstraction: **retain fully**
- Test suite (11 scenarios against Annex B.2): **retain as regression baseline**
- Execution semantic decisions (lifecycle, discharge, delegation): **retain fully**
- Domain model classes: **regrounded** — derived from grammar, not Thomas's
  independent UML translation

### 7.3 Known issues to be aware of
1. **Precondition guard** — An action's preconditions are looked up in a
   facts dictionary, with no `eval()`, and the same check applies when a
   violation is declared. A plain precondition (`precondition: "<fact>"`)
   is not met when its fact is missing or empty (`None`, `False`, `0`, an
   empty string or an empty list). Any other value counts as met: values
   are not checked for type or meaning, so the text "false" or "no"
   satisfies it. Scenarios that take facts from external input should
   supply real booleans. A comparison precondition (2.1.0,
   `precondition: "<fact>" >= <limit>`; 2.2.0 adds `==`, `!=` and date,
   instant, duration and options limits) is judged by value: the fact must
   be reported as text in the 2.1.0 notation (`"25000000.00 AUD"`, `"8.5%"`,
   `"5.50"`, and for 2.2.0 limits `"2027-07-01"`,
   `"2027-06-30T09:00+10:00"`, `"12 hours"` or one of the options); a
   missing value, a JSON number, another currency or another kind is "not
   established" and the act is refused (`blocked`), never violated.
2. **No persistence** — WorldState in memory only.
3. **Federation scope** — Federation specifications parse and validate, and
   `build_from_federation()` enrols Domain members only. `member: C fills R`
   statements and community tags have no effect at runtime. Cross-community
   interactions are parsed with no effect.
4. **Thin speech act layer** — Authorization (revoke and reinstate, with API
   routes) and violation declaration (`declare_violation`, engine only) are
   runtime acts. A violation response can also suspend or expire the permit
   an Authorization grants (2.5.0-2); `reinstate_authorization()` raises
   `KeyError` for an Authorization with no `on_revocation` embargo, so such a
   suspended permit comes back only by `effect activate` or by its triggering
   event. The top-level `declaration` element is read by nothing, and
   `prescription` is checked by the validator only.

### 7.4 ODP-EL subset operationalized
Fully active: DeonticToken lifecycle, Burden/Permit/Embargo, Rule
(preconditions/effects), Violation materialisation, delegation (including
multi-hop chains). Rule (preconditions/effects) is active except for two
effect limits: `effect destroy` does nothing on a permit or embargo and
`effect create` always creates the token active (see Known Limitations in
`docs/DSL_TOOLCHAIN_REFERENCE.md`). `effect activate` acts on pending
instances only and `effect pend` on active instances only (2.4.1-1, 2.4.1-2).
A permit's time limit is enforced at use and written by the sweep (2.5.0-1).
A violation response can suspend or expire a permit (2.5.0-2, `suspends:`,
`expires:`); `expired` is then written with the cause `response`.

Policy values are typed and read by the engine (2.1.0, below): a
comparison's policy limit, a standing duty's `ends_at` policy and (2.2.0)
a policy-fed deadline, at the policy's `initial_value` (read-only; seeded
into `WorldState.policy_values`). The verifier reads a policy only as a
policy-fed deadline, at its declared value from the specification, and
never reads `WorldState.policy_values` (parity row R19; a test fails if a
caller passes policy values to `el_engine.deadline_text()`).
PolicyEnvelope is checked by the validator only (`envelope-membership`,
`envelope-currency`); no engine or Kripke effect.

**2.1.0 additions** (entries 2.1.0-1 to 2.1.0-25 in
`docs/el_grammar_amendments.md`; full text in
`docs/DSL_TOOLCHAIN_REFERENCE.md`, sections "Typed policy values",
"Deadlines", "Comparisons" and "Standing duties"):
- **Typed policy values.** `integer` (an `int`; in 2.0.0 every number was a
  float), `decimal`/`number` (an exact `Decimal`), `percentage` (`4.25%`),
  `amount` (`250.00 AUD`, compared only within one currency), `date`
  (`2026-11-30`), `instant` (`2026-11-30T17:00+10:00`, a UTC offset
  required), `string`, `boolean`, `duration`. Recorded deviation: a
  duration is written `60 days`, not ISO 8601 `P60D` (which is refused),
  so that 2.0.0 specifications still parse. The source standards of the
  value types are "to be confirmed".
- **Date deadlines, the clock and `as_at`.** A duration deadline (`"21
  days"`) is counted in steps from activation, as in 2.0.0 (one step is
  one minute; units second to year). A deadline that is a date or instant
  (`"by 2026-11-30"`) is judged only against a wall-clock `as_at` the
  caller supplies, and only when the runtime has a
  `DeadlineClock(utc_offset=...)`; otherwise it is "not judged" and never
  violated. `POST /check-violations?as_at=...` takes it; a naive `as_at`
  is refused.
- **Comparisons in preconditions.** `precondition: "<fact>" <op> <limit>`
  with `>=`, `<=`, `>`, `<` and a number, percentage, amount or policy
  limit (section 7.3 item 1). No arithmetic: an adapter computes a share
  and reports it as a percentage.
- **Standing duties.** `burden X { standing keeps: <comparison> ends_at:
  <date, instant or policy> ended_by: <event> ... }`: kept for a term,
  judged at each `check_live_violations(as_at, facts)` (kept, breached,
  met, not judged); no action discharges one. `POST /check-violations`
  takes `{"facts": {...}}` and returns a `standing` list. The verifier
  does not model them: the status route answers "standing duty: not
  modelled", the witness route refuses, and the recommendation never
  discharges one.
- **New validator errors:** `policy-value-type`, `calendar-date`,
  `instant-valid`, `range-ends`, `currency-code`, `comparison-type`,
  `fact-key-clash`, `comparison-in-step`, `envelope-currency`,
  `envelope-membership`, `standing-fields`, `standing-in-group`,
  `term-end-type`. **New warnings:** `[W-deadline-date-not-measured]`,
  `[W-deadline-date-invalid]`, `[W-deadline-several-durations]`,
  `[W-strict-precondition]`, `[W-standing-no-end]`,
  `[W-standing-shared-fact]`, `[W-standing-not-modelled]`. Each message
  ends "(clause to be confirmed)". `gp_referral` and `referral` each gain
  one `[W-strict-precondition]`.
- **Engine and verifier parity.** `docs/ENGINE_VERIFIER_PARITY.md` sets
  each engine rule beside the Kripke rule that models it. It is partial:
  it has rows R1 to R39 (R1 to R18: deadlines,
  the clock, policy values, preconditions, standing duties; R19:
  policy-fed deadlines; R20 to R39: later changes, listed in its header).

**2.2.0 additions** (entries 2.2.0-1 to 2.2.0-13 in
`docs/el_grammar_amendments.md`; full text in the same sections of
`docs/DSL_TOOLCHAIN_REFERENCE.md`). No 2.1.0 verdict or reason text
changed; the 29 published specifications are pinned by
`tests/test_published_specs_unchanged.py` (golden file
`tests/published_specs_golden.json`, regenerated only by hand for an
intended change):
- **`==` and `!=`** in comparisons and in a standing duty's `keeps`:
  `precondition: "approvals" == 2`. Exact equality of the values (`"2.0"
  == 2` holds). `=>` stays a syntax error.
- **Date, instant and duration limits:** `precondition: "certificate
  expiry" >= 2027-06-30`, `"notified at" <= 2027-06-30T17:00+10:00`,
  `"notice given within" <= 24 hours`, or a policy of type date, instant
  or duration. A date is never compared with an instant; a duration limit
  is never signed (`+60 days` is a syntax error in a comparison).
- **`deadline: <Policy>`:** `deadline: NoticePeriod` names a Policy of
  type duration; the deadline is its declared value, read through one
  resolver, `el_engine.deadline_text()`, by the engine, both verifier
  builders and the validator. Violation lines end `(policy NoticePeriod =
  24 hours)`. A policy of another type or a negative duration is the
  error `deadline-policy-type`. A standing duty takes no deadline.
- **Options sets:** `options ApprovalStates [pending, approved,
  rejected]` (top-level). A policy whose type names a declared options
  set takes one of its options (`policy-value-type`); a type that names
  no options set stays unchecked and silent. A comparison against a
  policy of an options type uses `==` and `!=` only (`precondition:
  "approval" == RequiredState`); there is no option literal. `options` is
  a keyword only at the start of a top-level element; it is not reserved
  as a name.
- **New validator errors:** `deadline-policy-type`, `option-duplicate`,
  `option-set-name`. The validator has 71 rules: 45 errors and 26
  warnings. Reworded `comparison-type` messages (invalid specifications
  only; see `CHANGELOG.md`).
- 2.3.0 adds three validator warnings,
  `W-breach-response-duty`, `W-refused-attempts-burden` and
  `W-breach-undeclarable`; the validator has 74 rules: 45 errors and 29
  warnings.
- 2.4.0 (2.4.0-1): the validator warning `W-burden-not-modelled`, a
  burden with no root (no Commitment, ViolationResponse `creates_burden`,
  Authorization `creates_burden_on_authority` or Delegation
  `transfers_token_group` creates it for a holder), so the verifier gives
  no verdict on it. It fires on 5 published files (8 warnings), the
  fifth being the procurement tender (one warning, on
  `incidentNotificationBurden`, since 2.4.0-5).
- 2.4.0 (2.4.0-2 to 2.4.0-6): an action fills a role (`effect fill
  <Role> with <Object>`, section 5.7); the validator error
  `fill-one-filler` and the warnings `W-fill-role-filled`,
  `W-fill-excluded-role` and `W-fill-not-modelled`. The two added in
  2.5.0-1 are `[W-authorization-duration]` and `[W-strict-timed-permit]`;
  2.5.0-2 adds the error `[response-permit-authority]`. The warning
  `[W-embargo-deadline]` (2.5.2-1) says that an embargo's deadline is
  recorded and not enforced. The role-type rules (2.5.2-2): a
  role's `instances:` line and six errors and two warnings on role counts,
  names and `isa`, read by the validator only (see "Role types and
  `instances:`" in `docs/DSL_TOOLCHAIN_REFERENCE.md`). The newest are the
  role-label ones (2.5.2-3): role references are looked up per community,
  `Community.role` is accepted on them, an effect's `from` / `to` and an
  Authorization's `to_role`, `each` / `one` may precede an effect's role,
  and four errors and one warning cover a label that two communities
  declare (an error when anything names it, since the run time compares
  labels only), a bad qualifier and a bare `to` / `from` on a role with
  several occurrences (see "Role labels and `Community.role`" in
  `docs/DSL_TOOLCHAIN_REFERENCE.md`). With these the validator has 96
  rules: 57 errors and 39 warnings.

Partly implemented: Federation (specifications parse and validate; the
loader covers Domain members only, see section 7.3 item 3).

Not implemented: ActionTemplate, naming contexts, cross-community
interactions (parsed, no effect), multi-party authorization chains, full
speech act taxonomy, Calendar EO.

---

## 8. FHIR Integration (Layer 1)

`toolchain/fhir_mapper.py` implements 22 formal mapping rules from FHIR R4
resources to DSL-EL governance constructs. Domain-specific to clinical AI.

Key files:
- `toolchain/ai_diagnostic_bundle.json` — FHIR R4 bundle for the consent scenario
- `toolchain/fhir_mapping_table.md` — full 22-rule mapping table
- `scenarios/fhir/generated_governance.el` — output of the mapper pipeline

The consent scenario demonstrates that the delegation chain
GPPracticeParty → SpecialistAgent → AIDiagnosticAgent without
`discharge_mode: strict` satisfies EF but not AF for `seekConsentObligation`.

FHIR integration is domain-specific. The governance layers (2–4) must remain
domain-independent. Never let clinical or FHIR concepts leak into
`el_validator.py`, `el_reasoner.py`, or `el_kripke.py`.

---

## 9. Governance Scenarios

| Scenario | Path | Purpose | Status |
|----------|------|---------|--------|
| Clinical AI consent (v2) | `scenarios/consent/consent_scenario.el` | EDOC 2026 primary demonstration; Layer 4 validation | ✓ Complete |
| Clinical AI consent (v1) | `scenarios/consent/consent.odpl` | v1 grammar version of same scenario | ✓ Stable |
| E-commerce | `scenarios/ecommerce/ecommerce_scenario.el` | Non-clinical reference scenario: a firm's system orders under a revocable authority and the firm answers for it | ✓ Complete; limits in `scenarios/README.md` |
| FHIR-generated | `scenarios/fhir/generated_governance.el` | Output of FHIR mapper pipeline | ✓ Complete |
| Kent Library | Annex B.2 of X.911 | Thomas's regression baseline (in pyodpel test suite) | ✓ Stable |
| GP-referral | `scenarios/gp_referral/gp_referral_scenario.el` | Multi-party delegation across primary/specialist care; federation scenario | Superseded by `scenarios/referral/referral_scenario.el` (see `scenarios/README.md`) |

---

## 10. Key Invariants — Never Break These

1. **Grammar is the schema.** Domain objects must derive from
   `grammar/v2/el_grammar.tx`. If grammar and domain classes diverge,
   grammar wins.

2. **Every validator rule must cite an ISO clause.** Format:
   `# §X.Y: description`. Do not add rules without a standard reference.
   The 2.1.0 and 2.2.0 rules (section 7.4) are not yet traced: each
   message ends "(clause to be confirmed)".

3. **Every grammar amendment must be logged in `docs/el_grammar_amendments.md`**
   with type (AM/V-NEW/DOC), rationale, and confirmed/tentative status.

4. **The arpeggio cross-reference list bug is real.** Never introduce a
   comma-separated `[Rule]*` list in a body rule. Use the per-line declaration
   pattern (one `keyword: <ref>` per line, collected in a `*=` list).

5. **Thomas's test suite is the regression baseline.** Any engine change that
   breaks Annex B.2 scenario behaviour is a regression.

6. **Layer 4 pre-execution mode is complete.** The hybrid mode (anchoring
   initial Kripke world to current WorldState from ledger) is implemented.
   Do not conflate pre-execution and hybrid modes in comments or tests.

7. **Layers 2–4 must remain domain-independent.** Domain-specific logic
   belongs in Layer 1 adapters (`fhir_mapper.py` and equivalents). Never
   let FHIR or clinical concepts leak into `el_validator.py`,
   `el_reasoner.py`, or `el_kripke.py`.

8. **Do not modify `grammar/v1/`.** It is stable, published, and referenced
   by SoSyM 2025 and EDOC 2024 papers.

9. **Domain does not get V-01.** The Domain grammar rule has no
   `objective=Objective` field. Domain's `.objective` is always `None` at
   runtime (Python inheritance from Community does not imply grammar
   enforcement). Applying V-01 to Domain would produce a false error on
   every domain. See open item in §13.

---

## 11. What NOT to Do

- Do not invent grammar constructs without tracing them to a standard section.
- Do not use `eval()` for guard expression evaluation (fail-open — see §7.3).
- Do not create a separate domain model independent of the grammar.
- Do not introduce comma-separated cross-reference lists in body rules.
- Do not modify Thomas's test scenarios without documenting the deviation.
- Do not modify `grammar/v1/` — it is frozen.
- Do not let domain-specific concerns propagate into Layers 2–4 modules.
- Do not apply V-01 to Domain elements (grammar has no objective on Domain).
- Deontic scoping asymmetry: burden is scoped differently from permit/embargo (see coordination_design_note_v3.md §13.5). Don't assume a burden's governing context matches its co-located domain boundary.

---

## 12. Collaborators

- **Zoran Milosevic** — project lead, ODP-EL domain expert,
  computable-governance organisation co-founder. Brisbane, Australia.
  Corresponding author on EDOC 2026 paper.

- **Igor Dejanovic** — textX creator, computable-governance organisation
  co-founder. Confirmed the textX custom classes architecture direction
  (June 3, 2026).

- **Peter Linington** — co-author of Linington/Milosevic/Dejanovic/Tanaka
  SSM 2025 paper; foundational ODP-EL work acknowledged in EDOC 2026 paper.

---

## 13. Open Items (as of 2026-06-18)

These are known gaps or deferred decisions. Address them before EDOC 2026
submission or when the relevant scenario demands it.

### 13.1 GP-referral scenario — built and verified (2026-06-16)

**What:** Built and verified per coordination_design_note_v3.md §13.1.
Spans GPPracticeCommunity and SpecialistCommunity via Federation,
exercising cross-community Delegation (GPPracticeParty →
SpecialistClinicianAgent), TokenGroup with both `all_discharged` and
`any_discharged` satisfaction conditions, and Kripke EF/AF verification.
Kripke model: 144 worlds, 270 edges. 7/7 PASS on the four verification
questions (Q1-Q4), reached after fixing two scenario-authoring bugs
(missing Commitment declarations for two TokenGroup members;
any_discharged SUPERSEDED-suppression scoping — see design note §13.2
items 7-9 for what those bugs surfaced).

**Next action:** none outstanding for the scenario itself. See design
note §13.4 for the TokenGroup/V-16 follow-on item this build surfaced.

### 13.2 EDOC 2026 — 31-vs-30-worlds Kripke discrepancy
**What:** The paper states 31 Kripke worlds for the consent scenario under
`discharge_mode: eventual`; the verifier currently produces 30. The off-by-one
must be resolved and the paper figure reconciled before submission.
**Next action:** Trace world construction in `el_kripke.py`; identify the
missing world and decide whether it reflects a paper error or a verifier bug.

### 13.3 Domain objective — future grammar amendment
**What:** §7.5.1 states that a domain IS a community type and should have an
objective. The current Domain grammar rule has no `objective=Objective` field,
so V-01 cannot be applied to Domain without producing false errors. A future
amendment should add `objective=Objective` to Domain (making it mandatory as
in Community and Federation) and extend V-01 accordingly.
**Next action:** Open a new AM entry (AM-28 or next available) when the Domain
objective grammar change is ready to implement; update V-01 at the same time.

### 13.4 fill_role / leave_role speech acts — future work
**What:** ODP-EL includes `fill_role` and `leave_role` as speech acts that
govern when an enterprise object enters or exits a community role. These are
not yet modelled as first-class grammar constructs or runtime operations.
The current `JoinLeaveEffect` in ContractDecl is a grammar convenience with
no standard grounding (see AM-11 — agreed to remove). The standard-compliant
replacement requires explicit `ActionDecl` with `DeonticEffect` for role entry/exit.
**Fill: done (2.4.0-2 to 2.4.0-5)** as an action effect, `effect fill R
with X`, not as a separate speech act (section 5.7).
**Next action:** leave (and refill) is still future work; defer until
Layer 3 engine integration work resumes.

### 13.5 Agent-facing REST query surface — complete (2026-06-19)

**What was built:** Four endpoints in `toolchain/el_api.py` (419 lines,
commit d0dcab6) forming the agent-facing query surface over the Kripke
model:

- `GET /actors/{actor_name}/available-actions` — what can this agent do
  right now given its current token state (Layer 2, EF reachability)
- `GET /communities/{community_name}/objective-reachable` — is the
  community objective still reachable from the current world (Layer 4,
  EF query)
- `GET /communities/{community_name}/objective-score` — priority-weighted
  utility of the current world (Layer 4, §C.3 utility function)
- `GET /communities/{community_name}/recommended-action` — Bellman-optimal
  next action with Q-value and ranked alternatives (Layer 4, §C.4 Bellman
  value iteration, single `bellman_values()` call, greedy argmax)

All four query endpoints share the same `_runtime` singleton and
`build_kripke_from_runtime` pattern with `_KRIPKE_HORIZON = 10`.

Two additional endpoints added (commit 7dcefcf):

- `POST /actors/{actor_name}/execute-action` — advance runtime state
  by executing an action; returns TransitionRecord fields plus updated
  world state, new recommended action, new objective score, and EF
  reachability. Uses `utility_for_objective` consistent with endpoint 3.
  Blocked outcome returns reason string (fail-safe precondition guard, §7.3).
- `POST /reset` — rebuilds the runtime from the active scenario's builder
  (`_SCENARIO_BUILDERS[_active_scenario]`; the default is `referral`),
  resetting all token states to initial PENDING.

**Next action:** Coordination UI widget in computable-governance-ui
(port 8001, GP-referral scenario, role-selector + recommended-action
panel + execute button). See coordination_design_note_v3.md §13.3.

## Git remotes
`origin` is the working remote. Never push to the remote named `public`
unless explicitly asked.

## Commit Conventions

Never add Co-Authored-By lines to commit messages. Commits must show
only zoranm as author. Do not include Claude attribution in any git
metadata, commit messages, or comments.

Correct format: "AM-XX: brief description of change"

Never add lines like: "Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"

**Never run `git commit` unless Zoran's message contains an explicit,
unambiguous instruction to commit** — the literal word "commit" (or
equivalent — "commit now", "go ahead and commit", "please commit") used
as a directive, not merely present incidentally. A request for a diff, a
review, an answer to a question, or a vague "continue"/"ok" does not
count, even if it follows a discussion that made committing seem like
the obvious next step. If a message is garbled, truncated, or looks like
a paste/rendering artifact (stray prompt characters, repeated tokens),
do not treat it as approval on the strength of a keyword match alone —
confirm first. If in doubt at all, treat it as "no" and ask.

`git add`, `git status`, `git diff`, and `git log` remain fine to run
freely without asking.
