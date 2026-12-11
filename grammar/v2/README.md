# ODP-EL Grammar — Version 2

This directory contains the extended, unified textX-based implementation
of the ODP Enterprise Language (ISO/IEC 15414:2015), developed by
Zoran Milosevic (Deontik) as the basis for the EDOC 2026 paper.

## Files

- `el_grammar.tx` — unified ODP-EL grammar with greatly extended coverage
  of ISO/IEC 15414 concepts (estimated ~95%) in a single file

## Coverage

Version 2 provides greatly extended coverage of ISO/IEC 15414 concepts
(estimated ~95%). Key advances over v1:

- Unified single-file grammar (no partitioning required)
- Top-level speech act declarations (commitment, delegation, authorization,
  declaration) as first-class constructs
- Order-independent body items within enterprise specifications
- Complete deontic token lifecycle (burden, permit, embargo)
- Delegation chains with sub-delegation control and discharge modes
- Federation constructs for multi-community governance
- Policy envelope and policy value integrated into the unified grammar
- Cross-reference resolution across all construct types

## 2.1.0 and 2.2.0 additions

Full text in `docs/DSL_TOOLCHAIN_REFERENCE.md`; each change is logged as
2.1.0-1 to 2.1.0-25 and 2.2.0-1 to 2.2.0-13 in
`docs/el_grammar_amendments.md`. Items without a version are 2.1.0.

- **Typed policy values.** `integer`, `decimal` (`number` is an alias),
  `percentage` (`4.25%`), `amount` (`250.00 AUD`), `date` (`2026-11-30`),
  `instant` (`2026-11-30T17:00+10:00`, a UTC offset required), `string`,
  `boolean` and `duration`. An integer literal is an integer and a decimal
  is exact (in 2.0.0 every number was a float); `1e3`, `+5`, `5.` and `.5`
  are syntax errors.
- **Durations.** Written as a whole number and a unit, `60 days`, as in
  2.0.0. This is a recorded deviation: ISO 8601 writes `P60D`, which is
  not accepted.
- **Date deadlines.** A `deadline` string that is a date or an instant
  (`"by 2026-11-30"`, `"2026-11-30T17:00+10:00"`) is judged against a
  wall-clock time supplied at check time, under a clock; a duration
  deadline (`"21 days"`) is counted from activation, as in 2.0.0.
- **Comparisons in preconditions.** `precondition: "<fact>" >= <limit>`
  (also `<=`, `>`, `<`, and from 2.2.0 `==`, `!=`), the limit a number,
  percentage, amount or policy, and from 2.2.0 a date, instant or duration
  literal or policy, or a policy of an options type (`==` and `!=` only).
  There is no arithmetic.
- **Options sets (2.2.0).** `options ApprovalStates [pending, approved,
  rejected]` declares the options a user-defined policy type allows; a
  policy of that type takes one of them. A type that names no options set
  is not checked, as in 2.1.0.
- **Policy-fed deadlines (2.2.0).** `deadline: NoticePeriod` names a
  Policy of type duration instead of quoting the duration; the deadline
  is the policy's declared value, read-only, counted as the same literal
  duration would be.
- **Standing duties.** `burden X { standing keeps: <comparison>
  ends_at: <date, instant or policy> ended_by: <event> ... }`: a burden
  kept for a term and judged at each check.

The source standards and ISO/IEC 15414 clauses of these additions are to
be confirmed; each new validator message ends "(clause to be confirmed)".

## 2.3.0: violation records

Logged as 2.3.0-1 to 2.3.0-6 in `docs/el_grammar_amendments.md`; full
text in "Violation records" in `docs/DSL_TOOLCHAIN_REFERENCE.md`.

- `declares_violation_of` may name a permit or an embargo (V-NEW-24);
  the violation is recorded as an event, not a token state.
- `on_violation_of` may name a permit or an embargo; the response fires
  once per violation record.
- **`also_on_refused_attempts: true`**, an optional line in a
  `violation_response` before `description`: the response also fires on
  records of refused attempts (recorded by `Runtime.advance()`), once per
  occurrence. Default false.

## 2.4.0: filling a role by an action

Logged as 2.4.0-2 to 2.4.0-6 in `docs/el_grammar_amendments.md`; full
text in "Filling a role by an action" in `docs/DSL_TOOLCHAIN_REFERENCE.md`.

- **`effect fill <Role> with <Object>`**, a line in an action body (not a
  Step or ConditionalAction body), one fill per line: `effect fill
  contractorRole with SupplierA`. When the action is performed, the object
  comes to fill the role, and the role's `on_join` tokens are granted to
  it in their declared state.
- **A refused fill refuses the whole act:** if the role is not declared in
  exactly one community, if the object or another already fills it, or if
  `excludes_role` applies either way. There is no leave and no refill.
- **Validator.** Error `[fill-one-filler]` (one action fills a role
  twice); warnings `[W-fill-role-filled]`, `[W-fill-excluded-role]` and
  `[W-fill-not-modelled]`.
