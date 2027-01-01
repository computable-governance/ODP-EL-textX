# DSL-EL Toolchain — Technical Reference
## Validator, Reasoner, and Architecture Overview

This document describes what each component of the DSL-EL toolchain does,
how they relate to each other, and where they sit in the four-layer
ComputableGovernance stack. Intended as project context for future sessions.

---

## Component Overview

```
el_grammar.tx     — textX grammar defining the DSL syntax
el_parser.py      — loads grammar, parses .el files, invokes validator
el_validator.py   — 96 rules (57 errors, 39 warnings) checked at specification time
el_reasoner.py    — governance queries over the static model
el_kripke.py      — Layer 4 Kripke semantics (modal obligation verification)
example.el        — payment processing scenario exercising all constructs
```

---

## The Validator (`el_validator.py`)

### What it does

Runs at **specification time**, before any execution. Takes a parsed DSL-EL
model and checks it against 96 rules: 57 errors and 39 warnings (tags
beginning `[W-`). Each rule in the table below is traced to a clause of
ISO/IEC 15414:2015; the rules added in 2.1.0 and 2.2.0 end "(clause to be
confirmed)", and the 2.3.0 ones cite their clauses. Analogous to a compiler's semantic phase — the grammar
checks syntax, the validator checks meaning.

`validate_spec()` returns one list of messages; `parse()` splits it into
`errors` and `warnings`, and a specification with no errors is `ok`.
Does not execute anything; reasons over the static model only.

### Rules

The original 15 rules:

| Rule | Clause | What it checks |
|------|--------|----------------|
| V-01 | §7.7   | Every community has exactly one objective |
| V-02 | §7.8.5 | Every process has at least one step |
| V-03 | §7.8.5 | Every step has at least one actor |
| V-04 | §7.8.5 | Process declares initiation and termination |
| V-05 | §7.8.2 | Assignment policy references an existing role |
| V-06 | §7.7   | Sub-objective assigned_to references existing role or process |
| V-07 | §7.10.1| Delegation from/to must be party or agent kind |
| V-08 | §7.10.1| Sub-delegation only if parent has sub_delegation_allowed: true |
| V-09 | §6.4.1 | A deontic token held by exactly one active enterprise object |
| V-10 | §6.6.2 | Commitment actor must be party or agent |
| V-11 | §7.10.5| Prescription actor must be party/agent or hold a permit |
| V-12 | §7.5.2 | Federation members reference declared communities |
| V-13 | §7.9.4 | Pessimistic enforcement must declare a mechanism |
| V-14 | §7.9.1 | PolicyRef target exists in community scope |
| V-15 | §7.10.1| The token a delegation transfers has an origin: a Commitment that names it, or a Role that holds it |

Added before v2.0.0 (33; v2.0.0 has 48 rules in all):
- Errors: `V-17` (a burden whose action an embargo prohibits);
  `V-NEW-10`, `V-NEW-19`, `V-NEW-21` to `V-NEW-25`; five Authorization
  checks (the authority is a party; a revocable authorization names an
  `on_revocation` embargo; exactly one of `to_agent` and `to_role`;
  `grants_permit` names a permit; `on_revocation` names a declared
  embargo); `E-16a` (a token-group member with no backing commitment or
  delegation).
- Warnings: `[W-16b]` to `[W-16h]`, `[W-18]` to `[W-29]`.