- **Not modelled by the verifier.** The Kripke model does not follow a
  fill made by an action (row R27 of `docs/ENGINE_VERIFIER_PARITY.md`).

## 2.5.0: permit time limits and responses that act on a permit

Logged as 2.5.0-1 and 2.5.0-2 in `docs/el_grammar_amendments.md`; full
text in "Permit time limits (2.5.0)" and "Violation responses that suspend
or expire a permit (2.5.0)" in `docs/DSL_TOOLCHAIN_REFERENCE.md`.

- **A permit's `deadline` is enforced:** a duration (`deadline: "5
  minutes"`), a date or instant (`deadline: "by 2026-05-20"`) or a duration
  policy (`deadline: NoticePeriod`). A duration limit is counted from the
  instance's first activation, and a use past it is refused. A date or
  instant limit is not checked at use, only at the sweep
  (`check_live_violations()`), against the caller's `as_at` and only under
  a `DeadlineClock`. A limit with no measurable duration or date never
  elapses.
- **A new permit state, `expired`.** The sweep writes it for a permit whose
  time is up. It cannot be declared in `state:`, and it is final for that
  instance: only a new grant brings the permit back.
- **`suspends:` and `expires:`**, optional lines in a `violation_response`,
  one Authorization per line, written after any `revokes:` lines and in
  that order: `suspends: TimedAuth`, `expires: TimedAuth`. `suspends:`
  moves the permit that Authorization grants from active to pending;
  `expires:` moves it from active or pending to `expired`. They act only on
  the instance of its `to_agent`, or of each actor filling its `to_role`.
- **Restoring a suspended permit.** Under an Authorization with no
  `on_revocation` embargo it comes back only by `effect activate` or by its
  triggering event.
- **Validator.** Error `[response-permit-authority]` (a named Authorization
  is not granted by the response's `obligates`); warnings
  `[W-authorization-duration]` (an Authorization's `duration` is recorded
  and not enforced) and `[W-strict-timed-permit]` (a strict burden whose
  discharge needs a permit with a time limit can get stuck).
- **Not modelled by the verifier.** The Kripke model has no permit time and
  reads neither `suspends:` nor `expires:` (rows R28 and R31 of
  `docs/ENGINE_VERIFIER_PARITY.md`). For a strict burden that needs such a
  permit, `GET /obligations/{token_name}/status` answers `compelled: null`.

## Role instances (since 2.5.1)

Logged as 2.5.2-2 in `docs/el_grammar_amendments.md`; full text in "Role
types and `instances:`" in `docs/DSL_TOOLCHAIN_REFERENCE.md`.

- **`instances:`**, an optional line anywhere in a role body: `instances:
  3`, `1..10`, `0..1` or `0..*`. It says how many occurrences of the role
  the community may have. `instances` is not a reserved word.
- **Default** with no line: exactly one. A domain's `controlled_role` with
  no line takes any number.
- **Read only by the validator for now.** The engine, runtime and verifier
  do not read it.

## Role labels, `Community.role` and `each` / `one`

Logged as 2.5.2-3 in `docs/el_grammar_amendments.md`; full text in "Role
labels and `Community.role`" in `docs/DSL_TOOLCHAIN_REFERENCE.md`.

- **A role's name is only a label**, so `A.dev` and `B.dev` are different
  roles. A role reference (`X fills R`, a federation `member` line's
  `fills`, `effect fill`, a violation response's `creates_burden_for_role`,
  `isa`) is looked up per community: the enclosing community's own role,
  else the one role with that label anywhere, else an error that names each
  choice.
- **The qualified form `Community.role`** is accepted on those references,
  on an Authorization's `to_role` and on an effect's `from` and `to`:
  `bo fills B.dev`, `effect create duty to B.taker`. The parser keeps only
  the label in the stored `from_role`, `to_role` and `authorized_role`; the
  validator checks the community part.
- **A label that two communities declare** is a warning when nothing names
  it and an error when anything does, because the run time cannot tell such
  roles apart yet.
- **`each` / `one`**, an optional word before the role in `effect create|
  transfer ... to R` and `transfer ... from R`: `to each developer`,
  `to one developer`. A bare `to` or `from` on a role whose maximum is not 1
  is an error (`clone` and `activate` are not checked). The word counts
  only when more text follows it on its line, so `oneDesk`, `eachDesk` and
  a role named `one` at the end of a line read as before. The run time does
  not read it yet.

## Known Gaps

The remaining gaps are semantic precision items rather than missing
concepts; see `docs/el_grammar_amendments.md` and the Known Limitations
in `docs/DSL_TOOLCHAIN_REFERENCE.md`.

## Reference

This grammar is described in:

> Milosevic, Z. (2026). *Computable Governance for Autonomous Agents.*
> EDOC 2026. *(in preparation)*

## Relationship to v1

Version 2 is not a direct extension of v1 — it is an independent
reimplementation that addresses the open design questions documented
during v1 development, particularly around token lifecycle, delegation
semantics, and the integration of policy constructs. Both versions are
MIT licensed and can be used independently.