Added in 2.1.0 (20):
- Errors: `policy-value-type`, `calendar-date`, `instant-valid`,
  `range-ends`, `currency-code` (see "Typed policy values");
  `comparison-type`, `fact-key-clash`, `comparison-in-step`,
  `envelope-currency`, `envelope-membership` (see "Comparisons");
  `standing-fields`, `standing-in-group`, `term-end-type` (see "Standing
  duties").
- Warnings: `[W-deadline-date-not-measured]`, `[W-deadline-date-invalid]`,
  `[W-deadline-several-durations]` (see "Deadlines");
  `[W-strict-precondition]` (see "Comparisons"); `[W-standing-no-end]`,
  `[W-standing-shared-fact]`, `[W-standing-not-modelled]` (see "Standing
  duties").

Added in 2.2.0 (3):
- Errors: `deadline-policy-type` (see "Deadlines"); `option-duplicate`,
  `option-set-name` (see "Typed policy values", options sets).

2.3.0 (3; V-NEW-24 rewritten):
- Warnings: `[W-breach-response-duty]`, `[W-refused-attempts-burden]`,
  `[W-breach-undeclarable]` (see "Violation records"). V-NEW-24 now
  accepts a permit or an embargo as the target of `declares_violation_of`.

Added in 2.4.0 (5):
- Errors: `fill-one-filler` (see "Filling a role by an action").
- Warnings: `[W-burden-not-modelled]` (see "Burdens the verifier does not
  model"); `[W-fill-role-filled]`, `[W-fill-excluded-role]`,
  `[W-fill-not-modelled]` (see "Filling a role by an action").

Added in 2.5.0 (3):
- Errors: `response-permit-authority` (see "Violation responses that
  suspend or expire a permit (2.5.0)").
- Warnings: `[W-authorization-duration]`, `[W-strict-timed-permit]` (see
  "Permit time limits (2.5.0)").

Added in 2.6.0 (9):
- Errors: `instances-repeated-line`, `instances-min-above-max`,
  `instances-zero-maximum`, `instances-too-many-fillers`,
  `instances-duplicate-filler`, `role-name-duplicate` (see "Role types
  and `instances:`"; clause to be confirmed).
- Warnings: `[W-embargo-deadline]` (an embargo's deadline is recorded and
  not enforced, so the prohibition is not lifted when that time is up;
  clause to be confirmed); `[W-isa-not-read]`,
  `[W-instances-not-modelled]` (see "Role types and `instances:`").

Added with role labels (5):
- Errors: `role-label-shared-used`, `role-label-ambiguous`,
  `role-qualifier-unknown`, `effect-role-needs-each-one` (see "Role labels
  and `Community.role`"; clause to be confirmed).
- Warnings: `[W-role-label-shared]` (see the same section).

### Usage

```python
from el_validator import validate_spec
errors = validate_spec(model)   # returns list[str]
```

Or via the parser (validation is on by default):

```python
from el_parser import parse
result = parse("my_spec.el")
if result.ok:
    print("Valid")
else:
    for err in result.errors:
        print(err)
```

### Conditional actions

In the standard's sense (§6.4.6) a conditional action is an action whose
performance depends on the tokens its participants hold: permits it
requires, burdens that favour it, embargoes that inhibit it. In this
toolchain that is an ordinary role `action` with `requires_permit` and
`inhibited_by_embargo` lines. The engine refuses it to a performer who
does not hold every required permit, or who holds an active embargo
covering it. A burden favours it through its `for_action` (or, for a
burden with no `for_action`, an action that names it with
`favoured_by_burden`). The reasoner's `can_perform()` reads the same
`requires_permit` and `inhibited_by_embargo` lines; it does not read
favouring burdens.

Two forms are accepted but not acted on (see "Found by running contract
clauses" under [Known Limitations and Open
Issues](#known-limitations-and-open-issues)):
- the `conditional_action` keyword is parsed and its token names are
  resolved, but nothing reads it;
- `requires_permit <permit> for <role>` is parsed and the role stored, but
  the performer's own permit is checked.

---

## Typed policy values (2.1.0)

### Scope of values

- The DSL types the values a specification states (policy values) and the
  values a comparison reads. It is not a general type system or an
  expression language.
- Value kinds: string, boolean, integer, exact decimal (`number` is an
  alias of `decimal`), percentage, amount (a number and a currency code),
  date, instant (a date and time with a UTC offset), and duration (written
  as in 2.0.0). A policy value may also be an integer interval (`7..10`)
  or an option of a user-defined type; from 2.2.0 an `options` set
  declares the options a type allows.
- A comparison has one reported fact, one of `>=`, `<=`, `>`, `<`, `==`,
  `!=` (`==` and `!=` from 2.2.0), and one limit: a number, percentage,
  amount, date, instant or duration literal, or a policy of one of those
  types (date, instant and duration from 2.2.0), or, from 2.2.0, a policy
  of an options type with `==` and `!=` only. There is no `and` or `or`,
  no arithmetic and no functions (`and` and `+` are syntax errors; no
  "date plus 30 days"), and a date is never compared with an instant. An
  action may carry several preconditions: all must
  hold, and a refused act gives the reason of the first one that fails (a
  false comparison is reported before one not established). A standing
  duty's `keeps` is one comparison.
- Types are checked where a value meets a limit. At specification time, a
  policy value is checked against its type keyword or, from 2.2.0, its
  declared options set (`policy-value-type`) and its envelope (`envelope-membership`, `envelope-currency`), and a
  comparison's limit against the comparable kinds (`comparison-type`). At
  run time, a reported value is checked against the kind of its limit:
  another kind, another currency or another notation is not established.
  A fact's name is free text and the specification declares no type for
  it; reading one fact in two ways is an error (`fact-key-clash`).
- Amounts are compared only within one currency and are never converted.
  A share, ratio or total is computed by the adapter and reported as a
  percentage or an amount.
- Notation follows existing standards where one exists: ISO 8601 for dates
  and instants, and the ISO 4217 three-letter form for currency codes (the
  code list itself is not checked); the source clauses are to be
  confirmed. Durations are written `60 days`, not ISO 8601 `P60D`, which
  is refused. Where a domain has its own standard, a domain extension
  should adopt it rather than invent a notation (for example, FHIR
  quantities with UCUM units for clinical values; these source standards
  are to be confirmed).
- The set of value kinds is deliberately small and general. A domain that
  needs more, such as quantities with units, may add its own kinds as an
  extension to the language. An extension adopts that domain's own
  standard notation, says so, and keeps the same rules: values are
  compared, never computed. No such extension exists yet. Computation,
  structured data and rule languages stay outside the DSL, behind the
  adapter that reports the facts.

### Types and literals

A Policy's `initial_value`, its envelope values and the ends of a
`range of [a to b]` envelope rule are typed literals. A NormativePolicy's
`initial_value` uses the same literals.

The value types are adopted from existing standards rather than invented
here. Where the source has not yet been checked against the standard's
text, the table says so.

| Type keyword | Literal form | Example | Held as | Source standard |
|---|---|---|---|---|
| `integer` | ASCII digits, optional leading `-` | `3`, `-5` | `int` | source standard to be confirmed |
| `decimal` | digits `.` digits, optional leading `-` | `0.75`, `4.50` | `decimal.Decimal`, as written | source standard to be confirmed |
| `number` | alias of `decimal` | `4`, `4.5` | as `decimal` | source standard to be confirmed |
| `percentage` | a number followed by `%` | `4.25%`, `6%` | `Percentage`; the number as written (4.25, not 0.0425) | source standard to be confirmed |
| `amount` | a number, then a three-letter currency code | `250.00 AUD` | `Amount` (number and code as written) | currency code: ISO 4217 alphabetic code form (edition to be confirmed); number: as `decimal` |
| `string` | a quoted string | `"standard"` | `str` | — |
| `boolean` | `true` or `false` | `true` | `bool` | — |
| `duration` | a whole number and a unit (unchanged from 2.0.0) | `60 days`, `1 year` | `Duration` | none: DSL notation (recorded deviation, see below) |
| `date` | `YYYY-MM-DD` | `2026-11-30` | `Date`, as written | ISO 8601 extended calendar date (part and edition to be confirmed) |
| `instant` | `YYYY-MM-DDTHH:MM[:SS]` then `Z` or `±HH:MM` | `2026-11-30T17:00+10:00`, `2026-11-30T07:00Z` | `Instant`, as written | ISO 8601 extended date and time with a UTC offset (part and edition to be confirmed); strict profile |

Other value forms: an integer interval `7..10` (accepted for `integer`,
`decimal` and `number`), and a bare name (an option of a user-defined
type such as `policy Tier : TierOptions`).

**Options sets (2.2.0).** `options <Name> [<option>, ...]` declares the
options a user-defined type allows (source standard to be confirmed):

```
options ApprovalStates [pending, approved, rejected]

policy RequiredState : ApprovalStates {
    initial_value: approved
    envelope { one of [approved, rejected] }
}
```

- An options set is a top-level element. Its options are plain names,
  comma-separated, at least one; they are not cross-references.
- A policy whose type names a declared options set takes one of its
  options: its `initial_value`, envelope values and range ends are checked
  (`policy-value-type`). A quoted string and a bare name both read as
  text, so `"approved"` is the option `approved`.
- A type that names no options set is not checked, as in 2.1.0:
  `policy Tier : TierOptions { initial_value: gold }` with no `options
  TierOptions` validates with no message.
- An option listed twice is the error `option-duplicate`. An options set
  named like a type keyword (`options date [...]`) is the error
  `option-set-name`: `policy P : date` is a date policy and never takes
  the options. A name that only begins with a keyword (`dateWindows`) is
  accepted.
- `true` and `false` parse as booleans, so an option with either name is
  never matched by a value. If two options sets share a name, the first
  declared is read.
- A comparison may use a policy of an options type as its limit, with
  `==` and `!=` only (see "Comparisons").

**Principles.**
- The DSL compares typed values. It does not compute with them: there is
  no arithmetic and there are no expressions.
- Amounts are compared only within one currency. They are never converted.
- Durations go down to minutes (the units are minute, hour, day, week,
  month and year, singular or plural). For comparison a month is 30 days
  and a year is 365 days, the engine's existing deadline unit table, in
  which one step is one minute.
- Instants are compared by the moment they denote: `17:00+10:00` equals
  `07:00Z`. An instant needs a UTC offset. Seconds may only be `:00`.
  Fractional seconds and zone names are not accepted.
- The duration notation `60 days` is not ISO 8601 (which writes `P60D`).
  This is a recorded deviation from the principle of adopted notations,
  kept so that 2.0.0 specifications still parse.

**Number forms.** Digits are ASCII only. A plain number has no leading
`+`, no exponent (`1e3`), no `5.` or `.5` form and no digit grouping
(`1,000`). `-0` and `-0.0` are accepted.

**What 2.1.0 tightens in 2.0.0.**
- An integer literal now parses as an integer. In 2.0.0 `5` became the
  float `5.0`.
- A decimal literal is an exact `Decimal`, not a binary float.
- The number forms are stricter. `1e3`, `+5`, `5.`, `.5` and non-ASCII
  digits parsed in 2.0.0 and are now syntax errors. Write `1000`, `5`,
  `5.0` and `0.5`.
- `0` and `1` are integers, not booleans. A `boolean` policy needs `true`
  or `false`.
- `decimal`, `percentage`, `amount`, `date` and `instant` are new reserved
  type words. They are matched as whole words, so a user-defined type may
  begin with one (`integerCodes`, `dateWindows`).

**Validator rules.** Each message ends "(clause to be confirmed)".

| Rule | What it checks |
|---|---|
| `policy-value-type` | A value matches its policy's type keyword. An integer is accepted for `decimal`/`number`, an interval for `integer`/`decimal`/`number`. A user-defined (ID) type is not checked, unless (2.2.0) it names a declared options set: then each value is one of its options. |
| `calendar-date` | A date, or an instant's date part, is a real calendar date. |
| `instant-valid` | An instant's hour is at most 23, minute at most 59, seconds only `00`; its offset hours at most 23 and minutes at most 59; `-00:00` is refused. |
| `range-ends` | A range's ends are of one kind (number, percentage, amount, duration, date or instant), amounts are in one currency, and the low end is not above the high end. An end already reported by `calendar-date` or `instant-valid` is not reported again. |
| `currency-code` | An amount's code is three upper-case letters A–Z (the ISO 4217 form; membership in the code list is not checked). A code that abbreviates a duration unit (`5 min`, `5 hrs`) is told how to write the duration. |
| `option-duplicate` (2.2.0) | An options set lists each option once. |
| `option-set-name` (2.2.0) | An options set is not named like a policy type keyword. |

**Runtime.** `WorldState.policy_values` holds each top-level Policy's value
as plain text, `(name, text)` pairs sorted by name (decimals never in
exponent form). It is seeded read-only by `initial_state(spec)`,
`Runtime.build_from_spec`, `Runtime.build_from_federation` and the API's
scenario builders. `state.policy_value(name)` reads one value.

Shared examples, one valid file and one invalid file per rule, are in
`tests/examples/typed_values/`.

---

## Deadlines (2.1.0)

A burden's `deadline` is a string or, from 2.2.0, the name of a duration
policy (below). A string is read in one of two ways, on two different
clocks.

**A duration from activation.** `deadline: "21 days"` is one duration
counted from the burden's activation: the first firing of its
`triggered_by` event, an `activate` effect (which acts on pending instances
only), or else the grant. It is
measured on the engine's step clock, `WorldState.tick`, where one step is
one minute (units: second, rounded up to a whole minute, minute, hour,
day, week, month (30 days), year (365 days); "working" or "business" days
count as 7/5 of a day and business hours as 168/40 of an hour, so "5
working days" and "40 business hours" are both 7 days). For "N days after
event E", write a burden with `state: pending`, `triggered_by: E` and
`deadline: "N days"`. `check_live_violations()` violates an eventual burden
when the tick minus its activation tick reaches the duration. This is
unchanged from v2.0.0.

**A duration policy (2.2.0).** The deadline may name a Policy of type
duration instead of quoting the duration (source standard to be
confirmed):

```
policy NoticePeriod : duration { initial_value: 24 hours }

burden notice {
    for_action: "giveNotice"
    state: active
    deadline: NoticePeriod
}
```

- The deadline is the policy's declared `initial_value`, read-only, and
  is then counted exactly as the same duration written as a literal
  (`deadline: "24 hours"`). Top-level and role-scoped tokens.
- One resolver, `el_engine.deadline_text()`, gives every reader the
  deadline text: the engine, both verifier builders and the validator's
  deadline warnings. `TokenInstance.deadline` holds the resolved text
  (`"24 hours"`).
- Violation lines name the policy: `violated 'notice' held by 'Supplier'
  (elapsed 1440 >= deadline 1440 steps) (policy NoticePeriod = 24 hours)`,
  and the same suffix on a declared violation.
- A policy of another type, or with a negative value (`-5 days`), gives
  no measurable deadline and is the error `deadline-policy-type`
  (`deadline NoticePeriod is a policy of type 'date'; it must be of type
  duration`). An undeclared name is a reference error at parse time.
- The verifier reads the same declared value from the specification,
  never `WorldState.policy_values` (`docs/ENGINE_VERIFIER_PARITY.md`, rows
  R10 and R19). A standing duty takes no deadline (`standing-fields`).

**A date.** A deadline that is a date alone, `"by 2026-11-30"`, or a date
and time with a UTC offset, `"2026-11-30T17:00+10:00"` or
`"2026-11-30T07:00Z"`, is a fixed moment. It is written in the notation of
the 2.1.0 Date and Instant policy values (ISO 8601 extended format; `T` and
`Z` in upper case; seconds only `:00`). A date alone is due at 00:00 on the
next day in the clock's offset, so the whole day counts; a date and time is
due at that moment. It does not depend on activation.

A date deadline is judged only against a wall-clock time the caller
supplies, `as_at`, never against the tick, and only with a clock:

```python
from datetime import datetime, timedelta, timezone
from el_engine import DeadlineClock
from el_runtime import Runtime

rt = Runtime.build_from_spec(spec, clock=DeadlineClock(utc_offset=timezone(timedelta(hours=10))))
rt.check_live_violations(as_at=datetime(2026, 12, 1, 0, 0, tzinfo=timezone(timedelta(hours=10))))
```

- `DeadlineClock(utc_offset=..., epoch=None)` is keyword-only. The offset is
  one fixed UTC offset for the run. `epoch` (the wall-clock time of tick 0)
  is optional and not yet used.
- An eventual date burden is violated when `as_at` is at or after its due
  moment. The effect reads `violated 'X' held by 'H' (due <iso>; as_at
  <iso>; activated at tick N)`.
- Without a clock, without an `as_at`, or for a date that is not measured,
  it is **not judged**. The effects gain `not judged 'X' held by 'H':
  <reason>` (`date deadline, no clock`, `date deadline, no as_at`, `a date
  with other numbers is not measured`, `date not in the 2.1.0 notation`,
  `invalid date`). A burden not judged is never violated and never
  reported as met. `el_engine.not_judged_date_burdens()` returns the same
  list as data.
- A date burden is never violated by episode conclusion.
- `as_at` must carry a UTC offset (a naive value raises `ValueError`). It may
  not go backwards within one runtime: an earlier `as_at` than the last one
  accepted raises `ValueError` and nothing is ledgered; an equal one is
  accepted.
- Text containing a date is never read as a duration.

**Warnings.** Burdens only, top-level and role-scoped:

| Warning | When |
|---|---|
| `[W-deadline-date-not-measured]` | The deadline contains a date that is never judged: a date with other numbers or a second date, or a date not in the 2.1.0 notation (`"2026-11-30 17:00"`, `"2026-11-30T17:00"` without an offset). |
| `[W-deadline-date-invalid]` | A date in the 2.1.0 notation is not a valid date or time, with the reason: not a calendar date, not a time of day, not a whole minute, not a UTC offset. |
| `[W-deadline-several-durations]` | More than one duration (`"2 weeks and 3 days"`): only the first is measured, so the burden is violated earlier than stated. |

`[W-24]` no longer warns on an eventual burden whose deadline is a measured
date, and `[W-25]` no longer warns on any deadline containing a date.
`[W-19]` still warns on a strict burden with a date deadline: strict date
burdens are not judged in 2.1.0.

**API.** `POST /check-violations?as_at=<ISO 8601 with offset>` passes
`as_at` to the sweep. In a query string `+` must be sent as `%2B`
(`as_at=2026-12-01T00:00%2B10:00`); an unencoded `+` arrives as a space and
is refused. A trailing `Z` is accepted. 422 for a value that cannot be
parsed, has no offset, or is earlier than the last accepted one (nothing is
ledgered). The response adds `as_at` (echoed, or null) and `not_judged:
[{token, holder, reason}]`, which also lists a date-form permit that cannot
be judged, for example for lack of a clock. Each scenario's clock is in
`el_api._SCENARIO_CLOCK`. No shipped scenario has a clock, and no burden
in a shipped scenario has a date deadline (one permit in
`scenarios/fhir/generated_governance.el` has `deadline: "by 2026-05-20"`).
A permit is judged at the sweep: a duration limit by ticks from its first
activation, a date limit only with a clock and an `as_at`. No shipped
scenario supplies a clock, so the one published date-form permit is not
judged.

**Verifier.** The verifier does not model date deadlines
(`docs/ENGINE_VERIFIER_PARITY.md`, rows R5 to R7): it never proves anything
about a date deadline, and an eventual date burden is never reported
compelled while it is pending.

---

## Comparisons (2.1.0)

An action's precondition may compare a value the caller reports on the act
with a limit. The DSL compares typed values; it does not compute: there is
no arithmetic and no expression ("10% of a policy" cannot be written).

**Syntax.**

```
policy MinimumCover : amount { initial_value: 20000000 AUD }

action assess {
    actor: assessorRole
    precondition: "insurance cover" >= MinimumCover
    precondition: "subcontract share" <= 10%
}
```

- `precondition: "<fact>" <op> <limit>`. The fact is the key of a value the
  caller reports with the act; a plain `precondition: "<fact>"` is read as
  before.
- Operators: `>=`, `<=`, `>`, `<`, and from 2.2.0 `==`, `!=` (source
  standard to be confirmed). `==` and `!=` are exact equality of the
  values, not of the text: `"2.0" == 2` and `"20000000.00 AUD" ==
  20000000 AUD` hold, and `"10.00%" != 10%` fails. An amount in another
  currency is not established, as for the other operators.
- The limit is a number (`5`, `2.5`), a percentage (`10%`), an amount
  (`20000000 AUD`, written without digit grouping), or a Policy of type
  integer, decimal, number, percentage or amount, at its value (its
  `initial_value`; policy values are read-only).
- From 2.2.0 the limit may also be a date (`2027-06-30`), an instant
  (`2027-06-30T17:00+10:00`, `2027-06-30T07:00Z`) or a duration (`24
  hours`, `60 days`), or a Policy of type date, instant or duration.
  Dates compare by calendar day; instants by moment (`17:00+10:00` equals
  `07:00Z`); durations in minutes, through the deadline unit table (a
  30-day month, a 365-day year), so `1 day <= 24 hours` holds and `1
  month <= 24 hours` fails. A duration limit is a whole number and a unit,
  never signed (`+60 days` and `-60 days` are syntax errors in a
  comparison; a policy's duration value still accepts `+5 days`, as in
  2.1.0). `60 sec` is not a duration (sec is not a unit): it reads as an
  amount and is refused by `comparison-type`.
- From 2.2.0 the limit may also be a Policy of an options type (see
  "Typed policy values", options sets), with `==` and `!=` only. The
  reported text must be one of the options, exactly; it equals the limit
  when it is the policy's option. An ordering operator (`>=`, `<=`, `>`,
  `<`) is refused by `comparison-type` and, if judged, not established:
  options have no order.

```
options ApprovalStates [pending, approved, rejected]
policy RequiredState : ApprovalStates { initial_value: approved }

action release {
    actor: clerkRole
    precondition: "approval" == RequiredState
}
```

With `{"approval": "pending"}` the act is refused: `precondition not
satisfied: 'approval' pending == approved (RequiredState)`. With
`{"approval": "maybe"}`: `precondition not established: 'approval'
reported maybe: not one of the options [pending, approved, rejected]`.

```
policy NoticePeriod : duration { initial_value: 24 hours }

action renew {
    actor: assessorRole
    precondition: "certificate expiry" >= 2027-06-30
    precondition: "notified at" <= 2027-06-30T17:00+10:00
    precondition: "notice given within" <= NoticePeriod
}
```

With `{"certificate expiry": "2027-07-01", "notified at":
"2027-06-30T07:00Z", "notice given within": "25 hours"}` the act is
refused: `precondition not satisfied: 'notice given within' 25 hours <= 24
hours (NoticePeriod)`. A date reported where an instant is the limit, or
the reverse, is not established (`reported 2027-07-01T09:00+10:00: not a
date value`).
- Only on actions. Step preconditions are not enforced by any engine path,
  so a comparison in a step is the error `comparison-in-step`.

```
action countersign {
    actor: assessorRole
    precondition: "approvals" == 2
    precondition: "insurance cover" != MinimumCover
}
```

With `{"approvals": "3", ...}` the act is refused with `precondition not
satisfied: 'approvals' 3 == 2`; with `{"approvals": "2", "insurance
cover": "25000000.00 AUD"}` both hold.

**The reported value.** The caller passes it in the act's facts, as text,
in the notation of the 2.1.0 values (source standard to be confirmed):

| Limit | Reported text | Example |
|---|---|---|
| number | `-?digits` or `-?digits.digits`, ASCII | `"25000000"`, `"5.50"` |
| percentage | the number then `%`, no space | `"8.5%"` |
| amount | the number, one space, three upper-case letters | `"25000000.00 AUD"` |
| date (2.2.0) | `YYYY-MM-DD`, a calendar date | `"2027-06-30"` |
| instant (2.2.0) | the 2.1.0 Instant notation, with a UTC offset | `"2027-06-30T17:00+10:00"`, `"2027-06-30T07:00Z"` |
| duration (2.2.0) | a whole number, one space, a unit (minute to year, singular or plural) | `"24 hours"`, `"1440 minutes"` |
| an options type (2.2.0) | one of the options, exactly | `"approved"` |

At most 100 characters. A number limit accepts a decimal report
(`"5.50" >= 5`). Amounts are compared only within one currency, never
converted.

**Outcomes.** A comparison that holds lets the act proceed. Otherwise the
act is refused (outcome `blocked`), never violated:

| Situation | Refusal reason |
|---|---|
| The comparison fails | `precondition not satisfied: 'insurance cover' 15000000 AUD >= 20000000 AUD (MinimumCover)` |
| The fact is missing, null or `"unknown"` | `precondition not established: 'insurance cover' not reported` |
| The fact is not text | `precondition not established: 'insurance cover' reported a value of type int, not text; send text, e.g. "25000000.00 AUD"` |
| Wrong kind or notation | `precondition not established: 'insurance cover' reported 25000000: not an amount value` |
| Another currency | `precondition not established: 'insurance cover' reported 25000000 NZD: currency NZD, not AUD; amounts are compared only within one currency` |
| Not one of the options (2.2.0) | `precondition not established: 'approval' reported maybe: not one of the options [pending, approved, rejected]` |
| An ordering operator with an options limit (2.2.0) | `precondition not established: 'approval': limit approved (RequiredState) is an option; options are compared with == and != only` |

A false precondition is reported before one not established, each in
declared order. `advance()` and `declare_violation()` share the check.

**The ledger line.** When the act is applied, each comparison that held
adds a line to the record's effects, before the other effects:
`precondition satisfied: 'insurance cover' 25000000.00 AUD >= 20000000 AUD (MinimumCover)`.
Plain preconditions add none.

**The JSON-number trap.** Through the API, facts are JSON. Send the value as
a string: `{"insurance cover": "25000000.00 AUD"}`. A JSON number
(`25000000`) is refused as not established, never read, because a JSON
number can be a binary float.

**Adapter pattern for a share of the contract value.** The DSL never
computes a share. The adapter that knows the subcontract value and the
contract value computes it and reports the result as a percentage, for
example `{"subcontract share": "8.5%"}`; the precondition compares it with
`10%` or with a percentage policy. The adapter, not the DSL, is
responsible for the computation and its rounding.

**Plain preconditions.** Unchanged from v2.0.0: a plain precondition holds
when its fact is truthy in Python, so the strings `"false"`, `"no"` and
`"0"` pass, and `False`, `0` and `""` do not. Send real booleans.

**Validator.** Errors: `comparison-type` (the limit is a number,
percentage, amount, date, instant or duration, an amount code in ISO 4217
form, or a policy of a comparable type; `"x" <= 60 sec` is refused, with
"a duration's unit is minute, hour, day, week, month or year"; from 2.2.0
`"x" <= 60 day` is a duration; from 2.2.0 a policy of an options type
with `==` or `!=`, and an ordering operator against one is refused),
`calendar-date` and `instant-valid` (from
2.2.0 also on a comparison's date or instant limit), `fact-key-clash` (one fact
read two ways), `comparison-in-step`, `envelope-currency` (an amount
initial value with envelope amounts in another currency) and
`envelope-membership` (the initial value inside every envelope rule). The
warning `[W-strict-precondition]` flags a strict burden whose discharging
action has a precondition, plain or a comparison.

**Verifier.** The verifier assumes every precondition holds
(`docs/ENGINE_VERIFIER_PARITY.md`, R11). For a strict burden whose
discharging action has a precondition, `GET /obligations/{token}/status`
may report `compelled: true` while the engine refuses the discharge (unlike
a strict burden gated on a timed permit, or on a permit a violation
response suspends or expires, where `compelled` is withheld, a
precondition keeps `compelled` true; parity row R11); its
field `assumes_preconditions` lists the assumed preconditions as
`<action>: <precondition>`.

---

## Standing duties (2.1.0)

A standing duty is a burden kept for a term: for example, "the supplier
keeps insurance cover of at least 20000000 AUD for the life of the
contract". It is judged against values the caller reports; the DSL
compares, it does not compute.

**Syntax.** `standing` and `keeps` (a comparison, see "Comparisons
(2.1.0)") come first in the burden's body, optionally followed by
`ends_at` and `ended_by`:

```
enterprise specification CoverForTheTermOk

policy MinimumCover : amount { initial_value: 20000000 AUD }
policy MaximumShare : percentage { initial_value: 10% }
policy ContractEnd : instant { initial_value: 2027-06-30T17:00+10:00 }

party Supplier {
    holds keepCover
    holds keepShare
}

burden keepCover {
    standing
    keeps: "insurance cover" >= MinimumCover
    ends_at: ContractEnd
    ended_by: contractTerminated
    state: pending
    triggered_by: contractSigned
}

burden keepShare {
    standing
    keeps: "subcontract share" <= MaximumShare
    ends_at: ContractEnd
    ended_by: contractTerminated
    state: pending
    triggered_by: contractSigned
}

community Contract {
    objective: "the supplier keeps cover and limits subcontracting for the term"
    event contractSigned
    event contractTerminated
    Supplier fills supplierRole
    role supplierRole {
        action sign { actor: supplierRole emits: contractSigned }
        action terminate { actor: supplierRole emits: contractTerminated }
    }
}
```

(This is `tests/examples/standing/ok_cover_for_the_term.el`; it parses and
validates with no error.)

**The term.** It starts at the duty's activation: its grant, or the first
firing of `triggered_by`. It ends at `ends_at` (a date or instant, or a
date or instant Policy shared by several duties) or when the `ended_by`
event fires, whichever comes first.

- A date alone ends at the end of that day in the clock's offset; an
  instant at that moment. A term end by date is judged only with a clock
  (`DeadlineClock`, see "Deadlines (2.1.0)") and an `as_at`.
- An `ended_by` event ends the term when it fires: an action that emits it,
  or `fire_event()`.
- An `ended_by` event that fires while the duty is still pending is not
  remembered: a duty that starts later is never ended by it.

**Judged only at a check.** `keeps` is judged when the caller runs a
check, with the time (`as_at`) and the facts the adapter reports:

```python
from datetime import datetime, timedelta, timezone
from el_engine import DeadlineClock
from el_runtime import Runtime

rt = Runtime.build_from_spec(spec, clock=DeadlineClock(utc_offset=timezone(timedelta(hours=10))))
rt.fire_event("contractSigned")
record = rt.check_live_violations(
    as_at=datetime(2027, 1, 15, 9, 0, tzinfo=timezone(timedelta(hours=10))),
    facts={"insurance cover": "25000000.00 AUD", "subcontract share": "8.5%"},
)
```

Through the API: `POST /check-violations?as_at=2027-01-15T09:00%2B10:00`
with the body `{"facts": {"insurance cover": "25000000.00 AUD",
"subcontract share": "8.5%"}}`. The response lists each duty under
`standing` as `{token, holder, verdict, text}`.

**Verdicts.**

| Verdict | When | Effect |
|---|---|---|
| kept | the reported value satisfies the comparison | none; the ledger line `kept '<duty>' held by '<holder>': <comparison> at as_at <time>` |
| breached | the reported value fails the comparison | the duty is violated: once, and final (a later good report does not undo it) |
| met | `as_at` is at or after `ends_at`, or `ended_by` has fired | the duty is discharged; `keeps` is not judged at or after the end |
| not judged | nothing reported, not text, wrong kind, another currency, no `as_at`, or a term end that cannot be judged (no clock) | no change; a duty is never "kept" without a value that holds |

Kept means kept at the moments checked: a lapse between two checks is not
seen, and nothing runs a check on its own.

**Nothing else ends it.** A standing duty is not discharged by an action,
a `destroy` effect, an event other than its `ended_by`, or
`discharge_burden()` (refused); a declaration of its breach is refused; no
deadline or episode conclusion violates it.

**Rules.**
- `standing-fields` (error): a standing duty is an eventual burden, active
  or pending, with no `deadline`, `discharged_by` or `for_action`. It cannot
  be strict: a strict burden blocks the clock while it can be acted on,
  and the verifier would report it compelled by a discharge the engine
  never makes.
- `standing-in-group` (error), `term-end-type` (error); `comparison-type`
  and `fact-key-clash` also read `keeps`.
- `[W-standing-no-end]`: neither `ends_at` nor `ended_by`, so it is never
  met.
- `[W-standing-shared-fact]`: the facts of one check are global, one value
  per key, so standing duties of different holders that read the same fact
  key are all judged by one report. Use one fact key per holder.
- `[W-standing-not-modelled]`: on every standing duty (see Verifier).

**Verifier.** The verifier does not model standing duties: it treats one
as an ordinary obligation that its holder could discharge at any step, and
has no breach or term-end step (`docs/ENGINE_VERIFIER_PARITY.md`, R13 to
R18). The toolchain withholds its claims about them:
- `GET /obligations/{token}/status` answers `status: "standing duty: not
  modelled"`, `standing: true`, `compelled: null`, `detectable: null`, and
  no path;
- `GET /kripke/witness` refuses (422) `discharged:<duty>`, `violated:<duty>`
  and `all_discharged` while the model tracks a standing duty;
- the recommended action (its route, and the one execute-action returns)
  never proposes discharging a standing duty, and its Q-values are computed
  on the model without those discharge edges (2.1.0-23). When the only
  other edge is the tick, the recommendation is `tick`.

The status route also answers `compelled: null` for a strict burden gated
on a permit with a time limit, or on a permit a violation response
suspends or expires; see "Permit time limits (2.5.0)" and "Violation
responses that suspend or expire a permit (2.5.0)". Every case is listed in
"When the status route gives no answer".

Other routes are unaffected: the objective score and reachability read
satisfaction groups, which never contain a standing duty; available
actions list obligations by their `for_action`, which a standing duty
cannot have. The `updated_world`/`current_world` maps still show a
standing duty's state in the model (PENDING while active).

**The two rules, with an adapter.**
- Cover at least 20000000 AUD: `keeps: "insurance cover" >=
  MinimumCover`. The adapter reports the current cover as text, for
  example `"25000000.00 AUD"`.
- Exposure at most 10% of contract value: `keeps: "subcontract share" <=
  10%` (or a percentage policy). The adapter computes the share from the
  subcontract and contract values and reports it, for example `"8.5%"`; the
  DSL never computes it.

Send each value as text: a JSON number is not established, and the reason
says to send text (`e.g. "25000000.00 AUD"`).

**Adapter checklist.**
- Send every value as text in the exact notation: `"25000000.00 AUD"`,
  `"8.5%"`. Any other form (`"8.5"`, `"0.085"`, `"10 %"`, `"25000000"`
  with no currency) is not established in a precondition and "not judged"
  in a standing duty, never a breach.
- Before passing an act on, run a check under a clock with the current
  time as `as_at`: an act carries no time, so a late act made before the
  next check counts as on time.
- Treat the first breach as final and keep it: later checks do not report
  it again.
- Fire a term-ending event only after the duty is active: one that fires
  earlier is forgotten.
- Compute shares in the adapter and send them as percentages; the DSL
  compares, it does not compute.

**Not supported.** A term given as a duration; declaring a breach; ending a
term by community conclusion; currency conversion; arithmetic; proof of
where a reported value came from.

---

## Token events in the ledger (2.3.0)

Each `TransitionRecord` lists, in `token_events`, every change its act made
to a token instance, as `TokenEvent` records. The effect lines, reasons,
outcomes and token states are unchanged; the events describe them in data.

**A `TokenEvent`** has:

| field | meaning |
|---|---|
| `event` | `granted` (a new instance), `removed` (the instance left its holder: a transfer or a delegation reassignment, followed by a `granted` for the new holder), or the new state (`active`, `pending`, `discharged`, `violated`, `superseded`, `lifted`, `lapsed`, `expired` (the sweep writes it for a permit whose time limit is up, and a response's `expires:` for the permit it names), ...) |
| `token_name`, `token_kind`, `holder`, `granted_at_tick` | the instance |
| `from_state`, `to_state` | the state before and after (`None` before a grant, after a removal) |
| `tick` | the record's tick |
| `by` | the record's actor: the performer, the authority, the declarer, the `fire_event()` source, `system` for sweeps and responses, `model` for the build record |
| `cause`, `cause_ref` | why, and the name it refers to (below) |

**Causes.** The `cause` says why the instance changed, and `cause_ref`
names what it refers to:

| cause | cause_ref | the change |
|---|---|---|
| `initial` | — | a grant in the build record |
| `action` | the action, or `claim:<token>` for a `claim()` | what `advance()` does by default: a create effect, a discharge by a destroy effect or by `for_action`, pend (active instances only), activate (pending instances only), transfer, clone, claim; and the burden a `claim()` makes active |
| `event` | the event | a discharge by `discharged_by`, an activation by `triggered_by`, a standing duty's term ended by `ended_by`; from an emitting action or `fire_event()` |
| `sibling` | the sibling discharged or claimed | a burden superseded in an `any_discharged` group, or lapsed when a sibling is claimed |
| `deadline` | — | a duration deadline elapsed (`check_live_violations()`), or a permit's time limit is up, in either form. A date-form burden uses `date_due`; a date-form permit uses `deadline` |
| `date_due` | — | a date deadline judged due |
| `episode_concluded` | — | a deadline with no magnitude, its episode concluded |
| `standing_breach` | — | a standing duty's keeps judged false |
| `term_end` | — | a standing duty's term ended by its date |
| `on_join` | the role | a token granted to an object an action's `effect fill` makes fill the role (2.4.0-3; see "Filling a role by an action") |
| `declaration` | the declaring action | `declare_violation()` |
| `revocation` | the Authorization | `revoke_authorization()`, or a response's revocation |
| `reinstatement` | the Authorization | `reinstate_authorization()` |
| `response` | the ViolationResponse | a burden a response grants, or a permit a response's `suspends:` or `expires:` moves |
| `delegation_revoked`, `delegation_reinstated` | the Delegation | `revoke_delegation()`, `reinstate_delegation()` |
| `discharge_call` | — | `discharge_burden()` |

When one act changes an instance twice, the event shows the final state and
the cause of the last change.

**The build record and `Runtime.history()`.** A `Runtime` records the
tokens it starts from in `Runtime.build_record`: `actor_name` `model`,
`action_name` `build`, outcome `ok`, at the starting tick, with one `granted`
event (by `model`, cause `initial`) per token, in its starting state (a
`pending` token is granted `pending`). It is made when the `Runtime` is
constructed, so it covers `build_from_spec()`, `build_from_federation()` and
a `Runtime(state, spec)` built from a granted state. It is not in the ledger:
the ledger records acts, and the hybrid verifier reads it unchanged.
`Runtime.history()` returns the build record, then the ledger, in order.

**Was a token in force? `Runtime.in_force_at(token_name, holder, tick)`.**
It answers whether `holder` held `token_name` active when an act at `tick`
was judged: `True` or `False`, or `None` when that is unknown.
`Runtime.token_states_at(token_name, holder, tick)` gives the states behind
the answer, one per instance the holder had, by grant tick (`()` if none).
Both read only the token events of `history()`, never the effect text.

- **Ticks, not wall-clock time.** `tick` is the engine's tick
  (`WorldState.tick`; a record's `tick` is the tick its act was judged
  at). The state at `tick` is the build record's grants followed by the
  events of every record with a lower tick: every act that changes a token
  advances the tick, so an act and its events never share a tick with a
  later act. A date or `as_at` is not a tick; to ask about a wall-clock
  moment, find the record judged at it first.
- **In force** means `active`, for an embargo or a burden; for a permit,
  active and not past a duration limit (read from the holder's current
  instance; unknown when there is no current instance and the limit is a
  measurable duration); a date limit counts only once the sweep writes
  `expired`. `token_states_at()` stays the raw fold of states. A
  holder with several instances is in force if any of them is.
- **Never held**, with a complete history: `False` (and `()`).
- **`None` when the history is missing or does not reproduce the current
  state:** a `tick` before the build record's tick or after the current
  tick; or, for that token and holder, folding every event of `history()`
  does not give the holder's current instances, because something changed
  them outside the runtime's methods (for example `grant_token()` on its
  state, or `revoke_delegation()`, which the runtime does not wrap). The
  check is per token and holder: other tokens are still answered.
- The history is in memory only, for the life of the `Runtime`.

**Which token refused an act? `blocked_by`.** A blocked record names, in
`blocked_by`, the token that refused the act, as a `TokenRef` (`token_name`,
`token_kind`, `holder`, `state`, `granted_at_tick`). The `reason` text is
unchanged.

- **Step 5, an embargo:** the active embargo instance held by the actor
  that covers the action.
- **Step 6, a permit:** the required permit the actor does not hold
  active: the actor's latest instance of it (for example `superseded` after
  a revocation), or, if the actor never held it, `state` and
  `granted_at_tick` `None`. Or the actor holds it active past a duration
  limit; the reason says the time has elapsed and the state stays active
  (only the sweep writes `expired`). A date limit is not checked at use.
- **`declare_violation()`:** the same, for its embargo and permit checks,
  for the refusal it reports (the first candidate declaring action's).
- **Every other refusal leaves it `None`:** enrolment, role, a declaration
  made through `advance()`, the strict guard (Step 3.5, refused because of
  burdens), preconditions, and `declare_violation()`'s other refusals (not
  overdue, the holder declaring, no active instance).
- **Step 6 applies only to declared actions.** The permit check reads the
  Action's `requires_permit`, so an action no role declares (a bare
  `for_action` string) needs no permit and its refusal never names one
  (see `docs/CONCEPTS_INDEX.md`, "Step 6's permit check applies only to
  declared actions").
- The refused record's tick is the tick it was judged at, so
  `in_force_at(ref.token_name, ref.holder, record.tick)` agrees with it:
  `True` for the embargo, `False` for the permit.

**Completeness.** The events are found by comparing the token instances
before and after the act, so every change made by an engine function is
listed, whatever made it. A change made outside the engine functions (for
example `grant_token()` on a runtime's state) is not.

**Known limit: the instance is inferred.** A `TokenInstance` has no id. An
instance is identified by token name, kind, holder and `granted_at_tick`;
two instances with the same four values (a token cloned to a holder who
already holds it from the same tick) are matched in list order.

**Open findings now visible in the events.** A revocation supersedes every
instance of the Authorization's permit that is not expired, whoever holds it, and a
reinstatement lifts every instance of its embargo (see
`docs/CONCEPTS_INDEX.md`, "Revocation supersedes a permit by name for every
holder"). The events record this as it happens: a revocation lists a
`superseded` event for each holder whose instance is not expired, including holders the
Authorization does not name.

A response's revocation of an embargo that is already active produces no
event, although its effect line still says "activated embargo" (in both
terms-of-engagement scenarios, `outsideScopeEmbargo` is active from the
start). The text is unchanged; low priority.

---

## Violation records (2.3.0)

A permit or an embargo can be violated (ISO/IEC 15414:2015 §6.3.8
violation; §7.8.6 behaviour violations; §7.8.7 deontic token rules). Such
a violation is recorded as an **event** in the ledger, a `ViolationRecord`;
no token changes state. A burden's violation is unchanged: its token
becomes `violated`, by its deadline or by `declare_violation()`. Logged as
2.3.0-1 to 2.3.0-5, 2.3.0-7 and 2.3.0-8 in
`docs/el_grammar_amendments.md`; parity rows R22 to R25.

**Three kinds** (Annex B.1.6.3, B.1.7.4, B.1.7.5 give examples):

| kind | the rule | the violator | `rule_holder` |
|---|---|---|---|
| `embargo` | the embargo | its holder, who performed an action it covers | the violator |
| `permit` (denial of permission) | the permit | a third party, who prevented the holder's permitted action | the permit's holder |
| `permit_requirement` (acting without the permit) | the requirement, named by the permit type | the actor, who performed an action that requires a permit it did not hold | `None` |

**A `ViolationRecord`** has `rule`, `kind` (`burden`, `permit`, `embargo`,
`permit_requirement`; no `burden` record is made yet), `violator` (an
enterprise object, never a role), `behaviour` (the action concerned),
`declared_by`, `occurred_at`, `declared_at`, `source` (`declared`, or
`refused_attempt`, below), `rule_holder` and
`warnings`. The declaring act's record carries it in
`violation_records`, with outcome `violation` and the rule in
`violations`; `WorldState.violation_records` holds every record so far
(the same objects).

**Not stored, derived when read.** The violator's principals: from the
delegation chain (`principal_of`, `delegated_from`, as
`fire_violation_responses()` builds the violator chain). The rule's
authority: from the token events of `Runtime.history()` (the `by` and
`cause` of the grant of the violated token).

**Declaring one.** `Runtime.declare_breach(token, kind, violator,
behaviour, declarer, occurred_at, rule_holder=None, facts=None)`, over
the pure `el_engine.declare_breach(...)`. The declaration is an Action
with `declares_violation_of <token>` and `requires_permit` (V-NEW-24); one
such Action serves both permit kinds, and the caller names the kind. The
declarer must pass, for one such Action, the checks a burden's
declaration applies: enrolled, fills a role declaring it, its
preconditions on `facts`, no active embargo covering it, every required
permit held. Then, in order:

- the declarer is not the violator;
- the violator is an enterprise object (or an enrolled actor), not a role;
- `behaviour` is an action declared in a role;
- embargo: the embargo covers `behaviour` (the engine's Step 5 coverage)
  and the violator held it in force at `occurred_at`;
- permit: `rule_holder` is named and is not the violator, the permit
  covers `behaviour` (the action requires it, or it is the permit's
  `for_action`), the holder held it in force at `occurred_at`, and no
  embargo covering `behaviour` was in force on the holder then
  (justified prevention, below);
- permit requirement: `behaviour` requires the permit, and the violator
  did not hold it in force at `occurred_at`;
- the occurrence is not already declared (a refused attempt of it does not
  count, below).

A refusal is a blocked record with a reason; the texts are listed in
2.3.0-2 and 2.3.0-3. Programming errors raise: an undeclared token
(`KeyError`), kind `burden` (use `declare_violation()`), an unknown kind,
or a token of another kind (`ValueError`).

**Justified prevention.** Annex B.1.7.4: preventing an action under an
embargo is not a violation of the permission. A denial of permission is
refused when an embargo covering the prevented action was in force *held
by the permit's holder* at `occurred_at`; the reason names the embargo:
`preventing 'B' at step N was justified by embargo 'E' held by 'H': not a
violation of permit 'P'`. That the embargo must be held by the permit's
holder is our reading of B.1.7.4; an embargo held by anyone else
justifies nothing.

**Was the token in force then?** The engine stays pure: the caller passes
the answers as `in_force`. `breach_history_queries()` lists the (token,
holder) pairs from the specification, and `Runtime.declare_breach()`
answers each with `in_force_at(token, holder, occurred_at)` (see "Token
events in the ledger"). When the answer is unknown (`None`: the history
does not reproduce the state, or a direct engine call without `in_force`),
the declaration is accepted with a warning, on the record's `warnings`
and as an effect line: `history unknown: could not establish whether 'H'
held <embargo|permit> 'T' at step N; accepted on the declaration`, with
` (an embargo would justify the prevention)` added for a justifying
embargo.

**Identity.** An occurrence (`ViolationRecord.occurrence`) is (rule,
violator, behaviour, occurred_at); a record's identity
(`ViolationRecord.identity`, 2.3.0-7) is the occurrence and its source.
Declaring an occurrence again is refused: `already recorded: violation
of 'T' by 'X' in 'B' at step N, declared at step D by 'Y'`. Declaring an
occurrence already recorded as a refused attempt is accepted, as a
second record (source `declared`), with the effect line `confirms the
refused attempt recorded at step N`. A different `occurred_at` is a new
record; one behaviour breaking two rules (an embargo and a missing
permit) gives two records.

**Refused attempts** (2.3.0-8). The standard does not say that a refused
attempt is a violation. Recording one is a design extension that follows
the definition of violation (§6.3.8): the act attempted is one the rule
forbids (an embargo) or does not permit (a permit requirement), even
though the engine prevented it. When `Runtime.advance()` refuses an act
at Step 5 (an active embargo the actor holds covers the action) or Step 6
(a required permit not held), it also records a `ViolationRecord`:
`rule` the blocking token (`blocked_by`), `kind` `embargo` or
`permit_requirement`, `violator` the actor, `behaviour` the action,
`occurred_at` = `declared_at` = the current tick, `declared_by` `system`,
`source` `refused_attempt`, `rule_holder` the actor for an embargo and
`None` for a requirement. The outcome stays `blocked`, with the same
reason and `blocked_by`; tokens and tick are unchanged. One effect line:
`recorded refused attempt: violation of embargo 'E' by 'X' in 'B' at step
N` (`permit requirement 'P'` for Step 6). A blocked act does not advance
the tick, so a repeat at the same step has the same identity: no second
record, and the line `refused attempt already recorded: ...`.

- The engine records only when asked: `el_engine.advance(...,
  record_refused_attempts=True)`; the keyword is off by default, and only
  `Runtime.advance()` (and so `POST /actors/{actor}/execute-action`) sets
  it. A dry run or any other hypothetical call to `advance()` records
  nothing and returns the same state object.
- Only Steps 5 and 6 record. A refusal before them (not enrolled, role,
  declaration Action, strict-mode freeze, preconditions) is not recorded,
  even when an embargo would also have refused the act.
- A declarer's refusal in `declare_violation()` or `declare_breach()`
  records no attempt: those are refused declarations, not the violator's
  attempts. `claim()` and `decline()` perform nothing, so Steps 5 and 6 do
  not apply to them; an attempt is recorded when a claimed burden's action
  is refused at its performance.
- Step 6 applies only to a declared action (open finding in
  `docs/CONCEPTS_INDEX.md`): an undeclared action is never refused for a
  missing permit, so no requirement attempt is recorded for it.

**Ticks.** `occurred_at` and `declared_at` are ticks, and `occurred_at`
may not be after the current tick. Mapping a wall-clock time to the tick
of an occurrence is a later item. A declaration changes no token and
**does not advance the tick**: it is not refused by a strict burden's
freeze (Step 3.5) and lets no time pass. It fires no response.

**Responses.** A ViolationResponse whose `on_violation_of` names a permit
or embargo fires once per record naming it, in `fire_violation_responses()`
(§7.8.6 NOTE 2: a rule may prescribe actions on certain types of
violations; failing them is itself a violation). Records with source
`declared` fire it; with `also_on_refused_attempts: true` in the response,
`refused_attempt` records too. The marker in `WorldState.responded` is
(response, rule, violator, behaviour, occurred_at), the record's
occurrence without its source, so a response fires **once per
occurrence**, not once per record: a flagged response fires on the
refused attempt and not again when the occurrence is declared; an
unflagged one fires on the declaration. This is a deliberate choice
(2.3.0-7). The effects are a
burden response's (grant, escalation line, `revokes`, `suspends`,
`expires`, terminate on the violator chain), with the record's violator; the line reads `fired 'R'
(kind) on violation of embargo 'E' by 'X' in 'B' at step N`. A response
on a permit fires on a denial and on a missing requirement alike.

**Validator.** V-NEW-24 accepts a permit or embargo target (a burden must
still be strict; the Action must still require a permit). Warnings:
`[W-breach-response-duty]` (a response to a permit or embargo that
creates no burden and has no `revokes:`, `suspends:` or `expires:` line;
terminate exempt),
`[W-refused-attempts-burden]` (the flag on a response to a burden),
`[W-breach-undeclarable]` (a declared permit or embargo that applies to no
declared action).

**Verifier.** Absent in both builders (R22 to R25): there is no permit or
embargo violation path and no blocked transition, so this is an
under-approximation, and no Kripke count or AF/EF verdict changes. A burden created by a response to a
permit or embargo stays WAITING in the static model and is not tracked by
the hybrid model until the engine grants it.

**Not yet.** No HTTP route declares one, and the API does not return
violation records (a blocked `execute-action` response shows the effect
line).

---

## Burdens the verifier does not model (2.4.0)

`[W-burden-not-modelled]` (2.4.0-1) warns on a burden the pre-execution
model has no obligation for, so the verifier gives no verdict on it. The
specification still validates; the warning goes to `result.warnings` and
`.ok` is unchanged.

**Roots.** A burden is modelled when one of these creates it for a holder
(the obligation descriptors of `el_engine._build_obligation_descriptors()`):
- a Commitment (`creates_burden`, held by its `by`);
- a ViolationResponse `creates_burden` (held by its `obligates`, or by the
  filler of its `creates_burden_for_role`); it waits until the violation;
- an Authorization `creates_burden_on_authority` (held by the authority);
- a Delegation `transfers_token_group` (each member held by the delegate).

A Delegation `transfers_burden` alone is not a root: it extends a chain
from another root. In this release `on_join R transfer B` is not a root
either, even when the role is filled.

**Message.** `[W-burden-not-modelled] Burden 'B' has no root: no Commitment
or other construct creates it for a holder, so the pre-execution model has
no obligation for it and the verifier gives no verdict on it. Add a
Commitment by the object accountable for it. (§7.8.7, §6.4.1, §7.10.3)`,
with at most one hint before the clauses, in this order:
- an object's `holds`: "Object 'O' holds it, so the runtime grants it and
  only a hybrid model sees it."
- an action's `effect create`: "Action 'A' creates it (effect create), so
  only a hybrid model sees it once it exists."
- a role's `holds`: "Role 'R' holds it, but the runtime never grants a
  role's holds; give the role's filler a Commitment."
- `on_join R transfer B` (2.4.0-4): "Role 'R' grants it on joining
  (on_join); the runtime grants it to whoever fills R, and only a hybrid
  model sees it.", followed by "Action 'A' fills R (effect fill)." when an
  action fills R (see "Filling a role by an action").

**Limits.**
- Standing duties are not read; `[W-standing-not-modelled]` covers them.
- Role-body inline burdens are not read (the descriptors never index
  them).
- A burden only an `effect create` produces is flagged: the static model
  has no instance of it and never offers the creating act; only a hybrid
  model sees it once it exists. If that is intended, the warning is a
  known limit, not an error.
- A ViolationResponse whose `creates_burden_for_role` names an unfilled
  role gets `[W-29]`, and its burden gets this warning too.

---

## Filling a role by an action (2.4.0)

An action may make a named enterprise object fill a role when the action
is performed (2.4.0-2 to 2.4.0-5). Before, a role was filled only at build
time: by an `obj fills role` statement, or by the API builders.

**Syntax.** In an action body, one line per fill:

```
action awardToSupplierA {
    actor: buyerRole
    requires_permit awardPermit
    inhibited_by_embargo awardMadeEmbargo
    effect fill contractorRole with SupplierA
    effect activate awardMadeEmbargo
}
```

(from `scenarios/procurement_tender/`, its precondition left out)

`effect fill <Role> with <Object>`: the role and the object are
cross-references to a declared Role and EnterpriseObject. Action bodies
only, not Step or ConditionalAction bodies. The lines are kept in
`Action.role_fills`, in declared order, apart from `deontic_effects`.

**When it is applied.** The fill rides on `advance()`, so every earlier
step governs the whole act: enrolment and the role check (Step 2), the
strict guard (Step 3.5: while a strict burden is actionable, an act that
discharges nothing is refused), preconditions (Step 4), embargoes (Step 5)
and permits (Step 6). Then:

- **Step 6b, check only.** Each fill, in declared order, is judged against
  the current state, the specification's `fills` statements and the act's
  earlier fills. The first failure refuses the whole act. In order:
  1. the role is declared in exactly one Community or Federation, matched
     by name: `role 'R' is not declared in a community`, or `role 'R' is
     declared in more than one community ('C1', 'C2')`;
  2. the same object already fills the role: `'X' already fills role 'R'`;
  3. another object fills it (a `fills` statement, a build-time enrolment
     or an earlier fill, including an earlier line of this act): `role 'R'
     is already filled by 'Y'`;
  4. `excludes_role`, both ways (§7.8.2 NOTE 5): `'X' fills 'S', which the
     assignment policy of 'R' excludes`, or `'X' fills 'S', whose
     assignment policy excludes 'R'`.

  A refusal leaves state and tick unchanged, with `blocked_by` None and no
  refused-attempt record (those stay for Steps 5 and 6).
- **Step 7, before 7a.** Each fill, in declared order, through
  `join_role()`: the object is enrolled in the role, and the role's
  `on_join` tokens are granted to it in their declared state (a pending
  token stays pending) at the act's tick. Step 7b's `create` and
  `transfer` and Step 7c's triggered activation see the new filler, so
  `effect create T to R` in the same act grants T to it.

**Record lines.** After any satisfied comparison lines, one line per fill
and one per on_join grant:

```
filled role 'contractorRole' with 'SupplierA'
on_join 'contractorRole': granted 'incidentNotificationBurden' to 'SupplierA'
on_join 'contractorRole': granted 'keepPublicLiability' to 'SupplierA'
```

**Token events.** Each on_join grant is a `granted` event with cause
`on_join` and `cause_ref` the role; `by` is the act's actor (see "Token
events in the ledger"). An on_join token activated by the same act's
emitted event (`triggered_by`) shows one `granted` event, in state
`active`, with cause `event`: the last change in an act sets the cause.
Role membership itself has no structured event; who filled a role at
which tick is read from the effect line.

**Claims and declines fill nothing.** Neither `claim()` nor `decline()`
runs the burden's `for_action`, so neither fills a role or emits an event.
A burden whose action fills a role fills it when the action is performed,
after the claim, and an event the action emits (an `ended_by` event of a
standing duty, for example) is emitted then. Performing a claimable
burden's action directly, with an accept Evaluation by its holder, is a
different act: `advance()` claims the burden and performs the action in one
step, so that act does fill and emit.

**Validator** (2.4.0-4):
- `[fill-one-filler]` (error): one action fills the same role more than
  once. (§7.8.2)
- `[W-fill-role-filled]`: an action fills a role that a `fills` statement
  already fills, so it is always refused. (§7.8.2, §7.6.3)
- `[W-fill-excluded-role]`: an action fills a role with an object that, by
  a `fills` statement, fills a role the assignment policy of either role
  excludes, so it is always refused. (§7.8.2 NOTE 5, §7.6.2)
- `[W-fill-not-modelled]`: once per role an action fills: the verifier
  does not model the fill. (§7.6.2 NOTE 2, §7.8.2)

`[W-27]`, `[W-28]` and `[W-29]` count an effect fill as a possible filler
of its role, and `[W-burden-not-modelled]` gives an on_join hint (see
"Burdens the verifier does not model").

**Limits.**
- No leave and no refill: a filled role keeps its filler for the run, and
  a fill made in error cannot be undone.
- Of the assignment policy, only `excludes_role` is judged.
  `requires_capability`, `requires_token` and `requires_relation` stay
  documentation; a capability that matters can be a precondition of the
  filling action.
- The verifier does not model the fill (row R27 of
  [ENGINE_VERIFIER_PARITY.md](ENGINE_VERIFIER_PARITY.md)). A static model
  takes its performers from `fills` statements only, so the filler never
  performs the role's actions and its on_join tokens are not obligations;
  a specification with no `fills` statement at all stays unrestricted. A
  hybrid model reads role membership once, at its anchor: a fill made
  before the build is seen, one made after is not.
- Build-time fills (`fills` statements, `join_role()`, `enroll()`) are not
  checked at run time: the run time lets several fill one role. The
  validator checks `fills` statements against the role's `instances:`
  bounds (see "Role types and `instances:`"), so several `fills`
  statements for a role with no such line are an error. `excludes_role`
  is not applied to build-time fills (see `docs/CONCEPTS_INDEX.md`, "Role
  cardinality" and "Separation of duties").

**Our design decisions, not the standard's.** The standard says what a
role fill must satisfy, not how a specification makes one happen. These
six choices are ours:
- (a) The fill is an effect of another action, performed by an actor who
  need not be the filler. The standard calls the act of filling itself a
  speech act.
- (b) The filler is named in the action's effect. §7.6.2's directly
  identified object belongs to the assignment rules, not to an action.
- (c) Who may perform the filling act is governed only by the host
  action's permits, embargoes and role (the generic §7.8.7 NOTE 1);
  nothing is specific to role assignment.
- (d) A failed assignment check refuses the whole act. The standard does
  not say what happens to a failed attempt.
- (e) One fill, no refill and no leave act: narrower than §7.8.2 and
  §7.6.3 allow.
- (f) on_join grants fresh tokens to the filler. The standard's model
  transfers or clones a token the community holds, the original going
  pending (§7.8.7 NOTE 3 and NOTE 6).

**Clauses.**
- Normative: §7.6.2 (assignment is part of the establishing behaviour;
  the rules may identify the objects directly); §7.6.3 (the assigned
  objects can change during the community's lifetime); §7.4 (membership
  through dynamic change in the community's configuration); §7.8.2 (at
  most one object fills a role at any time; the assignment rule applies;
  a role is refilled only where the specification permits it); §6.4.7
  (speech act).
- Informative: §7.6.2 NOTE 2 (assignment can be late and dynamic); §7.8.7
  NOTE 3 (filling or leaving a role is a speech act; tokens pass to the
  object taking up the role) and NOTE 6 (a token is cloned to the filler,
  the original pending); Annex B.1.5.7 (agreeing to purchase from a new
  supplier leads to a fill) and B.2.4 (filling the borrower role yields a
  burden and a permit).

---

## Role types and `instances:`

A community role is a role type. The `instances:` line of its body says
how many occurrences of it the community may have (2.5.2-2). Only the
validator reads the line for now.

**Syntax.** Anywhere in a role body, one line:

```
role reviewerRole {
    instances: 1..10
}
```

The forms are `instances: 3` (exactly three), `1..10`, `0..1` and `0..*`
(no maximum). The numbers are whole numbers. `instances` is not a
reserved word. A domain's `controlling_role` and `controlled_role` take
the same line.

**Defaults**, with no line:

| Role | Minimum | Maximum |
|------|---------|---------|
| A community or federation role | 1 | 1 |
| A domain's `controlling_role` | 1 | 1 |
| A domain's `controlled_role` | 0 | none |

A written line always wins.

**What is counted.** The distinct fillers of each role declaration,
compared by name, from:
- an `X fills R` line in a community, federation or domain body;
- a federation's `member: C ... fills R` line: the filler is the
  `represented_by` community object if there is one, else `C`.

A role filled by an action (`effect fill`) is not counted. A community or
federation `fills` line naming a role not declared there is not counted
either: it is already reported as such. A role with fewer fillers than its
minimum is not reported.

**Validator rules.** The standard's clause references for these rules are
still to be added, as for other untraced rules: each message ends "(clause
to be confirmed)".

| Rule | What it checks |
|---|---|
| `instances-repeated-line` | A role has no more than one `instances:` line. |
| `instances-min-above-max` | The minimum is not above the maximum (`5..2` is reported). |
| `instances-zero-maximum` | The line does not allow no occurrences at all (`0` or `0..0`). |
| `instances-too-many-fillers` | A role has no more distinct fillers than its maximum. |
| `instances-duplicate-filler` | No filler is named twice for one role: the same `fills` or `member` line twice, or two `via` lines for one domain role. |
| `role-name-duplicate` | No two roles in one community, federation or domain have one name. |

**Warnings.**

| Warning | When |
|---|---|
| `[W-isa-not-read]` | `isa` on a community or a role. |
| `[W-instances-not-modelled]` | A community or federation role whose maximum is above 1. |

- A duplicate counts once towards the maximum.
- Where a role's own line is faulty (repeated, minimum above maximum, or
  maximum 0), that is reported, and neither the fillers nor the maximum
  above 1 is reported for it.
- `role-name-duplicate` is reached only where nothing refers to the name:
  a reference to a label declared twice in one community fails earlier, at
  parse time (`name R is not unique`). A label that two different
  communities declare is looked up per community (see "Role labels and
  `Community.role`").

**What the run time does not do yet.** The engine, runtime, API and
verifier do not read `instances:`. A role allowing several occurrences is
treated as one role: `effect fill` is still refused when the role already
has a filler, whatever its maximum, and its messages and the fill
warnings still say that one object fills a role at a time. See
`docs/CONCEPTS_INDEX.md`, "The run time and verifier do not read
`instances:`".

---

## Role labels and `Community.role`

A community role is a placeholder for behaviour defined in its community.
Its name is only a label, so `A.dev` and `B.dev` are two different roles.
Before 2.5.2-3 every role reference was looked up across the whole
specification, and a label that two communities both declared failed to
load ("name dev is not unique") as soon as anything named it. Now the
parser looks the label up per community. This is static only: the engine,
runtime, API and verifier still compare plain labels (see "What the run
time does not do yet", below).

**Lookup.** These six references are looked up per community:
- a role filler's role (`X fills R` in a community or federation);
- a domain filler's role (`X fills R`, `via F`);
- a federation `member: C ... fills R` line;
- an `effect fill R with X` role;
- a violation response's `creates_burden_for_role: R`;
- a role's `isa R`.

The rule: walk up to the enclosing community, federation or domain (a
`member` line's `fills` is looked up in its federation). If it declares
the label, that role is used. Otherwise the one role with that label
anywhere in the specification is used. A violation response has no
enclosing body, so it goes straight to the single match. With two or more
roles and no local one, parsing stops and the message names each choice:

```
name dev is not unique: write one of A.dev, B.dev.
```

A `fills` line in a community that names a role declared only in another
community still resolves (when the label is unique) and is reported as
before: "names a role not declared in 'C'".

**The qualified form.** Write `Community.role` to name one role exactly:

```
bo fills B.dev
creates_burden_for_role: B.dev
effect transfer reviewDuty from A.dev to B.taker
authorization au { authority: ann to_role: A.dev grants_permit: pass }
```

It is accepted on the six references above, on an Authorization's
`to_role`, and on an effect's `from` and `to`. On a cross-reference, a
community that does not exist, or one that declares no such role, stops
parsing. On the three plain-name fields (`to_role`, `from`, `to`) the
parser keeps only the label in the stored string (`dev`), so the engine
and the verifier compare exactly what they compared before, and the
validator checks the community part (`role-qualifier-unknown`). No other
plain-name field has a qualified form: `actor:`, `assignment_policy for`,
`excludes_role`, `on_join` / `on_leave`, `assigned_to` and a requirement's
`for` take a label as before.

**A label that two or more communities declare.** The run time cannot tell
such roles apart, so until it can, the validator refuses any use of one
(each message ends "(clause to be confirmed)"):

| Rule | What it checks |
|---|---|
| `role-label-shared-used` | A label that two or more communities, federations or domains declare is named by something: a `fills` statement of any kind (plain, `member`, domain), any of the six references, or a plain-name role field (`actor:`, `assignment_policy for`, `excludes_role`, `on_join` / `on_leave`, `assigned_to role`, a requirement's `for`, an effect's `from` / `to`, `to_role`). Qualified or not. One error per label, naming the first use found. |
| `role-label-ambiguous` | A bare shared label on an effect's `from` / `to` or an Authorization's `to_role`, written outside every community that declares it. Write `Community.role`. |
| `role-qualifier-unknown` | `Community.role` on one of those three fields, and the community does not exist or does not declare the role. |

| Warning | When |
|---|---|
| `[W-role-label-shared]` | A shared label that nothing names outside its own declarations. |

A role's own action naming it with `actor:` is part of its declaration and
is not a use. One tracked specification has a shared label that nothing
names: `patientRole` in `referral_scenario.el`, which gets the warning.

**`each` and `one` in an effect.** `effect create` and `effect transfer`
may put a word before the role they send to, and `transfer` before the role
it takes from:

```
effect create reviewDuty to each developer
effect create reviewDuty to one developer
effect transfer reviewDuty from one developer to each tester
```

The run time does not yet read either word. They state what is meant:
`each` means every occurrence of the role gets one; `one` means one of
them, to be claimed.

When the named role's maximum is not 1 (see "Role types and `instances:`";
a domain's `controlled_role` with no `instances:` line counts as many),
a bare `to R` on `create` or `transfer`, or a bare `from R` on `transfer`,
is the error `effect-role-needs-each-one`:

```
effect create reviewDuty to developer: 'developer' allows up to 10 occurrences; write 'to each developer' or 'to one developer'. The run time does not yet read either word; each means every occurrence gets one, and one means one of them, to be claimed. (clause to be confirmed)
```

- The role is looked up as a reference is: `Community.role`, else the
  enclosing community's own role, else the one role with the label. A name
  that is no role is not checked.
- `clone` and `activate` are not checked. Today the engine gives a clone's
  copy to the performer and ignores its `to` and `from`.
- The words are accepted on a role whose maximum is 1, too.
- The word is stored on the effect (`from_spread`, `to_spread`) and the
  stored role label stays as written. The grammar reads the word only when
  more text follows it on the same line, so `to oneDesk`, `to eachDesk`,
  and a role named `one` or `each` at the end of a line read as they
  always did. A role named `each` or `one` followed by more text on its
  line is the only reading that changes.

**What the run time does not do yet.** The engine, runtime, API and
verifier compare labels, so they do not tell two roles with one label
apart, and they do not read `each` / `one`. Probed: with `ann fills dev` in
A and `bo fills dev` in B, `ann` may perform an action declared in B's
`dev`, receives B's `on_join` token, and `effect create ... to B.dev`
creates the token for both. That is why a used shared label is an error.
The fill checks, the response-role check and the role-filler performer
check are keyed by label too, and on a shared label they can give a wrong
message. See `docs/CONCEPTS_INDEX.md`, "The run time does not tell roles
with one label apart".

---

## Permit time limits (2.5.0)

A permit may carry a time limit in its `deadline` (2.5.0-1): a duration
(`deadline: "5 minutes"`), a date or instant (`deadline: "by
2026-05-20"`), or a duration policy (`deadline: <Policy>`). The engine
refuses a use past the limit, and the sweep moves the permit to a new
state, `expired`.

```
permit timedPermit {
    for_action: "useTimed"
    state: active
    deadline: "5 minutes"
}
```

**When the limit is checked.** The use check is the test the engine runs
when an actor tries an action that needs a permit (`advance()` Step 6): it
refuses the action if the permit's time has run out, and leaves the
permit's state and the tick as they are. The sweep is the engine's pass
over live state, run when a caller asks for it (`check_live_violations()`,
or `POST /check-violations`), and it is the only place that writes
`expired` for a time limit; a violation response's `expires:` also writes
it (see "Violation responses that suspend or expire a permit (2.5.0)").
- **At use** (`advance()` Step 6, and `declare_violation()`, which shares
  it): a duration limit only. The actor must hold an instance of the
  permit that is active and whose time has not elapsed. A date or instant
  limit is not checked at use.
- **At the sweep** (`check_live_violations()`): both forms. A duration
  limit is judged by the same test as the use check. A date or instant
  limit is judged against the caller's `as_at`, and only when the runtime
  has a `DeadlineClock`; otherwise the sweep writes a `not judged` line
  and leaves the permit as it is. The sweep reads active and pending
  permits only.
- A limit with no measurable magnitude (for example `"thirty days"`, or
  `"referral episode"`) never elapses.

**The start tick.** A duration limit counts steps from the permit
instance's start tick. (The runtime's `DeadlineClock`, which judges date
limits, is a different thing.)
- The start tick is the tick of the instance's first activation: its
  grant tick if it is granted active, otherwise the tick at which it is
  first activated. A permit that has never been active has no start tick,
  so a duration limit never elapses for it. A date limit does not use the
  start tick: the sweep can expire a pending permit that was never active.
- A restore never changes the start tick. `effect activate`, the permit's
  triggering event and a reinstate all keep it.
- Steps keep counting from the start tick while the permit is not active:
  `pending` after `effect pend`, or `superseded` after a revoke. A pending
  permit can expire at the sweep (the sweep leaves a superseded one
  alone), and a permit restored after its time is up is still refused at
  use.
- Only a new grant gives a new start tick: a new instance, granted at the
  current tick. A clone or a transfer copies the instance with its state
  and its start tick, so it is not a new grant.

**`expired` is final for that instance.**
- A reinstate of an Authorization whose permit instances are all expired
  is refused: outcome `blocked`, reason `permit 'P' has expired; only a
  new grant restores it`, no tick.
- A revoke of one whose permit instances are all expired changes nothing:
  outcome `ok`, one line per instance (`revoke 'P' had no effect: 'H'
  holds it expired`), no embargo, no token event, no tick.
- Beside other instances, the expired ones are skipped: a revoke
  supersedes the others, and in a reinstate the first instance not
  expired decides.

**A refused use.** The act is `blocked`, with the reason `required permit
'P' time has elapsed for actor` and `blocked_by` naming the instance.
`Runtime.advance()` records it as a refused attempt, as for any Step 6
refusal (see "Violation records"). The permit's state is unchanged: it
stays `active` until the sweep writes `expired`. The tick does not move.

**The sweep.** Each expired permit adds one line, `expired permit 'P'
held by 'H' (elapsed 5 >= deadline 5 steps)` (a date limit gives `due
...; as_at ...`), and one `expired` token event with cause `deadline`, by
`system`. A sweep that only expired permits moves the tick once and its
outcome stays `ok`.

**`expired` is not `lapsed`.** `expired` is the engine's permit state for
a time limit that is up (ledger cause `deadline`), or for a permit a
response expires (cause `response`). `lapsed` is a
claimable token whose sibling in an `any_discharged` group was claimed
(cause `sibling`). The two are unrelated.

### Permit states

```mermaid
stateDiagram-v2
    [*] --> active : grant (declared active), effect create, first reinstate
    [*] --> pending : grant (declared pending)
    [*] --> claimable : grant (declared claimable)
    active --> pending : effect pend, or response suspends
    pending --> active : effect activate, triggering event, or reinstate
    claimable --> active : reinstate
    lapsed --> active : reinstate
    superseded --> active : reinstate
    active --> superseded : revoke
    pending --> superseded : revoke
    claimable --> superseded : revoke
    lapsed --> superseded : revoke
    active --> superseded : sibling discharged (any_discharged group)
    claimable --> lapsed : sibling claimed (any_discharged group)
    active --> expired : sweep, time limit up, or response expires
    pending --> expired : sweep, time limit up, or response expires
    note right of expired
        Final for this instance.
        Only a new grant gives a new instance.
    end note
```

A revoke here is a direct revoke or a ViolationResponse's `revokes:`; a
response revokes only when some instance of the permit is active. No act
moves a permit into `claimable`: it is there only if the author declares
it, and `claim()` claims burdens only. A clone or a transfer copies an
instance in its state, whatever that state is.

A response's `suspends:` and `expires:` act only on the Authorization's own
holder, or on each actor filling its `to_role`; on any state other than
the ones shown they change nothing and write note lines.

### Timelines

The permit `P` has `deadline: "5 minutes"` (5 steps) and is granted
active to `H` at tick 3, so its start tick is 3.

**(a) A use refused past the limit.**

```mermaid
sequenceDiagram
    participant H as Holder H
    participant RT as Runtime
    Note over RT: tick 8, P active, start tick 3
    H->>RT: advance("useP", "H")
    RT-->>H: blocked, "required permit 'P' time has elapsed for actor"
    Note over RT: refused attempt recorded, P still active, tick still 8
```

**(b) The sweep expires the permit.**

```mermaid
sequenceDiagram
    participant S as system
    participant RT as Runtime
    participant L as Ledger
    Note over RT: tick 8, P active, start tick 3
    S->>RT: check_live_violations()
    RT->>RT: P active to expired (elapsed 5 >= deadline 5 steps)
    RT->>L: token event expired, cause deadline, by system
    RT-->>S: outcome ok, tick 8 to 9
```

**(c) A reinstate blocked on an expired permit.**

```mermaid
sequenceDiagram
    participant A as Authority
    participant RT as Runtime
    Note over RT: tick 9, P expired (its only instance)
    A->>RT: reinstate_authorization("AuthP")
    RT-->>A: blocked, "permit 'P' has expired, only a new grant restores it"
    Note over RT: P still expired, no embargo lifted, tick still 9
    A->>RT: revoke_authorization("AuthP")
    RT-->>A: ok, note line "revoke 'P' had no effect"
    Note over RT: nothing changed, no token event, tick still 9
```

The reason text in (c) has a semicolon where the diagram shows a comma.

**(d) A new grant gets a new start tick.** A ViolationResponse's
`creates_burden` may name a permit. It grants a new instance unless the
recipient already holds the token active, and an expired instance does
not count.

```
violation_response GrantOnBreach {
    on_violation_of: breachedBurden
    obligates: H
    response_kind: remediate
    creates_burden: P
}
```

```mermaid
sequenceDiagram
    participant S as system
    participant RT as Runtime
    participant H as Holder H
    Note over RT: tick 20, P expired (old instance), breachedBurden violated
    S->>RT: fire_violation_responses()
    RT->>RT: new instance of P, active, granted at tick 20
    Note over RT: token event granted, cause response, old instance stays expired
    H->>RT: advance("useP", "H") at tick 20
    RT-->>H: ok
    H->>RT: advance("useP", "H") at tick 25
    RT-->>H: blocked, "required permit 'P' time has elapsed for actor"
```

The new instance's start tick is 20. A live `effect create` cannot
make this grant: it skips a holder who already holds an instance of the
token, expired or not. A direct `grant_token()` call makes a new instance
too, but leaves no ledger event. (d) is pinned by
`tests/test_permit_expired_final.py`.

### What each layer does

| | Static model | Runtime engine | Hybrid model |
|---|---|---|---|
| Time limit at use | None: the model has no permit time | A duration limit is checked at use; an elapsed permit is refused | None: the model has no permit time |
| Sweep | None | Writes `expired`: a duration limit counted from the start tick, a date limit against `as_at` when the runtime has a `DeadlineClock` | None: no edge writes `expired` |
| Elapsed permit not yet swept | An exercise is offered | Refused at use; still `active` | Read as `active` at the anchor; an exercise is offered |
| `expired` permit | Cannot occur: `expired` cannot be declared | Final for that instance | Read as not active at the anchor; no edge changes it |
| `compelled` for a strict burden gated on a timed permit | Withheld by the status route (`mode=spec`) | Not applicable | Withheld by the status route (`mode=hybrid`) |

The validator warns on an Authorization's `duration`, which is recorded
and not enforced (`[W-authorization-duration]`), and on a strict burden
whose discharge needs a permit with a time limit
(`[W-strict-timed-permit]`).

### The status route

`GET /obligations/{token_name}/status` answers `compelled: null` and
`status: "permit time limit: not modelled"`, in both modes, for a strict
burden any of whose discharging actions requires a permit with a duration
or date limit, elapsed or not (parity row R28). The model has no permit
time, so it can offer a discharge the engine refuses. The answer depends
only on the specification: a burden already discharged also shows
`compelled: null`, and the runtime's token states show that it was
discharged. `detectable`, `modal_operator` and the
witness and counterexample paths stay as computed. A limit with no
measurable magnitude never elapses and is not withheld.

A second status, "permit suspension or expiry by a response: not
modelled", is given for a strict burden whose discharging action requires
a permit granted by an Authorization that some violation response names in
`suspends:` or `expires:` (2.5.0-2, parity row R31; see "Violation
responses that suspend or expire a permit (2.5.0)"). The time-limit status
takes precedence. In both cases only `compelled` is withheld. A permit
named only by a response's `revokes:` is not covered: the static answer
there stays `compelled: true`.

### What this does not close

- The recommended action (its route, and the one execute-action returns)
  and `GET /kripke/witness` still offer the refused path: only the status
  route withholds.
- `compelled` stays as computed for a strict burden whose discharging action
  has a precondition (parity row R11). For a strict burden that a
  declaration can violate (R8) a computed true is withheld since 2.7.1; see
  "When the status route gives no answer".
- `detectable` can be falsely true: the model's discharge path can need a
  use the engine refuses (R28).
- A date limit with no `DeadlineClock` is never judged, so it never bites;
  the status route still withholds `compelled` for it.
- The withholding finds the burden among top-level tokens only. A burden
  declared inline in a role is never granted from the specification, so
  the status route answers 404 for it (in `mode=spec` it reads top-level
  tokens only). If a caller grants one directly with `grant_token()`, the
  hybrid route answers for it and does not withhold `compelled`.
- A pending or expired permit at the hybrid model's anchor (parity row
  R29). A reinstate and an `activate` effect do not restore a pending
  permit in the model, so the exercise behind them is falsely unreachable.
  An action that emits the permit's triggering event does restore it in
  the hybrid model (`_fire_event()` in `el_kripke.py`), as the engine
  does. An expired permit at the anchor has no edge that changes it. Not
  verified: R29's clause on the static model and its sentence on AF.
- A permit withdrawn by a response's `revokes:` is not covered by either
  status: in `mode=spec` the route still says `compelled: true` for a
  strict burden that needs it (open finding "A response's `revokes:` leaves
  the static status route saying `compelled: true`" in
  `docs/CONCEPTS_INDEX.md`).

### Limits

- No route re-grants a permit. A new instance comes only from a
  response's `creates_burden`, or from a direct `grant_token()` call,
  which leaves no ledger event.
- A clone or a transfer keeps the old start tick and state, so it never
  renews a permit.
- A strict burden whose discharge needs a timed permit can get stuck:
  once the permit's time is up the discharge is refused, and the sweep
  never violates a strict burden. The validator warns
  (`[W-strict-timed-permit]`).
- A limit with no measurable magnitude (for example `"thirty days"` or
  `"referral episode"`) never elapses, and the status route does not
  withhold `compelled` for it. `[W-strict-timed-permit]` still fires on
  it.

---

## Violation responses that suspend or expire a permit (2.5.0)

A ViolationResponse can name an Authorization in `suspends:` or `expires:`
(2.5.0-2). When the response fires, the permit that Authorization grants
moves to pending or to `expired`. Each clause names one Authorization per
line and may be repeated. The clauses come after `revokes:`, in a fixed
order: revokes, suspends, expires.

```
violation_response SuspendOnBreach {
    on_violation_of: breachedBurden
    obligates: Issuer
    response_kind: remediate
    suspends: TimedAuth
}
```

The fragment is the response of a test in
`tests/test_response_suspends_expires.py`. When a response has several of
these clauses they come in the order revokes, suspends, expires.

**What each clause does.**
- `suspends:` moves the permit from active to pending.
- `expires:` moves it from active or pending to `expired`.
- An instance in any other state does not change and gets note lines.
- "Active" is judged by the permit's state, not by the use check, so an
  elapsed permit that the sweep has not yet written as `expired` can still
  be suspended or expired.

**Whose instance.** The target is the Authorization's `to_agent`
instance, or the instances held by the actors who fill its `to_role`.
Another holder's instance is never touched. Identical duplicate instances
both move. By contrast, `revokes:` and the terminate chain act on a permit
by name, for every holder.

**Order and tick.**
- In one firing: the terminate chain or `revokes:` (they exclude each
  other), then every `suspends:` line, then every `expires:` line, each in
  written order. Naming the same Authorization twice gives the no-effect
  note lines the second time.
- The steps run once per occurrence: a response that fires for two
  violated instances in one call runs its `suspends:` lines twice, the
  second time with no effect.
- The tick moves on by one per call when any response fired, even if
  nothing changed.
- There is no strict-mode guard, no embargo is touched, and the
  Authorization need not be `revocable`.

**Authority.** The Authorization's authority must be the response's
`obligates`. The validator checks it with the error
`[response-permit-authority]`, one per line, and the engine checks it
again when the response fires (note line `not suspended 'A': authority is
...`). That only the Authorization's authority may suspend or expire its
permit is this toolchain's reading, clause to be confirmed. The message of
the error ends "(clause to be confirmed)".

**Ledger.** An instance moved by `suspends:` or by a response's
`expires:` writes the cause `response`, with the response's name as ref. A
response's revoke still writes `revocation`, with the Authorization's
name. The sweep's expiry writes `deadline`. Token events show the net
change over one call, so `suspends:` then `expires:` on one permit gives a
single event, active to expired.

**Note lines.** Shown for `suspends:`:

```
not suspended 'A': authority is '<authority>', not '<obligates>'
not suspended 'A': no actor fills role '<role>'
not suspended 'A' (to 'X'): no instance of permit 'P'
suspended 'A' (to 'X')
  pended permit 'P' held by 'X'
not suspended 'A' (to 'X'): nothing to suspend
  suspend 'P' had no effect: 'X' holds it <state>
```

For `expires:` the words are `expired`, `expire` and `expired permit`.
For a `to_role` Authorization the target reads `to role '<role>'`. An
authority mismatch, a role no actor fills, or no instance of the permit
writes one line and changes nothing. Otherwise a headline is followed by
one indented line per instance, so a complete no-op writes two lines.

**`expired` keeps its meaning.** As in 2.5.0-1, `expired` is final for
that instance. A response's `expires:` is a second way to reach it,
beside the sweep; there is still no way out except a new grant.

### Timeline

The permit `P` is granted active to `H` by the Authorization `TimedAuth`,
whose authority is the response's `obligates`. The response
`SuspendOnBreach` answers `breachedBurden` with `suspends: TimedAuth`.

```mermaid
sequenceDiagram
    participant S as system
    participant RT as Runtime
    participant L as Ledger
    participant H as Holder H
    Note over RT: tick 4, breachedBurden violated, P active
    S->>RT: fire_violation_responses()
    RT->>RT: SuspendOnBreach fires and suspends TimedAuth, P active to pending
    RT->>L: token event pending, cause response, ref SuspendOnBreach
    RT-->>S: outcome ok, tick 4 to 5
    H->>RT: advance("useP", "H")
    RT-->>H: blocked, "required permit 'P' not held by actor"
    Note over RT: refused attempt recorded, P still pending, tick still 5
```

A pending permit gets the same refusal as one the actor does not hold.

### What each layer does

| | Static model | Runtime engine | Hybrid model |
|---|---|---|---|
| `suspends:` and `expires:` | Not read | Move the permit when the response fires | Not read |
| `compelled` for a strict burden gated on a permit a response suspends or expires | Withheld by the status route (`mode=spec`) | Not applicable | Withheld by the status route (`mode=hybrid`), also after a firing, where the model's answer is a correct `false` |

### The status route

`GET /obligations/{token_name}/status` answers `compelled: null` and
`status: "permit suspension or expiry by a response: not modelled"`, in
both modes, for a strict burden whose discharging action needs a permit
granted by an Authorization that any response in the specification names
in `suspends:` or `expires:` (parity row R31). The verifier reads neither
clause. The test reads only the specification and no state, so the answer
is the same before and after a firing. Only `compelled` is withheld:
`detectable`, `modal_operator` and the witness and counterexample paths
stay as computed. The time-limit status of 2.5.0-1 takes precedence. A
permit named only by `revokes:` is not covered.

### Limits

- `reinstate_authorization()` raises `KeyError` for an Authorization with
  no `on_revocation` embargo, so a permit suspended under such an
  Authorization comes back only by `effect activate` or by its triggering
  event.
- Every restore acts by permit name across holders. With one holder's
  instance active and another's suspended, and the active one first in the
  list, a reinstate moves nothing and the suspended one stays pending,
  although an active embargo is lifted (open finding "A reinstate with
  several holders depends on list order" in `docs/CONCEPTS_INDEX.md`).
- The ledger names differ by route: a suspension and a response's expiry
  name the response, a response's revoke names the Authorization, and the
  sweep's expiry names nothing.
- After a firing, the hybrid answer is `null` where it used to be a
  correct `false`.
- A permit named only by `revokes:` is not covered by the status route
  (open finding "A response's `revokes:` leaves the static status route
  saying `compelled: true`" in `docs/CONCEPTS_INDEX.md`).
- No route re-grants an expired permit; see "Limits" under "Permit time
  limits (2.5.0)".

---

## The Reasoner (`el_reasoner.py`)

### What it does

Also runs over the **static model**, but asks governance queries rather than
checking rules. Three queries are implemented. The reasoner does not execute
or simulate — it reasons over the declared structure.

### Query 1 — `ultimate_accountability()` (primary query)

**The question:** "Which party is ultimately accountable for obligation O
through the delegation chain?"

**Algorithm:**
1. Find all CommitmentDecls whose obligation text matches the query
2. Build a directed delegation graph: delegator → delegate
3. Walk the chain forward from the committing party to the current holder
4. Return an AccountabilityChain with root party, origin commitment,
   ordered delegation hops, and current holder

**Returns:** `List[AccountabilityChain]`

Each `AccountabilityChain` has:
- `obligation`: the obligation text
- `root_party`: the ultimately accountable party (root of chain)
- `root_commitment`: name of the CommitmentDecl that created the obligation
- `chain`: ordered list of `DelegationLink` objects (each hop)
- `current_holder`: who currently holds the obligation

Each `DelegationLink` records: delegation name, from/to names, obligation,
sub_delegation_allowed flag, revocable flag, duration, conditions,
creates_reporting_burden flag.

**Example output:**
```
Obligation : 'Process all customer payments within SLA'
Root party : MerchantParty  ← ULTIMATELY ACCOUNTABLE
Origin     : commitment 'merchantSLACommitment'
Chain      :
  [merchantToGatewayDelegation] MerchantParty ──► PaymentGatewayParty
                                 (12 months)  [sub-delegation allowed]  [reporting burden]
    [gatewayToProcessorDelegation] PaymentGatewayParty ──► PaymentProcessorAgent
                                   (6 months)  [reporting burden]
Holder now : PaymentProcessorAgent
```

**Usage:**
```python
from el_reasoner import ultimate_accountability
chains = ultimate_accountability(spec, "Process all customer payments within SLA")
for chain in chains:
    print(chain.render())
```

---

### Query 2 — `can_perform()` (deontic capability check)

**The question:** "Can actor X perform action Y given their current token holdings?"

Implements §6.4.6 conditional action semantics:
- Actor must hold required permits (requires_permit declarations)
- Actor must NOT hold active embargos for the action (inhibited_by_embargo)
- Burdens do not block; favouring burdens are not read (see Conditional actions)

**Important limitation:** This is a *static* check against declared token
holdings in ObjectDecl bodies. Runtime token state changes (via speech acts)
are not modelled — this is structural, not operational. The runtime engine
handles the dynamic/operational version.

**Returns:** `CanPerformResult` with:
- `permitted`: bool
- `blocking_embargos`: list of embargo names preventing action
- `missing_permits`: list of permit names required but not held
- `explanation`: human-readable reason

**Usage:**
```python
from el_reasoner import can_perform
result = can_perform(spec, "PaymentGatewayParty", "authoriseTransaction")
print(result.render())
```

---

### Query 3 — `policy_conflicts()` (cross-community conflict detection)

**The question:** "Are there conflicting policies across communities?"

Scans all communities and their policy references. Detects cases where one
community's policy creates an `obligation` on a target while another creates
a `prohibition` on the same target.

**Returns:** `List[PolicyConflict]`, each with community_a, community_b,
obligation text, and description.

**Usage:**
```python
from el_reasoner import policy_conflicts
conflicts = policy_conflicts(spec)
if conflicts:
    for c in conflicts:
        print(c.description)
```

---

## Relationship Between Components

```
Specification (.el file)
        │
        ▼
   el_parser.py  ──► el_validator.py (96 rules)
        │                    │
        │            errors and warnings
        │
        ▼
   parsed model
        │
        ├──► el_reasoner.py  ──► ultimate_accountability()
        │                    ──► can_perform()
        │                    ──► policy_conflicts()
        │
        ├──► el_kripke.py    ──► build_kripke_model()
        │                    ──► check_obligation()   [AF φ]
        │                    ──► check_permission()   [EF φ]
        │                    ──► ranked_reachable()   [utility §C.3/C.4]
        │
        └──► Runtime engine (el_engine.py / el_runtime.py)
             ──► WorldState transitions
             ──► Deontic enforcement at runtime
             ──► Append-only ledger
             ──► (optional: ledger anchors el_kripke.py initial world)
```

**Key distinction:**
- Validator: *Is this specification internally consistent?*
- Reasoner: *Given consistency, what can we conclude about accountability?*
- Kripke (el_kripke.py): *Across all possible futures, will obligation O inevitably discharge?*
- Runtime engine: *Given a valid specification, what happened when executed?*

---

## Position in the Four-Layer Stack

```
Layer 1 — computable-governance grammar (Igor Dejanovic)
          Core ODP-EL concepts: community, role, deontic token, policy
          Q: What is the governance structure?

Layer 2 — THIS TOOLCHAIN (el_grammar.tx + el_validator.py + el_reasoner.py)
          Structural governance and accountability tracing
          Q: Who is accountable for obligation O through the chain?

Layer 3 — Runtime engine
          Operational execution: WorldState, transitions, ledger
          Q: What happened, and was each step permitted?

Layer 4 — el_kripke.py (implemented May 2026)
          Kripke semantics (Annex C of ISO/IEC 15414:2015)
          AF φ (obligation), EF φ (permission), AG φ (invariant), utility §C.3/C.4
          Q: Across all possible futures, will obligation O
             eventually be discharged?
```

---

## The Kripke Verifier (`el_kripke.py`)

### What it does

Implements **all four sections of Annex C of ISO/IEC 15414:2015** as Layer 4
of the ComputableGovernance stack. Builds a finite Kripke model M = (W, R, V, w₀)
from a parsed DSL-EL spec and provides verification, utility scoring, and
action recommendation over it.

This is believed to be the first complete implementation of Annex C in a
working toolchain connected to a real ODP-EL grammar and parser.

### Reachability relation R

R is built **from the DSL-EL delegation structure alone** — obligations,
deadlines, and actor assignments generate the full branching tree of possible
futures.

The engine (`el_engine.py`) executes acts on a live ledger, and its rules
decide what is allowed and what happens next. The verifier cannot run every
possible future for real, so it carries simplified copies of those rules: the
transition rules below. The static builder applies them to the specification
alone; the hybrid builder applies them to the engine's live state. Because
they are separate copies, each can differ from the engine and from the other.
`docs/ENGINE_VERIFIER_PARITY.md` records each difference and its direction:
over (the verifier admits behaviour the engine refuses) or under (it omits
behaviour the engine allows).

These transition rules expand the model from the initial world
(static = `build_kripke_model()`, hybrid = `build_kripke_from_runtime()`);
[`docs/KRIPKE_TRANSITION_RULES.md`](KRIPKE_TRANSITION_RULES.md) has the
detail and the guards:

| Rule | Name | In one line | Builder |
|------|------|-------------|---------|
| T1  | Discharge | an active holder performs the obligated action → DISCHARGED | both |
| T2  | Deadline Expiry (Violate) | an enforceable deadline elapses with the obligation PENDING → VIOLATED | both |
| T2b | Episode Conclusion (Violate) | an eventual obligation with no enforceable deadline, once its token group is settled without it (the members' states already satisfy the group's condition) → VIOLATED | both |
| T3  | Tick | time passes (suppressed while a strict obligation is pending and its holder is active) | both |
| T4  | Delegation Revoke | a revocable burden-transferring delegation is revoked; the burden falls back to the delegator | hybrid |
| T5  | Exercise | a usable permit's action occurs, firing the event it emits, if any (the verifier's "usable" has no time, unlike the engine's use check, so an elapsed permit not yet written `expired` still offers the exercise; parity row R28) | both |
| T6  | Examine (permit-gated discharge) | an obligation whose action requires a permit is discharged while the permit is active (with no time, as in T5; parity row R28) | both |
| T7  | Authorization Revoke | the granted permit is superseded and the revocation embargo activated | hybrid |
| T8  | Authorization Reinstate | the permit is reactivated and the revocation embargo lifted | hybrid |
| T9  | Transfer | an action's `effect transfer` moves a burden to the actor filling the target role | hybrid |
| T10 | Delegation Reinstate | the reverse of T4 | hybrid |
| T11 | Event Firing | an action that requires no permit emits an event that activates waiting obligations (a waiting obligation is declared, with its trigger not yet fired) | both |
| C1  | Claim | a claimable pool obligation the holder accepted becomes PENDING; its siblings lapse | static |

An optional **hybrid mode** (implemented as `build_kripke_from_runtime` in `el_kripke.py`) allows the Layer 3
ledger to anchor the initial world and prune unreachable branches.

### Modal operators (§C.2)

| Operator | CTL | Meaning | Used for |
|----------|-----|---------|----------|
| `AF φ` | Along all paths, Finally φ | φ on every possible future eventually | Obligation verification |
| `EF φ` | there Exists a path, Finally φ | φ on some possible future | Permission verification |
| `AG φ` | Along all paths, Generally φ | φ in every reachable world | Invariant checking |

### Utility function (§C.3)

`utility(world)` is a **priority-weighted average** over obligation outcomes:

```
utility(w) = Σ(score_i × weight_i) / Σ(weight_i)
```

Outcome scores: DISCHARGED=+1.0, PENDING=+0.3, EXPIRED=0.0, VIOLATED=-1.0.

Priority weights from AM-15 `PriorityLevel` on `DeonticTokenDecl`:
- `critical`=1.00, `high`=0.75, `normal`=0.50 (default), `low`=0.25

Result normalised to [-1, +1]. Priority weighting means a violated critical
obligation dominates even when all low-priority obligations are discharged.

### BDI recommender (§C.4)

`expected_future_utility(world)` — mean utility over all worlds reachable
from w; captures long-run quality of a choice, not just the immediate outcome.

`recommend_action(world)` — ranks all available transitions by expected future
utility. Rank 1 is the advised action. This is the BDI connection:
- Beliefs  = current world
- Desires  = priority-weighted utility function
- Intention = rank-1 recommended action

`walk_recommended_path()` / `render_recommended_path()` — follows the greedy
best-action sequence from the initial world, showing alternatives at each step.

### DSL grammar additions (AM-13, AM-15)

```
burden seekConsentObligation {
    state: active
    deadline: "clinical session"
    discharge_mode: strict     ← AM-13: AF holds by construction
    priority: critical         ← AM-15: feeds weighted utility
}
```

### Key finding (consent scenario — two obligations)

```
[seekConsentObligation]  priority=critical  mode=strict    AF=✓  EF=✓
[reportingObligation]    priority=low       mode=eventual  AF=✗  EF=✓
```

Recommender output from initial world:
```
Step 1: ★ discharge:seekConsentObligation by AIDiagnosticAgent  (EFU=+0.870)
        Alternative: discharge:reportingObligation by GPPracticeParty (EFU=+0.720)
Step 2: ★ discharge:reportingObligation by GPPracticeParty  (EFU=+1.000)
Final:  both discharged, utility=+1.000
```

The recommender derived "consent first" from the DSL structure and priority
weights alone — not from any hard-coded ordering rule.

### Usage

```python
from el_parser import parse
from el_kripke import build_kripke_model

result = parse("consent_scenario.el")
km     = build_kripke_model(result.model, horizon=10)

print(km.render_summary())

# §C.2 — modal verification
print(km.check_obligation("seekConsentObligation").render())
print(km.check_permission("seekConsentObligation").render())

# §C.3 — utility-ranked worlds
for world, score in km.ranked_reachable(km.initial):
    print(f"  utility={score:+.3f}  {world.obligation_dict()}")

# §C.4 — BDI action recommendation
print(km.render_recommended_path())
```

### Standalone test (no parser required)

```bash
python el_kripke.py    # runs synthetic consent scenario (§C.2 only)
```

### When the status route gives no answer

`GET /obligations/{token_name}/status` answers `null` where the model cannot
support the answer it computes, and says why in `status`. A caller must
treat `null` as "not known", not as `false`.

| `status` | When | `compelled` | `detectable` |
|---|---|---|---|
| `standing duty: not modelled` | A standing duty | null | null |
| `permit time limit: not modelled` | A strict burden whose discharge needs a permit with a time limit | null | as computed |
| `permit suspension or expiry by a response: not modelled` | A strict burden whose discharge needs a permit a response suspends or expires | null | as computed |
| `second duty a violation response creates: not modelled` (2.7.0) | A response creates the burden, something else gives it to somebody too, and a Delegation passes it on: two copies with different holders | null | null |
| `superseded or lapsed duty: not modelled` (2.7.0) | A superseded or lapsed burden, `mode=hybrid` | null if computed true | null if computed true |
| `claim of the burden: not modelled` (2.7.0) | A burden only on offer: nobody has to claim it | null if computed true | as computed |
| `time passing beside a strict duty not in force: not modelled` (2.7.0) | A burden beside a strict one that is on offer, superseded or lapsed | null if computed true | as computed |
| `alternative duty done first: not modelled` (2.7.0) | A member of an `any_discharged` group with another member still open | null if computed true | as computed |
| `violation declaration of the burden: not modelled` (2.7.1) | A strict burden that some action in the specification declares violated (`declares_violation_of`), also where the engine would refuse the declaration today | null if computed true | as computed |
| `time passing after a strict duty is declared violated: not modelled` (2.7.1) | An eventual burden beside a strict one that some action declares violated and that is neither discharged nor violated yet, also while the strict one waits for its event | null if computed true | as computed |
| `activation of the burden: not modelled` (2.7.1) | A strict burden that is pending with no `triggered_by`: declared so, or, in `mode=hybrid`, suspended by an act (`effect pend`) | null if computed true | as computed |

In the last seven cases a computed `false` is right and stays, and a burden
already discharged keeps its answers. `witness_path` is absent when
`detectable` is null. The other routes and direct calls to the verifier do
not withhold anything for these cases. Parity rows R8 and R36 to R38 give
the reasons and what is not covered.

If several cases apply, the route gives one `status` text. The two
declaration texts and the activation text come last, in that order, so each
appears only when no earlier case applies. The two declaration texts never
apply to the same burden: the first is for a strict burden, the second for an
eventual one.

The activation case exists because a pending burden is not in force in the
engine until something activates it, and no act discharges it before that. The
model reads it as in force. In `mode=hybrid` the route gives the computed answer
once the burden is active; `mode=spec` always answers from the specification's
start. With a `triggered_by` the model waits for the event, as the engine does,
and nothing is withheld.

The case of an eventual burden beside a declared strict one exists because a
strict burden that is not done stops time in the model. In the engine the
declaration ends that, time passes again, and the eventual burden's deadline
can run out. Once the strict burden is discharged or violated, the route gives
the computed answer again. Strict and eventual (`discharge_mode`),
`triggered_by` and `declares_violation_of` are constructs of this language; the
standard has the burden and the declaration (§6.6.5).

---

## Known Limitations and Open Issues

**Validator:**
- V-03 uses items*=StepBodyItem structure; checks ActorRef in items list
- V-15 passes a token group if one member has an origin, and V-16a does not check the others, since it counts membership in a delegated group as backing; a delegation that names no token is checked by matching its obligation text against Commitments

**Reasoner:**
- `can_perform()` is static only — does not model runtime token changes
- Delegation chain walk is depth-first, follows first matching link;
  multiple parallel chains are each returned as separate AccountabilityChain
- `policy_conflicts()` uses simple obligation/prohibition text matching;
  does not handle semantic equivalence of differently-worded rules

**Runtime engine:**
- Claiming (2.0.0): a burden offered to a pool is claimable. Its holder
  claims it by calling `claim()`, which needs no Evaluation, or, having
  made the accept Evaluation, by performing its action; an accept alone
  changes nothing and a reject is a no-op. `claim()` makes the burden
  active, lapses its claimable siblings and performs nothing: a later
  `advance()` performs the action and discharges the burden. Its record is
  `ok`, with action name `claim:<token>`. The claimant must be enrolled and
  fill a role that declares the action; permits, embargoes and
  preconditions apply at the performance. A claim advances the tick by one
  and is refused while an enrolled holder has an active strict burden; the
  records of these refusals carry the burden's `for_action` as their action
  name. The static verifier models a claim only for
  members of an `any_discharged` group that has a structured Evaluation; a
  burden declared `state: claimable` outside such a group starts pending
  and is discharged without a claim. The hybrid verifier has no claim
  step: it treats claimable as pending, so it can discharge a burden
  nobody claimed
- Declining: `decline()` records that the holder of a claimable burden
  declines it, and performs nothing. No token changes, the burden's action
  does not run, and its role, permits, embargoes and preconditions are not
  checked. The record is `ok`, with action name `decline:<token>` and the
  effect line `declined burden '<token>'`. The offer stays open: the same
  holder may still claim it. A decline advances the tick by one, so it is
  refused while an enrolled holder has an active strict burden, as
  `advance_clock()` is; that blocked record carries the burden's
  `for_action` as its action name
- Recording work from outside: `discharge_burden()` records work only on an
  open copy of a burden, one that is active or pending, and names the holder
  whose copy it discharged. It leaves every other copy as it is.
  - Nobody has taken the burden (every copy claimable or lapsed): refused
    (`blocked`, with the reason and no tick). Call `claim()` first.
  - No copy is open or discharged, and one is violated or superseded: refused
    in the same way, for example `no open copy of 'X' to record work on: 'H'
    holds it violated`. A breach stays a breach, and a violation response that
    has not fired yet still fires. The report stays in the ledger, but
    `accountability_chain()` does not show refused records.
  - One copy is open and another is violated or superseded: the open one is
    discharged, and the record has the extra line `discharge 'X' had no
    effect: 'H' holds it violated`.
  - A copy is already discharged and none is open: still `ok`, and nothing
    but the tick changes.

  `POST /fhir/procedure-events` and `POST /fhir/medication-dispense-events`
  answer `action_taken: "blocked"` with the reason in the message when the
  call is refused, also for a standing duty. A violation recorded by mistake,
  for example from a wrong `as_at`, can no longer be cleared by this call.
  Correcting one would be its own act by an authorised party; it is not
  built. The standard defines a violation as a behaviour contrary to that
  required by a rule (ISO/IEC 15414:2015 §6.3.8). The token state `violated`,
  the refusal of late work and the extra line are constructs of this
  language, not terms of the standard
- `setting_behaviour` and `community_object` (2.0.0): both are parsed, and
  `community_object` is validated (its `abstracts` community must be
  declared), but nothing reads either at runtime or in the verifier.
  `member: C fills R` and `represented_by` have no effect at run time or
  in the verifier; the validator counts them against the role's
  `instances:` bounds. A federation `role` with `X fills R` does take
  effect
- Role filled by an action (2.4.0): a role filled by `effect fill` is not
  left or refilled, and the verifier does not model the fill (row R27 of
  [ENGINE_VERIFIER_PARITY.md](ENGINE_VERIFIER_PARITY.md)); see "Filling a
  role by an action"

**Typed policy values (2.1.0):**
- `-0` reads as the integer `0` (the sign is lost); `-0.0` keeps its sign
- Leading zeros are accepted (`007` is `7`)
- Durations and integer intervals still accept a leading `+` (`+5 days`,
  `+1..3`) as policy values; plain numbers do not, and neither does a
  duration limit in a comparison (2.2.0)
- Envelopes are checked by the validator only: an `initial_value` outside
  its envelope is an error (`envelope-membership`), and so is an amount in
  another currency than the envelope's (`envelope-currency`). No engine or
  verifier rule reads an envelope
- `5 sec` gets no "if you meant a duration" hint: there is no seconds
  unit to suggest
- Policy values are read-only. The engine reads a policy's typed
  `initial_value` from the specification as a comparison limit, as a
  standing duty's `ends_at` and, 2.2.0, as a policy-fed deadline; the
  verifier reads a policy's declared value only as a policy-fed deadline
  (R19), never `WorldState.policy_values`.
  The text copy seeded into `WorldState.policy_values` is read by nothing
  in the toolchain. The superseded gp_referral API builder does not seed it
- A NormativePolicy's value is checked but not seeded
- Currency codes are not looked up in the ISO 4217 list; options of a
  user-defined type are not checked unless (2.2.0) the type names a
  declared options set
- A quoted string and a bare name both read as text and cannot be told
  apart

**Deadlines (2.1.0):**
- `as_at` is asserted by the caller, and nothing checks it against real
  time. A future `as_at` violates a date burden early, and a violation
  cannot be undone; the only guard is that `as_at` cannot go backwards
  within one runtime. (v2.0.0 never judged a deadline by its date.)
- One fixed UTC offset per run: no daylight saving, no holidays.
- Two clocks in one ledger: durations are judged on the tick, dates on
  `as_at`, so the ledger order is not wall-clock order.
- Durations run on the step clock, where every applied act also costs one
  minute: five acts inside a "5 minutes" window violate it with no time
  passing (as in v2.0.0).
- Strict burdens with a date deadline are not judged: the clock never
  violates a strict burden, and `declare_violation()` refuses any deadline
  containing a date. (v2.0.0 refused a date with no unit word, but
  accepted `"by 2026-11-30 end of day"` as 30 days after activation.)
- The verifier does not model date deadlines.
- An episode that concludes before the date leaves a date burden open: it
  is never violated by episode conclusion. (In v2.0.0 a date deadline with
  no unit word, in an opted-in group, was violated when its episode
  concluded.)
- `as_at` appears in the ledger only in a violation's effect: a check that
  violates nothing leaves no record of the `as_at` it used.
- A date mixed with other numbers is not measured (v2.0.0 enforced
  `"within 5 days of 2026-11-30"` as 5 days and `"by 2026-11-30 end of
  day"` as 30 days after activation).
- A deadline with several durations is measured by its first one only, as
  in v2.0.0 (`"2 weeks and 3 days"` is 2 weeks); 2.1.0 warns.

**Comparisons (2.1.0):**
- Reported values are asserted by the caller and trusted as given; the
  toolchain records the text it compared, not where it came from. (v2.0.0
  had no comparison: `precondition: "x" >= 5` did not parse.)
- The verifier assumes every precondition holds. For a strict burden whose
  discharging action has a precondition, `compelled` can be true while the
  engine refuses the discharge. This is so in v2.0.0 for plain
  preconditions; 2.1.0 states it (`[W-strict-precondition]`,
  `assumes_preconditions`) and does not close it.
- Step preconditions are not enforced: in v2.0.0 a step with a failing
  plain precondition, or with its fact missing, proceeds; 2.1.0 is the
  same, and refuses a comparison in a step (`comparison-in-step`).
- A plain precondition passes on any truthy fact, including the strings
  `"false"`, `"no"` and `"0"`, as in v2.0.0.
- Envelopes: v2.0.0 accepted an initial value outside its envelope, or of
  another kind, unchecked; 2.1.0 refuses it (`envelope-membership`).
  Amounts did not parse in v2.0.0.
- 2.2.0 adds `==` and `!=`, and date, instant and duration limits (2.1.0
  had neither). A policy limit is its initial value (values are
  read-only). Options have no order: a policy of an options type is
  compared with `==` and `!=` only, and there is no option literal. There
  are no string or boolean limits.
- Facts must be text; a JSON number is refused as not established.

**Standing duties (2.1.0):**
- v2.0.0 cannot express a standing duty: `standing keeps: …` is a syntax
  error. A duty "for the term of the contract" could be written only as a
  burden with a prose deadline, which the v2.0.0 engine never violates
  (`[W-24]` warns), which `discharge_burden()` ends, and whose discharge the
  verifier offers at any step. 2.1.0 adds standing duties, and withholds
  the verifier's claims about them instead of modelling them.
- Reported values are asserted by the caller; kept means kept at the
  moments checked, and nothing runs a check on its own.
- A term end by date needs a clock; one fixed UTC offset.
- Not supported: a term given as a duration, declaring a breach, ending a
  term by community conclusion.

**Token events, violation records and refused attempts (2.3.0):**
- Engine only: the verifier does not model token events, violation records
  or refused attempts (rows R20 to R25 of
  [ENGINE_VERIFIER_PARITY.md](ENGINE_VERIFIER_PARITY.md)); a declared
  breach of a permit or embargo changes no token and no Kripke world.
- Whether a token was in force at an occurrence is read from the token
  events; a history that does not reproduce the current state gives
  "unknown", and the declaration is accepted with a warning.

**Closed and pended burdens:**
- `effect transfer` moves a burden only while it is active, pending or
  claimable. A discharged, superseded, violated or lapsed burden stays with
  its holder: the act succeeds, and the record has the line `transfer 'X'
  had no effect: 'H' holds it <state>`. This includes a burden the same act
  discharges. Permits and embargoes move in any state. The hybrid verifier
  still moves the holder of a finished burden (row R35 of
  [ENGINE_VERIFIER_PARITY.md](ENGINE_VERIFIER_PARITY.md))
- `discharge_burden()` leaves a violated or superseded burden as it is (see
  "Recording work from outside" above). With two copies of one burden, the
  verifier still keeps one state for the name, so it can read the burden as
  discharged while one holder's copy is violated (row R39 of
  [ENGINE_VERIFIER_PARITY.md](ENGINE_VERIFIER_PARITY.md); open finding in
  [CONCEPTS_INDEX.md](CONCEPTS_INDEX.md))
- Re-activating a pended burden restarts its duration deadline, so an actor
  who may perform both `effect pend` and `effect activate` can postpone a
  violation indefinitely; a pend that keeps the remaining time is not built.
  This is an open finding in [CONCEPTS_INDEX.md](CONCEPTS_INDEX.md).

**Found by running contract clauses (v2.0.0 and 2.1.0):**

Procurement and contract clauses (a Contractor, a Principal) were written
as small specifications and played through the Runtime on v2.0.0 and on
2.1.0. Each code block below is an excerpt from a specification that
parsed and validated with its scaffolding (parties, role fillers, the
community); it is not a complete specification. Where a result is the
same on both versions, it says so. Re-run on 2.2.0, every clause gives the
same results as on 2.1.0.

- **`effect destroy` acts on burdens only.** v2.0.0 and 2.1.0, the same:
  aimed at a permit or an embargo, the action returns ok, the token stays
  active, the ledger has no effect line and the validator gives no
  warning. On a permit it does nothing whether or not the permit has
  expired. After `endSiteAccess` the permit's action still runs; after
  `liftRemovalEmbargo` the embargo still blocks. Aimed at a burden, it ends
  it, but the ledger reads `discharged burden 'siteCleanupBurden'`, as if
  the work had been done.

  ```
  action endSiteAccess { actor: contractorRole effect destroy siteAccessPermit }
  action liftRemovalEmbargo { actor: contractorRole effect destroy equipmentRemovalEmbargo }
  action cancelCleanup { actor: contractorRole effect destroy siteCleanupBurden }
  ```

- **`effect create` grants the token active.** v2.0.0 and 2.1.0, the same:
  whatever state the token was declared with, it is created active and its
  trigger is ignored, so its deadline counts from creation. Below, with the
  defect never reported, `fixDefect` was violated two hours after the work
  order (`elapsed 122 >= deadline 120 steps`). Reported 61 minutes after
  the work order, it was violated at minute 123 (`elapsed 123 >= deadline
  120 steps`), only 62 minutes after the report. A token that must wait for
  an event has to be held by its party from the start of the run. Since
  2.4.0 it may instead be granted at a role fill: `on_join R transfer T`
  grants T in its declared state when an action's `effect fill R with X`
  fills R (see "Filling a role by an action").

  ```
  burden fixDefect {
      for_action: "repairDefect"
      state: pending
      deadline: "2 hours"
      triggered_by: defectReported
  }

  action issueWorkOrder { actor: principalRole effect create fixDefect to contractorRole }
  ```

  2.1.0 only: a standing duty created this way is active and judged from
  creation, so a check before its trigger can breach it. Its `ends_at` and
  `ended_by` still end it.

  ```
  action issueWorkOrder { actor: principalRole effect create keepLiabilityCover to contractorRole }
  ```

- **`for <role>` is not checked.** v2.0.0 and 2.1.0, the same: in
  `requires_permit p for r` the `for r` part is parsed and stored, but the
  engine checks the performer's own permit. With the permit held by the
  Principal, the Contractor's action below is refused (`required permit
  'subcontractApproval' not held by actor`); held by the Contractor, it
  runs. An undeclared role name is accepted without warning.
  `inhibited_by_embargo e for r` parses through the same rule; only the
  `requires_permit` form was run.

  ```
  action subcontractWork {
      actor: contractorRole
      requires_permit subcontractApproval for principalRole
  }
  ```

- **The contents of a `conditional_action` are not read.** v2.0.0 and
  2.1.0, the same: it is parsed and its token names are resolved, but
  nothing reads it (engine, validator, Kripke model, reasoner). It sits in
  a role beside actions, not inside one. Below, the ordinary action
  `subcontractWork` (declared beside it with no `requires_permit`) runs
  without the permit, and `subcontractWithApproval` can itself be
  performed as an undeclared, unrestricted action. Write the rule as an
  ordinary action with `requires_permit`.

  ```
  conditional_action subcontractWithApproval {
      actor: contractorRole
      requires_permit subcontractApproval
  }
  ```

- **An act carries no time.** v2.0.0 never judged a deadline by its date.
  2.1.0 judges a date deadline only at a check, against its `as_at`; an act
  carries no wall-clock time. A delivery made after the due moment but
  before the next check is recorded as `discharged burden
  'deliverReport'`, and the later check reports nothing: the late act
  counts as on time.

  ```
  deadline: "by 2027-06-30"
  ```

- **A standing duty's breach is reported once.** v2.0.0 cannot express a
  standing duty. In 2.1.0 the first breach makes the duty violated; later
  checks, with a bad or a good value, add nothing, and the API's
  `standing` list no longer includes it (`standing=[]`).

  ```
  burden keepLiabilityCover {
      standing
      keeps: "public liability cover" >= MinimumLiabilityCover
      ends_at: ContractEnd
      ended_by: contractCompleted
      state: pending
      triggered_by: contractAwarded
  }
  ```

- **A term-ending event that fires before the duty starts is forgotten.**
  v2.0.0 cannot express a standing duty. In 2.1.0, with the duty above,
  `contractCompleted` fired before `contractAwarded` changes nothing; at
  the award the duty becomes active, and a later check with a low value
  breaches it although the contract was already completed.

- **Values must be in the exact notation.** v2.0.0 has no comparison
  (`precondition: "x" >= 5` does not parse). In 2.1.0 a value written in
  any other form is never compared. In a precondition the act is refused
  as not established: `"25000000"` gives `precondition not established:
  'public liability cover' reported 25000000: not an amount value`, and
  `"25000000 NZD"` is refused for its currency. In a standing duty the
  check gives "not judged", never a breach: `"8.5"`, `"0.085"` and `"10 %"`
  each give `'subcontract share' reported <value>: not a percentage
  value`.

  ```
  precondition: "public liability cover" >= MinimumLiabilityCover
  keeps: "subcontract share" <= MaximumSubcontractShare
  ```

- **A date written in words is not enforced.** v2.0.0 and 2.1.0, the same:
  the deadline below is accepted with two warnings and is never violated
  (the step clock was run to 100000 minutes on both; on 2.1.0 a check with
  an `as_at` in July also reports nothing, not even "not judged"). The
  2.1.0 date warnings do not fire, because the text has no `YYYY-MM-DD`
  date. Write `"by 2027-06-30"`.

  ```
  deadline: "by 30 June 2027"
  ```

  The two warnings, on both versions:
  - `[W-24] Eventual burden 'deliverReport' has no enforceable deadline
    ('by 30 June 2027') and no episode-conclusion path: it is never
    violated, at runtime or in the verifier. Give it a deadline with a
    time unit, or put it in a satisfaction group whose community opts in
    with on_objective_achieved. (§6.4.3, §7.8.7)`
  - `[W-25] Burden 'deliverReport' has deadline 'by 30 June 2027': it
    contains a number but no recognised time unit (second, minute, hour,
    day, week, month, year), so the number is ignored and the deadline is
    never measured, at runtime or in the verifier. Write the unit out,
    e.g. "2 hours". (§6.4.3, §7.8.7)`

- **The suggested deadline scale misses a burden granted by `holds`.**
  v2.0.0 and 2.1.0, the same: for the burden below, held by the Contractor
  through `holds`, `el_kripke.suggest_deadline_scale(spec, 10)` returns 1,
  because the suggestion reads only spec-level obligation descriptors and
  this burden has none. At k = 1, after the incident,
  `GET /obligations/notifySafetyIncident/status` gives `compelled: false`,
  `detectable: true` and `status: "not resolved within horizon"`. With
  `deadline_scale=160` set by hand, it gives a counterexample that ends
  with the burden violated.

  ```
  burden notifySafetyIncident {
      for_action: "notifyIncident"
      state: pending
      deadline: "24 hours"
      triggered_by: safetyIncident
      discharge_mode: eventual
  }
  ```

**Grammar (known textX/arpeggio issues):**
- FederationDecl uses per-line `member:` declarations (not comma list)
  due to arpeggio cross-reference list resolution bug
- DomainDecl uses `controlled_object:` per line for same reason
- Boolean flags use `key: true` style (absence = false); `key: false`
  is not valid syntax — simply omit the flag

---

## CLI Quick Reference

```bash
# Parse and validate a specification
python el_parser.py my_spec.el

# Trace accountability chain
python el_reasoner.py my_spec.el "obligation text here"

# Detect policy conflicts
python el_reasoner.py my_spec.el --policy-conflicts

# Run Kripke modal verification (Layer 4 — full Annex C)
python el_kripke.py                        # synthetic consent scenario (standalone)

# In Python — full Layer 4 pipeline
# from el_parser import parse
# from el_kripke import build_kripke_model
# km = build_kripke_model(parse("consent_scenario.el").model)
# km.check_obligation("seekConsentObligation").render()   # §C.2 AF
# km.ranked_reachable(km.initial)                         # §C.3 utility
# km.render_recommended_path()                            # §C.4 BDI planner

# Run the worked example
python el_parser.py example.el
python el_reasoner.py example.el "Process all customer payments within SLA"
```

---

## Dependencies

```bash
pip install textX   # version 4.3.0 confirmed working
```

No other dependencies beyond the Python standard library.
