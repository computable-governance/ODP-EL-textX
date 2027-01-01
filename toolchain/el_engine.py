"""
el_engine.py
============
Stateless governance engine (Layer 3) operating directly over el_domain.py
objects produced by el_parser.py.

Seven-step execution pipeline (CLAUDE.md §7.1):
  1. Expiry          — identify tokens past deadline  (informational; real
                       clock requires caller to manage tick-to-deadline mapping)
  2. Initiator       — actor must appear in state.actors
  3. Discharge key   — identify burdens this action discharges:
                       a) explicit DeonticEffect(destroy, burden) in grammar action
                       b) burden.for_action == action_name  (informational match),
                          unless the burden declares discharged_by (AM-113)
                       c) burden.discharged_by event == action's emits event (AM-22),
                          whoever holds the burden (AM-113); a) and b) only for
                          burdens the actor holds
  4. Preconditions   — grammar precondition strings checked against facts dict;
                       absent key → blocked  (fail-safe, not fail-open — see §7.3)
  5. Embargo sweep   — active embargo held by the actor that covers this
                       action → blocked (coverage: _embargo_coverage(), AM-102)
  6. Permit check    — DeonticRequirement(requires_permit) must be held by actor
     6b. Role fills  — each `effect fill R with X` of the action must be
                       allowed (2.4.0-3, §7.8.2); check only
  7. Effect application — role fills, then DeonticEffect operations + burden
                       discharge transitions

Standard reference: ISO/IEC 15414:2015 §6.4, §6.6, §7.8, §7.10
"""

from __future__ import annotations

import math
import re
from decimal import Decimal
from datetime import date, datetime, timedelta, timezone
from fractions import Fraction
from dataclasses import dataclass, field, replace
from typing import Any, Dict, FrozenSet, List, NamedTuple, Optional, Set, Tuple


# ── Runtime types ─────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class TokenInstance:
    """Runtime instance of a deontic token held by one actor."""
    token_name: str
    kind: str                       # 'burden' | 'permit' | 'embargo'
    holder: str                     # actor name
    state: str                      # 'active' | 'pending' | 'discharged' | 'violated' | 'superseded'
                                     # | 'claimable' | 'lapsed'  (AM-62 — see DN_003)
                                     # | 'expired'  (2.5.0-1: permits only)
                                     # NOTE: 'superseded' has two unrelated live meanings:
                                     # (1) a Permit that lost governance to an Embargo via
                                     #     revoke_authorization() (AM-31); (2) AM-57: a Burden
                                     #     sibling in an any_discharged TokenGroup, relieved
                                     #     because another member discharged. Same word,
                                     #     different mechanisms — do not conflate.
                                     # NOTE: 'lapsed' is distinct from 'superseded':
                                     # a lapsed sibling made no decision and was overtaken by a
                                     # peer CLAIMING first; superseded fires on a peer's
                                     # DISCHARGE. Do not conflate these either.
                                     # NOTE: 'expired' means a permit's time ran out, written
                                     # by check_live_violations(); it is not 'lapsed', and not
                                     # the verifier's ObligationState.EXPIRED (never produced).
    discharge_mode: str             # 'eventual' | 'strict'
    priority: str                   # 'critical' | 'high' | 'normal' | 'low'
    granted_at_tick: int            # tick at which this instance was created; required, no
                                     # default -- see docs/CONCEPTS_INDEX.md, discharge_mode:
                                     # strict finding's convergence addendum (2026-08-20)
    deadline: Optional[str] = None
    for_action: Optional[str] = None  # informational — see AM-01
    activated_at_tick: Optional[int] = None  # granted_at_tick is kept unchanged as grant
                                     # provenance; this field records activation.
                                     # Burden or embargo (AM-100): the tick of its latest
                                     # activation by an event trigger or `activate` effect,
                                     # overwritten by each restore; None means no such
                                     # activation since grant. A burden's deadline counts
                                     # from here -- see _activation_tick().
                                     # Permit (2.5.0-1): the tick of its first activation,
                                     # never overwritten. None on an active permit means
                                     # active since grant; None in any other state means it
                                     # has never been active -- see _permit_clock_start().


@dataclass(frozen=True)
class ActorState:
    """An actor enrolled in the community, optionally filling a named role."""
    actor_name: str
    role_name: Optional[str] = None
    community_tag: str = ""   # AM-25: domain name the actor belongs to


@dataclass(frozen=True)
class WorldState:
    """
    Immutable snapshot of governance state.
    Derive next state via with_tokens() / with_tick(); never mutate in place.
    """
    tokens: Tuple[TokenInstance, ...]
    actors: Tuple[ActorState, ...]
    tick: int = 0
    # AM-104: one (response name, violated token name, holder, granted_at_tick)
    # entry per ViolationResponse fired, keyed per violated token instance —
    # fire_violation_responses()'s once-only marker. See that function.
    # 2.3.0-4: for a violation record, (response name, rule, violator,
    # behaviour, occurred_at), five items, so never equal to an instance key;
    # 2.3.0-7: the record's occurrence, without its source.
    responded: FrozenSet[Tuple[Any, ...]] = frozenset()
    # 2.1.0-3: each top-level Policy's value, (policy name, value text)
    # sorted by name (policy_value_text()). Seeded read-only from
    # initial_value by initial_state(spec) and Runtime; nothing sets it and
    # nothing in the engine or verifier reads it yet.
    policy_values: Tuple[Tuple[str, str], ...] = ()
    # 2.3.0-2: every violation record made so far (declare_breach(); 2.3.0-8
    # refused attempts in advance()), in order; the same objects as the
    # ledger's records. Read by the identity check and
    # fire_violation_responses(); no verifier reads it.
    violation_records: Tuple["ViolationRecord", ...] = ()

    # 2.1.0-3: replace() carries every other field, policy_values included.
    def with_tokens(self, tokens) -> "WorldState":
        return replace(self, tokens=tuple(tokens))

    def with_tick(self, tick: int) -> "WorldState":
        return replace(self, tick=tick)

    def with_responded(self, responded) -> "WorldState":
        return replace(self, responded=frozenset(responded))

    def with_violation_records(self, records) -> "WorldState":
        return replace(self, violation_records=tuple(records))

    def policy_value(self, name: str) -> Optional[str]:
        """2.1.0-3: the policy's value text, or None."""
        return dict(self.policy_values).get(name)


@dataclass(frozen=True)
class TransitionRecord:
    """Append-only ledger entry produced by one advance() call."""
    tick: int
    actor_name: str
    action_name: str
    outcome: str                        # 'ok' | 'blocked' | 'violation'
    discharged: Tuple[str, ...]         # burden names discharged
    effects: Tuple[str, ...]            # human-readable effect log
    violations: Tuple[str, ...]         # violation names (if outcome == 'violation')
    reason: Optional[str] = None        # set when outcome == 'blocked'
    fired_responses: Tuple[str, ...] = ()  # ViolationResponse names fired (fire_violation_responses() only)
    token_events: Tuple["TokenEvent", ...] = ()  # each change to a token instance (_token_events())
    blocked_by: Optional["TokenRef"] = None      # the token that refused the act (blocked records)
    violation_records: Tuple["ViolationRecord", ...] = ()  # violations this act records (2.3.0-2)


@dataclass(frozen=True)
class TokenEvent:
    """One change to one token instance, made by the act its record records.

    An instance is identified by (token_name, token_kind, holder,
    granted_at_tick); TokenInstance has no id of its own, so two instances
    with the same four values are matched in list order."""
    event: str                  # 'granted' | 'removed' | the new state ('active',
                                # 'pending', 'discharged', 'violated', 'superseded', ...)
    token_name: str
    token_kind: str             # 'burden' | 'permit' | 'embargo'
    holder: str
    granted_at_tick: int
    from_state: Optional[str]   # None for 'granted'
    to_state: Optional[str]     # None for 'removed'
    tick: int                   # the record's tick
    by: str                     # the record's actor_name; 'model' for a runtime's build record
    cause: str                  # why: 'initial', 'action', 'event', 'revocation', ...
    cause_ref: Optional[str] = None  # the name the cause refers to


@dataclass(frozen=True)
class TokenRef:
    """The token that refused an act: its holder's instance, or, for a
    permit never held, state and granted_at_tick None."""
    token_name: str
    token_kind: str
    holder: str
    state: Optional[str]
    granted_at_tick: Optional[int]


@dataclass(frozen=True)
class ViolationRecord:
    """2.3.0-2: one violation of a permit or embargo, recorded as an event
    (§6.3.8, §7.8.6); no token changes state. A burden's violation stays its
    token's state ('violated'), and no record of kind 'burden' is made yet.
    Principals and the rule's authority are not stored: they are read from
    the delegation chain and the token events."""
    rule: str                  # the token; for permit_requirement, the permit type
    kind: str                  # 'burden' | 'permit' | 'embargo' | 'permit_requirement'
    violator: str              # an enterprise object, never a role
    behaviour: str             # the action concerned
    declared_by: str
    occurred_at: int           # a tick (the wall-clock mapping is a later item)
    declared_at: int           # a tick
    source: str = "declared"   # 'declared' | 'refused_attempt' (advance(), 2.3.0-8)
    rule_holder: Optional[str] = None   # the violated token's holder; None for a requirement
    warnings: Tuple[str, ...] = ()      # e.g. history unknown

    @property
    def occurrence(self) -> Tuple[str, str, str, int]:
        """2.3.0-7: what happened, whoever recorded it; a response fires once
        per occurrence."""
        return (self.rule, self.violator, self.behaviour, self.occurred_at)

    @property
    def identity(self) -> Tuple[str, str, str, int, str]:
        """One record: the occurrence and its source (2.3.0-7). Recording it
        again is refused; a declaration of an occurrence recorded as a refused
        attempt is a second record."""
        return self.occurrence + (self.source,)


@dataclass(frozen=True)
class LiveEvaluation:
    """A runtime-synthesized Evaluation fact (DN_005 §3 Option C) —
    the live-path counterpart to a spec-declared Evaluation element.
    A caller passes it to one advance() call, and it is scoped to that
    call — not persisted across calls. claim() and decline() build none:
    they do not call advance().
    Only result_code == "accept" folds into advance()'s
    accept_evaluations gating set; a "reject" fact has no gating
    effect, mirroring a spec-declared reject Evaluation's existing
    no-op behavior (DN_003 §5.3, verified in
    test_live_reject_evaluation_is_a_no_op)."""
    token_name: str
    actor_name: str
    result_code: str  # "accept" | "reject"
    tick: int


# ── Internal helpers ──────────────────────────────────────────────────────────

def _find_action(spec, action_name):
    """Return (Action, Role) matching action_name across all communities, or (None, None).

    Object processor P3 dissolves role.items into role.actions (and empties
    role.items), so role.actions is the correct post-parse attribute.
    Also searches Domain and Federation elements in addition to Community.
    """
    for el in spec.elements:
        if type(el).__name__ not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            for action in getattr(role, "actions", []):
                if action.name == action_name:
                    return action, role
    return None, None


def _declaring_roles(spec, action_name: str) -> Set[str]:
    """AM-114: the Roles whose bodies declare an Action named action_name,
    across every Community/Domain/Federation (§7.8.2: the constraints of
    the behaviour identified by a role become constraints on the object
    fulfilling it). Empty for an undeclared action."""
    roles: Set[str] = set()
    for el in spec.elements:
        if type(el).__name__ not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            if any(a.name == action_name for a in getattr(role, "actions", [])):
                roles.add(role.name)
    return roles


def _actor_roles(state: "WorldState", actor_name: str) -> Set[str]:
    """AM-114: the roles actor_name fills (one ActorState per role filled)."""
    return {a.role_name for a in state.actors
            if a.actor_name == actor_name and a.role_name}


def _role_refusal(spec, state: "WorldState", actor_name: str,
                  action_name: str) -> Optional[str]:
    """AM-114: the refusal reason when actor_name fills none of the roles
    declaring action_name; None when it fills one, or when no role
    declares the action."""
    declaring = _declaring_roles(spec, action_name)
    if not declaring or declaring & _actor_roles(state, actor_name):
        return None
    return (f"actor '{actor_name}' does not fill role "
            f"{' or '.join(repr(r) for r in sorted(declaring))}, "
            f"which declares action '{action_name}'")


def _excluded_roles(spec) -> Dict[str, Set[str]]:
    """2.4.0-3: role name -> the roles its assignment_policy excludes
    (`excludes_role`, §7.6.2, §7.8.2 NOTE 5), across every Community and
    Federation. The other assignment rules are not read."""
    index: Dict[str, Set[str]] = {}
    for el in spec.elements:
        if type(el).__name__ not in ("Community", "Federation"):
            continue
        for policy in getattr(el, "assignment_policies", []) or []:
            for rule in policy.rules:
                if type(rule).__name__ == "ExcludesRoleRule":
                    index.setdefault(policy.role_name, set()).add(rule.excluded_role_name)
    return index


def _role_fill_refusal(spec, state: "WorldState", fills) -> Optional[str]:
    """2.4.0-3: advance() Step 6b. The refusal reason for the first of an
    action's role fills that may not be applied, or None. Each fill is
    judged against the state, the specification's `fills` statements and
    the act's earlier fills: the role is declared in exactly one Community
    or Federation, matched by name; at most one object fills it, and no
    object fills it again (§7.8.2); the filler fills no role that the new
    role's assignment_policy excludes, nor one whose policy excludes the
    new role (§7.8.2 NOTE 5)."""
    filled: List[Tuple[str, str]] = [
        (a.actor_name, a.role_name) for a in state.actors if a.role_name
    ] + role_fillers(spec)
    excludes = _excluded_roles(spec)
    for fill in fills:
        role, filler = fill.role.name, fill.filler.name
        homes = [el.name for el in spec.elements
                 if type(el).__name__ in ("Community", "Federation")
                 and any(r.name == role for r in getattr(el, "roles", []))]
        if len(homes) > 1:
            return (f"role '{role}' is declared in more than one community "
                    f"({', '.join(repr(h) for h in homes)})")
        if not homes:
            return f"role '{role}' is not declared in a community"
        holders = [a for a, r in filled if r == role]
        if filler in holders:
            return f"'{filler}' already fills role '{role}'"
        if holders:
            return f"role '{role}' is already filled by '{holders[0]}'"
        for other in sorted({r for a, r in filled if a == filler}):
            if other in excludes.get(role, ()):
                return (f"'{filler}' fills '{other}', which the assignment "
                        f"policy of '{role}' excludes")
            if role in excludes.get(other, ()):
                return (f"'{filler}' fills '{other}', whose assignment "
                        f"policy excludes '{role}'")
        filled.append((filler, role))
    return None


def _declaration_actions(spec) -> Dict[str, List[Any]]:
    """AM-115: burden name -> the role Actions that declare it violated
    (`declares_violation_of`, §6.6.5), across every Community/Domain/
    Federation, in declaration order."""
    index: Dict[str, List[Any]] = {}
    for el in spec.elements:
        if type(el).__name__ not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            for action in getattr(role, "actions", []):
                for tok in getattr(action, "declares_violation_of", []) or []:
                    index.setdefault(tok.name, []).append(action)
    return index


def _declaration_action_names(spec) -> Set[str]:
    """AM-115: names of the Actions that are declarations."""
    return {a.name for actions in _declaration_actions(spec).values() for a in actions}


def _embargo_naming_actions(spec) -> Dict[str, Set[str]]:
    """AM-102: embargo name -> the role Actions that declare
    `inhibited_by_embargo` on it (§6.4.6). Rule 1 of _embargo_coverage();
    also read by the validator's [W-18]. Role Action bodies only."""
    named: Dict[str, Set[str]] = {}
    for el in getattr(spec, "elements", []):
        if type(el).__name__ not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            for action in getattr(role, "actions", []):
                for req in getattr(action, "deontic_requirements", []):
                    if req.kind == "inhibited_by_embargo" and req.token:
                        named.setdefault(req.token.name, set()).add(action.name)
    return named

def _embargo_coverage(spec) -> Dict[str, Optional[FrozenSet[str]]]:
    """AM-102: embargo name -> the actions it covers, or None for every action.

    One rule, shared by the engine's Step 5, el_api's available-actions and
    the Kripke verifier's embargo guards (§6.4.6: the Action declares what
    inhibits it):
      1. if any role Action declares `inhibited_by_embargo E`, E covers
         exactly those Actions — its for_action does not affect blocking
         (the validator's [W-18] flags a for_action outside that set);
      2. else, if E has a for_action, E covers that action (fallback);
      3. else E is general and covers every action of its holder.
    ConditionalAction.inhibited_by is not read (see the CONCEPTS_INDEX
    finding on ConditionalAction). Top-level embargo DeonticTokens only,
    the same lookup token_from_spec() uses.
    """
    named = _embargo_naming_actions(spec)
    coverage: Dict[str, Optional[FrozenSet[str]]] = {}
    for el in getattr(spec, "elements", []):
        if type(el).__name__ != "DeonticToken" or el.kind != "embargo":
            continue
        if el.name in named:
            coverage[el.name] = frozenset(named[el.name])
        elif getattr(el, "for_action", None):
            coverage[el.name] = frozenset({el.for_action})
        else:
            coverage[el.name] = None
    return coverage


def _embargo_covers(
    coverage: Dict[str, Optional[FrozenSet[str]]],
    embargo_name: str,
    for_action: Optional[str],
    action_name: str,
) -> bool:
    """AM-102: True iff the embargo covers action_name under _embargo_coverage().
    An embargo not declared in the spec falls back to its own for_action
    (None = every action), the pre-AM-102 rule."""
    if embargo_name in coverage:
        covered = coverage[embargo_name]
    else:
        covered = frozenset({for_action}) if for_action else None
    return covered is None or action_name in covered


def _actor_holds_permit(state: WorldState, actor_name: str, token_name: str) -> bool:
    """2.5.0-1: the actor can use the permit now (_permit_usable())."""
    return any(
        t.holder == actor_name
        and t.token_name == token_name
        and t.kind == "permit"
        and _permit_usable(t, state.tick)
        for t in state.tokens
    )


def _transition(tok: TokenInstance, new_state: str) -> TokenInstance:
    """Every change of an existing instance's state passes through here.
    2.5.0-1: a permit with no stamp that leaves 'active' has been active
    since grant, so it takes its grant tick as its stamp; afterwards a
    permit that is not active and has no stamp has never been active."""
    activated_at_tick = tok.activated_at_tick
    if (tok.kind == "permit" and activated_at_tick is None
            and tok.state == "active" and new_state != "active"):
        activated_at_tick = tok.granted_at_tick
    return TokenInstance(
        token_name=tok.token_name,
        kind=tok.kind,
        holder=tok.holder,
        state=new_state,
        discharge_mode=tok.discharge_mode,
        priority=tok.priority,
        granted_at_tick=tok.granted_at_tick,
        deadline=tok.deadline,
        for_action=tok.for_action,
        activated_at_tick=activated_at_tick,
    )


def _activate(tok: TokenInstance, tick: int) -> TokenInstance:
    """AM-100: pending -> active, stamping activated_at_tick so the
    token's deadline counts from now rather than from its grant. The
    live-engine counterpart of the static Kripke builder's
    World.activation_steps (AM-99a part 1).

    2.5.0-1: a permit keeps a stamp it already has, so its clock runs on
    from its first activation; with no stamp it was never active, and
    this is its first activation."""
    activated = _transition(tok, "active")
    if tok.kind == "permit" and tok.activated_at_tick is not None:
        return activated
    return replace(activated, activated_at_tick=tick)


def _activation_tick(tok: TokenInstance) -> int:
    """AM-100: the tick a token's deadline counts from — its activation
    tick if it was activated after grant, otherwise its grant tick."""
    return tok.granted_at_tick if tok.activated_at_tick is None else tok.activated_at_tick


def _permit_clock_start(tok: TokenInstance) -> Optional[int]:
    """2.5.0-1: the tick a permit's clock runs from — its first activation,
    or its grant tick if it has been active since grant. None if it has
    never been active: it has no clock. Permits only; a burden's deadline
    counts from _activation_tick()."""
    if tok.activated_at_tick is not None:
        return tok.activated_at_tick
    return tok.granted_at_tick if tok.state == "active" else None


def _permit_elapsed(tok: TokenInstance, tick: int) -> bool:
    """2.5.0-1: the permit's time has elapsed at `tick`, whether or not it is
    active. Elapsed means the instance's deadline is a duration with a
    measurable magnitude and the tick has reached that many ticks from its
    clock start. A date deadline, a deadline with no magnitude, no deadline
    and no clock never count as elapsed. Reads the instance only and writes
    nothing."""
    if _has_date_shape(tok.deadline) or not _has_deadline_magnitude(tok.deadline):
        return False
    start = _permit_clock_start(tok)
    return start is not None and tick - start >= _parse_deadline_steps(tok.deadline)


def _permit_usable(tok: TokenInstance, tick: int) -> bool:
    """2.5.0-1: the permit is active and its time has not elapsed at `tick`
    (_permit_elapsed()). Reads the instance only and writes nothing."""
    return tok.state == "active" and not _permit_elapsed(tok, tick)


def _reassign_holder(tok: TokenInstance, new_holder: str) -> TokenInstance:
    """AM-81: field-by-field reconstruction with only holder changed —
    same shape as the inline `transfer` DeonticEffect handler (~line 689),
    just a single field instead of every field."""
    return TokenInstance(
        token_name=tok.token_name,
        kind=tok.kind,
        holder=new_holder,
        state=tok.state,
        discharge_mode=tok.discharge_mode,
        priority=tok.priority,
        granted_at_tick=tok.granted_at_tick,
        deadline=tok.deadline,
        for_action=tok.for_action,
        activated_at_tick=tok.activated_at_tick,
    )


# ── Comparisons (2.1.0-12) ───────────────────────────────────────────────────
#
# A Comparison compares a value the caller reports on the act (facts, as
# text) with a limit: a number, percentage or amount literal, or a Policy at
# its value (its typed initial_value; policy values are read-only). The DSL
# compares typed values; it does not compute. Amounts are compared only
# within one currency, never converted. 2.2.0-5: a date, instant or
# duration limit too: dates by calendar day, instants by moment, durations
# in minutes (the deadline unit table: a 30-day month, a 365-day year). A
# date is never compared with an instant. 2.2.0-12: a Policy of an options
# type as the limit, with == and != only: the reported text is one of the
# options, compared by name.

_REPORTED_TEXT_MAX = 100
_NUMBER_TEXT = r"-?[0-9]+(?:\.[0-9]+)?"
_NUMBER_TEXT_RE = re.compile(_NUMBER_TEXT)
_PERCENTAGE_TEXT_RE = re.compile(rf"({_NUMBER_TEXT})%")
_AMOUNT_TEXT_RE = re.compile(rf"({_NUMBER_TEXT}) ([A-Z]{{3}})")
# 2.2.0-5: a date as YYYY-MM-DD; a duration as a whole number, one space and
# a DurationUnit of the grammar (never negative).
_DATE_TEXT_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_DURATION_TEXT_RE = re.compile(
    r"([0-9]+) (minutes|minute|hours|hour|days|day|weeks|week|months|month|years|year)")
_KIND_EXAMPLE = {"number": "25000000", "percentage": "8.5%", "amount": "25000000.00 AUD",
                 "date": "2027-06-30", "instant": "2027-06-30T17:00+10:00",
                 "duration": "24 hours"}
_KIND_NOUN = {"number": "a number", "percentage": "a percentage", "amount": "an amount",
              "date": "a date", "instant": "an instant", "duration": "a duration"}


def _duration_minutes(count: int, unit: str) -> int:
    """2.2.0-5: a duration in minutes, the engine's step, through the
    deadline unit table (a 30-day month, a 365-day year). Every grammar unit
    is a whole number of minutes."""
    return count * _DEADLINE_UNIT_SECONDS[unit.rstrip("s")] // _STEP_SECONDS


def _operand(value) -> Tuple[Optional[str], Any]:
    """2.1.0-12: (kind, comparable) for a comparison limit's typed value:
    a number as Decimal, a percentage as its number, an amount as
    (number, code). 2.2.0-5: a date as a datetime.date, an instant as its
    UTC moment, a duration in minutes; (None, None) for an invalid date or
    instant (the validator's calendar-date and instant-valid report it).
    (None, None) for anything else."""
    kind = policy_value_kind(value)
    if kind == "date":
        d = _calendar_date(value.value)
        return ("date", d) if d is not None else (None, None)
    if kind == "instant":
        moment = _instant_moment(value.value)
        return ("instant", moment) if moment is not None else (None, None)
    if kind == "duration":
        return "duration", _duration_minutes(value.value, value.unit)
    if kind in ("integer", "decimal"):
        return "number", Decimal(value)
    if kind == "percentage":
        return "percentage", Decimal(value.value)
    if kind == "amount":
        return "amount", (Decimal(value.value), value.code)
    return None, None


def read_reported_value(text, kind: str, options=None) -> Tuple[Any, Optional[str]]:
    """2.1.0-12: (value, None) for a reported `text` read strictly as a
    value of `kind` ("number", "percentage", "amount"), or (None, reason).
    The whole text must match, in the 2.1.0 notation, ASCII digits, at most
    100 characters: a number as -?digits(.digits), read as an exact Decimal
    (so an integer limit accepts 20000000.50); a percentage as that number
    then '%' with no space; an amount as that number, one space and three
    upper-case letters. 2.2.0-5: a date as YYYY-MM-DD, a calendar date; an
    instant as the 2.1.0 Instant notation, with a UTC offset, valid (its UTC
    moment); a duration as a whole number, one space and a unit (minutes).
    2.2.0-12: kind "option" reads the text as one of `options`, exactly
    (case and spaces count)."""
    if kind == "option":
        if isinstance(text, str) and len(text) <= _REPORTED_TEXT_MAX and text in options:
            return text, None
        return None, f"not one of the options [{', '.join(options)}]"
    refused = (None, f"not {_KIND_NOUN[kind]} value")
    if not isinstance(text, str) or len(text) > _REPORTED_TEXT_MAX:
        return refused
    if kind == "number":
        return (Decimal(text), None) if _NUMBER_TEXT_RE.fullmatch(text) else refused
    if kind == "percentage":
        m = _PERCENTAGE_TEXT_RE.fullmatch(text)
        return (Decimal(m.group(1)), None) if m else refused
    if kind == "date":   # 2.2.0-5
        d = _calendar_date(text) if _DATE_TEXT_RE.fullmatch(text) else None
        return (d, None) if d is not None else refused
    if kind == "instant":
        moment = _instant_moment(text) if _INSTANT_RE.fullmatch(text) else None
        return (moment, None) if moment is not None else refused
    if kind == "duration":
        m = _DURATION_TEXT_RE.fullmatch(text)
        return (_duration_minutes(int(m.group(1)), m.group(2)), None) if m else refused
    m = _AMOUNT_TEXT_RE.fullmatch(text)
    return ((Decimal(m.group(1)), m.group(2)), None) if m else refused


def _shown(text: str) -> str:
    """A reported text as echoed in a reason: at most 40 characters."""
    return text if len(text) <= 40 else text[:40] + "…"


class Judgement(NamedTuple):
    """2.1.0-12: one judged comparison. value: True holds, False fails,
    None not established; text: the comparison as written in a reason."""
    value: Optional[bool]
    text: str


def judge_comparison(cmp, facts: dict) -> Judgement:
    """2.1.0-12: the value reported for cmp.fact in `facts` against the
    comparison's limit. Not established (value None), in this order: the
    fact is absent, null or "unknown"; the limit has no comparable value;
    the fact is not text; the text does not read in the limit's kind; an
    amount is in another currency. 2.2.0-2: == and != are exact (Decimal)
    equality, so 5.0 == 5 holds and 10.00% != 10% fails. 2.2.0-12: a Policy
    limit of an options type is judged by _judge_option()."""
    fact, op = cmp.fact, cmp.op
    policy = getattr(cmp, "policy", None)
    typed = getattr(policy, "initial_value", None) if policy is not None else cmp.literal
    kind, limit = _operand(typed)
    limit_text = policy_value_text(typed) if typed is not None else ""
    if policy is not None:
        limit_text = f"{limit_text} ({policy.name})" if typed is not None else policy.name
    raw = facts.get(fact)

    if raw is None or raw == "unknown":
        return Judgement(None, f"'{fact}' not reported")
    options = policy_options(policy) if policy is not None else None
    if options is not None:   # 2.2.0-12
        return _judge_option(cmp, typed, options, raw, limit_text)
    if kind is None:
        return Judgement(None, f"'{fact}': limit {limit_text} has no comparable value")
    if not isinstance(raw, str):
        return Judgement(None, f"'{fact}' reported a value of type {type(raw).__name__}, not text; "
                               f"send text, e.g. \"{_KIND_EXAMPLE[kind]}\"")
    value, reason = read_reported_value(raw, kind)
    if value is None:
        return Judgement(None, f"'{fact}' reported {_shown(raw)}: {reason}")
    if kind == "amount":
        (value, code), (limit, limit_code) = value, limit
        if code != limit_code:
            return Judgement(None, f"'{fact}' reported {raw}: currency {code}, not "
                                   f"{limit_code}; amounts are compared only within one currency")
    holds = {">=": value >= limit, "<=": value <= limit,
             ">": value > limit, "<": value < limit,
             "==": value == limit, "!=": value != limit}[op]
    return Judgement(holds, f"'{fact}' {raw} {op} {limit_text}")


def _judge_option(cmp, typed, options, raw, limit_text: str) -> Judgement:
    """2.2.0-12: judge_comparison() for a Policy limit of an options type.
    Not established, in this order: the policy's value is not one of its
    options; the operator orders (options are compared with == and !=
    only); the fact is not text; the text is not one of the options."""
    fact, op = cmp.fact, cmp.op
    if not (policy_value_kind(typed) == "name" and typed in options):
        return Judgement(None, f"'{fact}': limit {limit_text} has no comparable value")
    if op not in ("==", "!="):
        return Judgement(None, f"'{fact}': limit {limit_text} is an option; options are "
                               f"compared with == and != only")
    if not isinstance(raw, str):
        return Judgement(None, f"'{fact}' reported a value of type {type(raw).__name__}, not text; "
                               f"send text, e.g. \"{typed}\"")
    value, reason = read_reported_value(raw, "option", options)
    if value is None:
        return Judgement(None, f"'{fact}' reported {_shown(raw)}: {reason}")
    holds = (value == typed) if op == "==" else (value != typed)
    return Judgement(holds, f"'{fact}' {raw} {op} {limit_text}")


def _precondition_refusal(preconditions, facts: dict) -> Tuple[Optional[str], Tuple[str, ...]]:
    """Step 4, shared by advance() and declare_violation(): (reason, lines).
    reason is the refusal reason for `preconditions` under `facts`, or None
    when every one holds. A plain precondition holds when its fact is
    truthy. 2.1.0-12: a Comparison is judged (judge_comparison()); a false
    precondition is reported before one not established, each in declared
    order. lines: one "precondition satisfied: ..." per comparison that
    holds, for the act's effects when it is applied; plain preconditions
    add none."""
    failed, unknown, lines = [], [], []
    for precond in preconditions:
        if isinstance(precond, str):
            if not facts.get(precond):
                failed.append(f"'{precond}'")
            continue
        judged = judge_comparison(precond, facts)
        if judged.value is True:
            lines.append(f"precondition satisfied: {judged.text}")
        elif judged.value is False:
            failed.append(judged.text)
        else:
            unknown.append(judged.text)
    if failed:
        return f"precondition not satisfied: {failed[0]}", ()
    if unknown:
        return f"precondition not established: {unknown[0]}", ()
    return None, tuple(lines)


def _instance_key(tok: TokenInstance) -> Tuple[str, str, str, int]:
    return (tok.token_name, tok.kind, tok.holder, tok.granted_at_tick)


def _token_events(before, after, tick: int, by: str, cause: str,
                  cause_ref: Optional[str] = None,
                  causes: Optional[Dict[Tuple[str, str, str, int], Tuple[str, Optional[str]]]] = None,
                  ) -> Tuple[TokenEvent, ...]:
    """The token events of one act: every instance of `after` not in
    `before` is 'granted', every instance of `before` not in `after` is
    'removed' (its holder changed), and every instance whose state changed
    is an event named by its new state. Instances are matched by
    _instance_key(), in list order when a key repeats. Each event's cause
    is causes[key] when the act noted one, else (cause, cause_ref).
    Events follow `after` order; removals come last."""
    causes = causes or {}
    pool: Dict[Tuple[str, str, str, int], List[TokenInstance]] = {}
    for t in before:
        pool.setdefault(_instance_key(t), []).append(t)

    def _event(t, name, from_state, to_state):
        c, ref = causes.get(_instance_key(t), (cause, cause_ref))
        return TokenEvent(event=name, token_name=t.token_name, token_kind=t.kind,
                          holder=t.holder, granted_at_tick=t.granted_at_tick,
                          from_state=from_state, to_state=to_state, tick=tick, by=by,
                          cause=c, cause_ref=ref)

    events: List[TokenEvent] = []
    for t in after:
        matches = pool.get(_instance_key(t))
        if not matches:
            events.append(_event(t, "granted", None, t.state))
            continue
        old = matches.pop(0)
        if old.state != t.state:
            events.append(_event(t, t.state, old.state, t.state))
    for t in before:
        if t in pool.get(_instance_key(t), ()):
            pool[_instance_key(t)].remove(t)
            events.append(_event(t, "removed", t.state, None))
    return tuple(events)


def _note_causes(causes: Optional[dict], before, after, cause: str,
                 cause_ref: Optional[str] = None) -> None:
    """Record (cause, cause_ref) in `causes` for every instance changed
    between `before` and `after` (one step of an act), for _token_events().
    A later step's note replaces an earlier one: the event shows the final
    state, so its cause is the last change's."""
    if causes is None:
        return
    for e in _token_events(before, after, 0, "", cause, cause_ref):
        causes[(e.token_name, e.token_kind, e.holder, e.granted_at_tick)] = (cause, cause_ref)


def _token_ref(tok: TokenInstance) -> TokenRef:
    return TokenRef(token_name=tok.token_name, token_kind=tok.kind, holder=tok.holder,
                    state=tok.state, granted_at_tick=tok.granted_at_tick)


def _missing_permit_ref(state: WorldState, actor_name: str, permit_name: str) -> TokenRef:
    """The required permit that refused an act: the actor's latest instance
    of it (not active), or, if the actor never held it, state and
    granted_at_tick None."""
    held = [t for t in state.tokens
            if t.token_name == permit_name and t.kind == "permit" and t.holder == actor_name]
    if held:
        return _token_ref(max(held, key=lambda t: t.granted_at_tick))
    return TokenRef(token_name=permit_name, token_kind="permit", holder=actor_name,
                    state=None, granted_at_tick=None)


def _deontic_refusal(spec, state: WorldState, actor_name: str, action_name: str,
                     grammar_action=None) -> Tuple[Optional[str], Optional[TokenRef]]:
    """2.3.0-1: advance() Steps 5 and 6, shared with declare_violation():
    the refusal reason and the token behind it, or (None, None). Step 5:
    an active embargo held by the actor that covers action_name
    (_embargo_coverage()). Step 6: a permit grammar_action requires that the
    actor cannot use now (_permit_usable()); skipped when grammar_action is
    None (an undeclared action). 2.5.0-1: the reason says the time has elapsed
    when the actor has the permit active but no instance of it is usable."""
    coverage = _embargo_coverage(spec)
    for tok in state.tokens:
        if (tok.holder == actor_name
                and tok.kind == "embargo"
                and tok.state == "active"
                and _embargo_covers(coverage, tok.token_name, tok.for_action, action_name)):
            return f"active embargo '{tok.token_name}' blocks action", _token_ref(tok)
    if grammar_action is not None:
        for req in grammar_action.deontic_requirements:
            if req.kind == "requires_permit" and req.token:
                permit_name = req.token.name
                if not _actor_holds_permit(state, actor_name, permit_name):
                    # No instance is usable, so every active instance of the permit has elapsed.
                    active = [t for t in state.tokens
                              if t.holder == actor_name and t.token_name == permit_name
                              and t.kind == "permit" and t.state == "active"]
                    if active:
                        return (f"required permit '{permit_name}' time has elapsed for actor",
                                _token_ref(max(active, key=lambda t: t.granted_at_tick)))
                    return (f"required permit '{permit_name}' not held by actor",
                            _missing_permit_ref(state, actor_name, permit_name))
    return None, None


def _blocked(state: WorldState, actor: str, action: str, reason: str, tick: int,
             blocked_by: Optional[TokenRef] = None) -> Tuple[WorldState, TransitionRecord]:
    return state, TransitionRecord(
        tick=tick,
        actor_name=actor,
        action_name=action,
        outcome="blocked",
        discharged=(),
        effects=(),
        violations=(),
        reason=reason,
        blocked_by=blocked_by,
    )


def _refused_attempt(state: WorldState,
                     record: TransitionRecord) -> Tuple[WorldState, TransitionRecord]:
    """2.3.0-8: record a refusal at advance() Step 5 or 6 as a violation
    (§6.3.8): the act attempted was one the rule forbids or does not permit.
    The standard does not say that a refused attempt is a violation; this
    is a design extension that follows its definition. Rule: the blocking
    token (record.blocked_by); kind 'embargo' (Step 5) or
    'permit_requirement' (Step 6); violator the actor; behaviour the action;
    occurred_at = declared_at = the tick; declared_by 'system'; rule_holder
    the actor for an embargo, None for a requirement (as declare_breach()).
    One record per identity: a repeat at the same tick adds none. The reason
    and blocked_by are unchanged; one effect line says which."""
    ref = record.blocked_by
    kind = "embargo" if ref.token_kind == "embargo" else "permit_requirement"
    vr = ViolationRecord(
        rule=ref.token_name, kind=kind, violator=record.actor_name,
        behaviour=record.action_name, declared_by="system",
        occurred_at=record.tick, declared_at=record.tick, source="refused_attempt",
        rule_holder=record.actor_name if kind == "embargo" else None,
    )
    what = (f"violation of {_KIND_TEXT[kind]} '{vr.rule}' by '{vr.violator}' in "
            f"'{vr.behaviour}' at step {vr.occurred_at}")
    if any(earlier.identity == vr.identity for earlier in state.violation_records):
        return state, replace(record, effects=(f"refused attempt already recorded: {what}",))
    return (state.with_violation_records(state.violation_records + (vr,)),
            replace(record, effects=(f"recorded refused attempt: {what}",),
                    violation_records=(vr,)))


def _find_spec_tokens_for_event(spec, event_name: str, attr: str) -> set:
    """Return names of spec tokens whose `attr` (triggered_by/discharged_by) matches event_name.

    Checks both top-level DeonticToken declarations and InlineTokens inside roles.
    """
    result = set()
    for el in spec.elements:
        if type(el).__name__ == "DeonticToken":
            ref = getattr(el, attr, None)
            if ref is not None and getattr(ref, "name", None) == event_name:
                result.add(el.name)
    for el in spec.elements:
        if type(el).__name__ == "Community":
            for role in el.roles:
                for tok in role.holds_tokens:
                    if type(tok).__name__ == "InlineToken":
                        ref = getattr(tok, attr, None)
                        if ref is not None and getattr(ref, "name", None) == event_name:
                            result.add(tok.name)
    return result


def _event_bound_tokens(spec) -> set:
    """AM-113: names of spec tokens that declare discharged_by. Their
    for_action alone no longer discharges them: only their event does."""
    result = set()
    for el in spec.elements:
        if type(el).__name__ == "DeonticToken" and getattr(el, "discharged_by", None) is not None:
            result.add(el.name)
        if type(el).__name__ == "Community":
            for role in el.roles:
                for tok in role.holds_tokens:
                    if (type(tok).__name__ == "InlineToken"
                            and getattr(tok, "discharged_by", None) is not None):
                        result.add(tok.name)
    return result


def discharging_actions(spec, burden_name: str) -> List[Any]:
    """2.1.0-14: the declared Actions whose performance discharges the
    burden in advance(), read from the specification: with discharged_by
    E, every Action that emits E (AM-113: only its event discharges it);
    otherwise the Action its for_action names and every Action with a
    `destroy` effect on it. In declared order, each once."""
    token = None
    for el in getattr(spec, "elements", None) or []:
        if type(el).__name__ == "DeonticToken" and el.name == burden_name:
            token = el
        if type(el).__name__ in ("Community", "Domain", "Federation"):
            for role in getattr(el, "roles", []) or []:
                for tok in getattr(role, "holds_tokens", []) or []:
                    if type(tok).__name__ == "InlineToken" and tok.name == burden_name:
                        token = token or tok
    if token is None:
        return []
    event = getattr(getattr(token, "discharged_by", None), "name", None)
    found: List[Any] = []
    for el in spec.elements:
        if type(el).__name__ not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []) or []:
            for action in getattr(role, "actions", []) or []:
                if event is not None:
                    hit = getattr(getattr(action, "emits", None), "name", None) == event
                else:
                    hit = (action.name == getattr(token, "for_action", None)
                           or any(eff.operation == "destroy" and eff.token is not None
                                  and eff.token.name == burden_name
                                  for eff in getattr(action, "deontic_effects", []) or []))
                if hit and action not in found:
                    found.append(action)
    return found


def precondition_text(precond) -> str:
    """2.1.0-14: a precondition as written: a plain fact as "fact", a
    comparison as "fact" op limit (a policy limit by its name)."""
    if isinstance(precond, str):
        return f'"{precond}"'
    policy = getattr(precond, "policy", None)
    limit = policy.name if policy is not None else policy_value_text(precond.literal)
    return f'"{precond.fact}" {precond.op} {limit}'


def _standing_names(spec) -> Set[str]:
    """2.1.0-17: names of the standing duties declared in `spec` (top-level
    burdens marked `standing`). A standing duty ends only at its term end:
    no action, destroy effect, event (other than its ended_by) or
    discharge_burden() discharges it, and no deadline or episode conclusion
    violates it."""
    return {el.name for el in getattr(spec, "elements", None) or []
            if type(el).__name__ == "DeonticToken" and getattr(el, "standing", False)}


def _standing_elements(spec) -> Dict[str, Any]:
    """2.1.0-18: name -> declaration of each standing duty in `spec`."""
    return {el.name: el for el in getattr(spec, "elements", None) or []
            if type(el).__name__ == "DeonticToken" and getattr(el, "standing", False)}


def _end_standing_by_event(spec, tokens: list, event_name: str,
                           effects_log: list) -> List[str]:
    """2.1.0-18: the term of every active standing duty whose ended_by names
    `event_name` ends: it is met (discharged), and a line says so. A pending
    duty (not yet in its term) is left as it is. Shared by advance() (an
    emitted event) and fire_event(). Returns the names met."""
    met: List[str] = []
    for name, el in _standing_elements(spec).items():
        if getattr(getattr(el, "ended_by", None), "name", None) != event_name:
            continue
        for i, t in enumerate(tokens):
            if t.token_name == name and t.kind == "burden" and t.state == "active":
                tokens[i] = _transition(t, "discharged")
                effects_log.append(f"term ended '{name}' held by '{t.holder}' "
                                   f"(event {event_name}); no breach recorded")
                if name not in met:
                    met.append(name)
    return met


def _term_end_text(el) -> Tuple[bool, Optional[str]]:
    """2.1.0-18: (declared, text) for a standing duty's ends_at: whether it
    has one, and the date or instant as written (a literal, or the value of
    its date or instant Policy); text is None when the value is not a date
    or instant (judged as an invalid term end)."""
    end = getattr(el, "ends_at", None)
    policy = getattr(el, "ends_at_policy", None)
    if end is None and policy is not None:
        end = getattr(policy, "initial_value", None)
    if end is None and policy is None:
        return False, None
    kind = policy_value_kind(end) if end is not None else None
    return True, (end.value if kind in ("date", "instant") else None)


def _discharge(spec, tokens: list, keys: Set[Tuple[str, str]],
               effects_log: list, causes: Optional[dict] = None) -> Tuple[list, List[str]]:
    """Transition every active burden instance in `keys` ((token_name,
    holder) pairs) to 'discharged', then supersede its active
    any_discharged siblings (AM-57). Returns (tokens, discharged names in
    first-seen order). Shared by advance() Step 7a and fire_event()
    (AM-113). 2.1.0-17: a standing duty is never discharged or superseded
    here (it ends only at its term end); a line records that it was left
    active."""
    standing = _standing_names(spec)
    names: List[str] = []
    for i, t in enumerate(tokens):
        if (t.token_name, t.holder) in keys and t.kind == "burden" and t.state == "active":
            if t.token_name in standing:
                effects_log.append(
                    f"standing duty '{t.token_name}' held by '{t.holder}' not discharged: "
                    f"it ends only at its term end")
                continue
            tokens[i] = _transition(t, "discharged")
            if t.token_name not in names:
                names.append(t.token_name)
    for name in names:
        effects_log.append(f"discharged burden '{name}'")

    # AM-57: any_discharged sibling supersession, mirroring el_kripke.py's
    # P6b transition. Scope: 'active'-state siblings only (the plain
    # un-discharged live-obligation state). Deliberately does NOT touch
    # 'pending' (masked, NOTE 5/6) siblings — no current or planned
    # scenario exercises a masked sibling inside an any_discharged group,
    # and guessing at that interaction without a test case to validate
    # against would be exactly the kind of unverified design this project
    # avoids. See docs/CONCEPTS_INDEX.md for the logged gap.
    #
    # Siblings are matched by token_name across ALL holders — the whole
    # point is that a sibling burden is held by a different peer than the
    # one whose burden was just discharged.
    if names:
        group_index = _build_group_index(spec)
        any_discharged_groups = _build_any_discharged_groups(spec)
        for discharged_name in names:
            for group_name, members in group_index.items():
                if group_name not in any_discharged_groups:
                    continue
                if discharged_name not in members:
                    continue
                for sibling_name in members:
                    if sibling_name == discharged_name or sibling_name in standing:
                        continue
                    for i, t in enumerate(tokens):
                        if t.token_name == sibling_name and t.state == "active":
                            tokens[i] = _transition(t, "superseded")
                            if causes is not None:
                                causes[_instance_key(t)] = ("sibling", discharged_name)
                            effects_log.append(
                                f"superseded burden '{sibling_name}' held by "
                                f"'{t.holder}' (sibling '{discharged_name}' "
                                f"discharged, group '{group_name}')"
                            )
    return tokens, names


def _event_discharge_keys(spec, state: "WorldState", event_name: str) -> Set[Tuple[str, str]]:
    """AM-113: (token_name, holder) of every active burden whose
    discharged_by names event_name, whoever emits the event."""
    names = _find_spec_tokens_for_event(spec, event_name, "discharged_by")
    return {
        (t.token_name, t.holder) for t in state.tokens
        if t.kind == "burden" and t.state == "active" and t.token_name in names
    }


def _activate_triggered_tokens(spec, tokens: list, event_name: str,
                               tick: int) -> tuple[list, list[str]]:
    """
    Transition to 'active' every token whose triggered_by matches event_name.
    Returns (updated_tokens, effect_log_lines). Shared by advance() Step 7c
    (action-driven) and Runtime.fire_event() (direct-call, e.g. FHIR-driven).

    AM-100: activated tokens are stamped with `tick` (activated_at_tick), so
    check_live_violations() counts their deadline from activation, not grant.
    2.5.0-1: a permit keeps a stamp it already has (_activate()).

    AM-100 part 2: only 'pending' tokens are activated, mirroring the static
    Kripke builder's P6a/T11 (only WAITING obligations activate). Any other
    state is left as it is: an 'active' token keeps its deadline clock, and
    a repeated event no longer revives a 'discharged' or 'violated' token.
    Only tokens actually activated are logged, so an event that matches
    nothing pending leaves the effects log empty (fhir_event_handler reports
    that as "fired_no_match").
    """
    triggered = _find_spec_tokens_for_event(spec, event_name, "triggered_by")
    if not triggered:
        return tokens, []
    new_tokens = [
        _activate(t, tick) if t.token_name in triggered and t.state == "pending" else t
        for t in tokens
    ]
    activated = {t.token_name for t in tokens
                 if t.token_name in triggered and t.state == "pending"}
    log_lines = [f"event '{event_name}' triggered activation of '{name}'" for name in activated]
    return new_tokens, log_lines


# AM-57: ported from el_kripke.py's _build_group_index/_build_any_discharged_groups
# (Layer 4) — duplicated deliberately, not imported, per the Layer 3/Layer 4
# independence architecture (CLAUDE.md). Keep both copies in sync manually if
# the TokenGroup grammar rule changes.
def _build_group_index(spec) -> Dict[str, List[str]]:
    """
    AM-57: Build a group membership index from all TokenGroup declarations
    in the spec. Returns {group_name: [token_name, ...]}.

    Ported from el_kripke.py's _build_group_index (Layer 4) — duplicated
    deliberately, not imported, per the Layer 3/Layer 4 independence
    architecture (CLAUDE.md). Keep both copies in sync manually if the
    TokenGroup grammar rule changes.
    """
    index: Dict[str, List[str]] = {}
    for el in spec.elements:
        if type(el).__name__ != "TokenGroup":
            continue
        member_ids = [
            getattr(tok, "name", None) for tok in getattr(el, "tokens", [])
        ]
        member_ids = [n for n in member_ids if n]
        if member_ids:
            index[el.name] = member_ids
    return index


def _build_any_discharged_groups(spec) -> Set[str]:
    """
    AM-57: Return the set of group identifiers whose Community/Federation/
    Domain objective satisfaction operator is 'any_discharged'.

    Ported from el_kripke.py's _build_any_discharged_groups (Layer 4) —
    same duplication rationale as _build_group_index above. Supports both
    forms: AM-27 (single TokenGroup ref, indexed by group name) and AM-29
    (inline comma-separated DeonticToken names, indexed by community name).
    """
    group_index = _build_group_index(spec)
    result: Set[str] = set()
    for el in spec.elements:
        if type(el).__name__ not in ("Community", "Federation", "Domain"):
            continue
        obj = getattr(el, "objective", None)
        if obj is None:
            continue
        sat = getattr(obj, "satisfaction", None)
        if sat is None:
            continue
        if getattr(sat, "operator", None) != "any_discharged":
            continue
        raw_args = getattr(sat, "raw_args", [])
        arg_names = [a.name for a in raw_args if getattr(a, "name", None)]
        if len(arg_names) == 1 and arg_names[0] in group_index:
            result.add(arg_names[0])
        elif arg_names:
            result.add(el.name)
    return result


def _resolve_sat_member_ids(sat, group_index: Dict[str, List[str]]) -> List[str]:
    """
    DN_010, option (b). Ported from el_kripke.py's _resolve_sat_member_ids —
    duplicated deliberately, not imported, per the Layer 3/Layer 4
    independence architecture (AM-57 precedent).

    Resolve a SatisfactionCondition's raw_args to a flat list of DeonticToken
    names (AM-29): a single arg naming a TokenGroup (AM-27 form) expands to
    that group's members; otherwise every arg is treated as a direct
    DeonticToken name.
    """
    raw_args = getattr(sat, "raw_args", [])
    arg_names = [a.name for a in raw_args if getattr(a, "name", None)]
    if not arg_names:
        return []
    if len(arg_names) == 1 and arg_names[0] in group_index:
        return group_index[arg_names[0]]
    return arg_names


def _build_satisfaction_conditions(spec) -> Dict[str, Tuple[str, List[str]]]:
    """
    DN_010, option (b). Ported from el_kripke.py's
    _build_satisfaction_conditions — duplicated deliberately, not imported,
    per the Layer 3/Layer 4 independence architecture (AM-57 precedent).

    Returns {element_name: (operator, [token_name, ...])} for every
    Community/Federation/Domain whose objective carries a
    SatisfactionCondition. operator is 'all_discharged' or 'any_discharged'.

    Used by _owning_group_concluded() (below) to answer "has the community/
    federation this burden belongs to concluded?" for check_live_violations().
    """
    group_index = _build_group_index(spec)
    conditions: Dict[str, Tuple[str, List[str]]] = {}
    for el in spec.elements:
        if type(el).__name__ not in ("Community", "Federation", "Domain"):
            continue
        obj = getattr(el, "objective", None)
        if obj is None:
            continue
        sat = getattr(obj, "satisfaction", None)
        if sat is None:
            continue
        member_ids = _resolve_sat_member_ids(sat, group_index)
        if member_ids:
            conditions[el.name] = (sat.operator, member_ids)
    return conditions


def _concludes_on_objective_achieved(el) -> bool:
    """
    DN_010 (b-1). True if `el` (a Community/Federation/Domain) declares
    lifecycle { terminating { on_objective_achieved: true } } — opting into
    conclusion-based deadline checking is the scenario author's explicit
    decision, not inferred just from having a satisfaction condition.
    """
    terminating = getattr(getattr(el, "lifecycle", None), "terminating", None)
    return bool(getattr(terminating, "on_objective", False))


def _owning_group_concluded(
    tokens: List[TokenInstance],
    token_name: str,
    satisfaction_conditions: Dict[str, Tuple[str, List[str]]],
    concludes_by_element: Dict[str, bool],
) -> bool:
    """
    DN_010, option (b), corrected scoping (2026-08-29 design-note review).

    True if `token_name` is a member of at least one Community/Federation/
    Domain's declared satisfaction condition, that element opted in via
    lifecycle { terminating { on_objective_achieved: true } }
    (_concludes_on_objective_achieved), and — EXCLUDING token_name itself —
    every other member of that condition's group is currently DISCHARGED or
    SUPERSEDED (all_discharged), or at least one other member is
    (any_discharged).

    Excluding token_name from its own group's membership check is
    deliberate, not an oversight: this is only ever called (from
    check_live_violations(), below) for a burden with no elapsed-time
    deadline magnitude — see _has_deadline_magnitude(), the gating check at
    the only call site — and both such burdens in referral_scenario.el
    (clinicalHandoverBurden, aiExaminationBurden) are themselves members of
    the exact group (referralBurdenGroup) whose all_discharged defines
    ReferralEpisodeCommunity's conclusion. Without this exclusion,
    "concluded AND token_name still undischarged" would be permanently
    unreachable — token_name is one of the tokens all_discharged is
    counting.
    """
    tokens_by_name = {t.token_name: t for t in tokens}

    def _resolved(name: str) -> bool:
        tok = tokens_by_name.get(name)
        return tok is not None and tok.state in ("discharged", "superseded")

    for el_name, (operator, member_ids) in satisfaction_conditions.items():
        if token_name not in member_ids or not concludes_by_element.get(el_name):
            continue
        others = [m for m in member_ids if m != token_name]
        if not others:
            continue  # token_name is the group's only member — nothing to conclude around
        if operator == "all_discharged":
            if all(_resolved(m) for m in others):
                return True
        else:  # any_discharged
            if any(_resolved(m) for m in others):
                return True
    return False


def _claim_burdens(spec, tokens: List[TokenInstance], claimed: List[str], actor_name: str,
                   effects_log: List[str], causes: dict) -> List[TokenInstance]:
    """The claim step, shared by advance() (Step 7a-claim) and claim():
    actor_name's burdens named in `claimed` go 'claimable' -> 'active', and
    their claimable siblings lapse. A copy in any other state is unchanged.
    Returns the new token list; appends to effects_log and notes the
    siblings' causes in `causes`.

    Claiming makes a masked, pool-offered burden live; it does not complete
    it. A later advance() call discharges it like any other active burden.

    Sibling lapse mirrors the any_discharged sibling supersession in
    _discharge(), but is triggered by a claim and marks 'lapsed', a
    deliberately distinct state (DN_003 §5.3): a lapsed sibling made no
    decision and was overtaken by a peer claiming first, unlike
    'superseded' (the peer fulfilled the purpose by a discharge) or a
    reject, which leaves the burden 'claimable' for the rest of the pool."""
    tokens = [
        _transition(t, "active")
        if t.token_name in claimed and t.holder == actor_name and t.state == "claimable"
        else t
        for t in tokens
    ]
    for name in claimed:
        effects_log.append(f"claimed burden '{name}'")
    if not claimed:
        return tokens

    group_index = _build_group_index(spec)
    any_discharged_groups = _build_any_discharged_groups(spec)
    for claimed_name in claimed:
        for group_name, members in group_index.items():
            if group_name not in any_discharged_groups:
                continue
            if claimed_name not in members:
                continue
            for sibling_name in members:
                if sibling_name == claimed_name:
                    continue
                for i, t in enumerate(tokens):
                    if t.token_name == sibling_name and t.state == "claimable":
                        tokens[i] = _transition(t, "lapsed")
                        causes[_instance_key(t)] = ("sibling", claimed_name)
                        effects_log.append(
                            f"lapsed burden '{sibling_name}' held by "
                            f"'{t.holder}' (sibling '{claimed_name}' "
                            f"claimed, group '{group_name}')"
                        )
    return tokens


# ── Core engine function ──────────────────────────────────────────────────────

def advance(
    state: WorldState,
    action_name: str,
    spec,
    actor_name: str,
    facts: Optional[dict] = None,
    live_evaluations: Optional[List[LiveEvaluation]] = None,
    *,
    record_refused_attempts: bool = False,
) -> Tuple[WorldState, TransitionRecord]:
    """
    Execute one governance-checked action step.

    Parameters
    ----------
    state       : current WorldState
    action_name : name of the action to perform (must be declared in a community
                  Role, OR match a burden's for_action for discharge-only semantics)
    spec        : EnterpriseSpec from el_parser.parse()
    actor_name  : name of the EnterpriseObject performing the action
    facts       : dict mapping precondition strings to truthy values;
                  absent key → blocked  (fail-safe)
    live_evaluations : runtime-synthesized accept/reject facts (DN_005 §3
                  Option C) folded into the same accept_evaluations gating
                  set spec-declared Evaluation elements already build
                  below, for a caller that claims by performing the action.
                  claim() and decline() do not call advance().
    record_refused_attempts : 2.3.0-8, keyword only, off by default. When
                  set, a refusal at Step 5 (an active embargo the actor
                  holds covers the action) or Step 6 (a required permit not
                  held) is also recorded as a ViolationRecord with source
                  'refused_attempt' (_refused_attempt()). Runtime.advance()
                  sets it; a dry run or any other hypothetical call leaves
                  it off and records nothing.

    Role fills (2.4.0-3): an action's `effect fill R with X` lines are
    checked at Step 6b, after the permit check, against the current state
    and the act's earlier fills (_role_fill_refusal()); the first failure
    refuses the whole act (state and tick unchanged, blocked_by None, never
    a refused attempt). Step 7 then applies them first, in declared order,
    through join_role(): X is enrolled in R and R's on_join tokens are
    granted in their declared state at this tick (token event cause
    'on_join', cause_ref R). Step 7b's create and transfer, and Step 7c's
    triggered activation, see the new fillers. claim() does not run the
    burden's for_action, so a claim fills no role.

    Returns
    -------
    (new_state, record) — new_state equals state if blocked, except that a
    refused attempt recorded under record_refused_attempts is added to
    new_state.violation_records (tokens and tick unchanged).
    """
    if facts is None:
        facts = {}

    tick = state.tick

    # ── Step 1: Expiry ────────────────────────────────────────────────────────
    # Deadline semantics require a wall-clock or tick-to-time mapping that the
    # caller must supply.  This implementation surfaces expired tokens for the
    # caller to inspect but does not auto-violate here.

    # ── Step 2: Initiator ─────────────────────────────────────────────────────
    enrolled = {a.actor_name for a in state.actors}
    if actor_name not in enrolled:
        return _blocked(state, actor_name, action_name,
                        f"actor '{actor_name}' is not enrolled", tick)

    # AM-114 (§7.8.2): the actor must fill a role that declares the action;
    # an actor enrolled without a role fills none. An undeclared action
    # (e.g. a for_action string no role declares) has no role to check.
    # Before Steps 3/3.5: an out-of-role action is never progress.
    role_reason = _role_refusal(spec, state, actor_name, action_name)
    if role_reason:
        return _blocked(state, actor_name, action_name, role_reason, tick)

    # AM-115: a declaration (§6.6.5) is made only through declare_violation(),
    # which judges the burden's deadline against the declarer's clock.
    if action_name in _declaration_action_names(spec):
        return _blocked(state, actor_name, action_name,
                        f"action '{action_name}' is a declaration; make it through "
                        f"declare_violation()", tick)

    # ── Step 3: Discharge key ─────────────────────────────────────────────────
    grammar_action, grammar_role = _find_action(spec, action_name)

    explicit_destroys: set[str] = set()
    if grammar_action:
        for eff in grammar_action.deontic_effects:
            if eff.operation == "destroy" and eff.token:
                explicit_destroys.add(eff.token.name)

    # AM-22/AM-113: burdens discharged by the event this action emits,
    # whoever holds them — who may cause the event is who may perform the
    # emitting action.
    discharge_keys: Set[Tuple[str, str]] = set()
    if grammar_action and grammar_action.emits:
        discharge_keys = _event_discharge_keys(spec, state, grammar_action.emits.name)
    event_keys = set(discharge_keys)

    # Burdens the actor holds that this action discharges by a destroy
    # effect, or by for_action — AM-113: not for a burden that declares
    # discharged_by, which only its event discharges.
    event_bound = _event_bound_tokens(spec)
    for tok in state.tokens:
        if (tok.holder == actor_name
                and tok.kind == "burden"
                and tok.state == "active"):
            if (tok.token_name in explicit_destroys
                    or (tok.for_action == action_name
                        and tok.token_name not in event_bound)):
                discharge_keys.add((tok.token_name, tok.holder))
    dischargeable = sorted({name for name, _ in discharge_keys})

    # Burdens claimable by this action (AM-62 — see DN_003):
    # actor must hold them, state == 'claimable' (distinct from 'active' —
    # claiming precedes and is separate from discharging), for_action
    # matches, AND a structured accept Evaluation exists for this actor
    # against this token. A reject Evaluation, or no Evaluation at all, is
    # a no-op here — the burden simply remains 'claimable', consistent with
    # the design's original no-op behavior for reject/absent Evaluations
    # (empirically verified, 2026-08-24, in erequesting_claiming_scenario.el:
    # outcome 'ok', zero effects). The free-text Evaluation form (no
    # target_token/result_code) is never matched here and remains fully
    # inert, exactly as before.
    accept_evaluations: set[tuple] = {
        (getattr(el.target_token, "name", None), getattr(el.evaluator, "name", None))
        for el in getattr(spec, "elements", [])
        if type(el).__name__ == "Evaluation"
        and getattr(el, "target_token", None) is not None
        and getattr(el, "result_code", None) == "accept"
    }
    if live_evaluations:
        accept_evaluations |= {
            (le.token_name, le.actor_name)
            for le in live_evaluations
            if le.result_code == "accept"
        }
    claimable_now: list[str] = []
    for tok in state.tokens:
        if (tok.holder == actor_name
                and tok.kind == "burden"
                and tok.state == "claimable"
                and tok.for_action == action_name
                and (tok.token_name, actor_name) in accept_evaluations):
            claimable_now.append(tok.token_name)

    # ── Step 3.5: Strict-mode guard (AM-78, loosened from AM-76) ──────────────
    # Mirrors el_kripke.py Rule T3, which only ever suppresses the "let time
    # pass, nothing happens" tick-edge — T1 discharge edges for other,
    # unrelated obligations were always meant to remain unconditionally
    # available. AM-76 over-tightened this to block any action that didn't
    # address THIS specific strict burden; AM-78 restores the narrower scope:
    # a strict burden blocks only genuine no-progress actions now (nothing in
    # `dischargeable`) — any real discharge, even of an unrelated obligation,
    # is allowed through.
    if not dischargeable:
        blocking = _strict_actionable_burdens(state)
        if blocking:
            reason = _strict_block_reason(blocking, "before this action can proceed")
            return _blocked(state, actor_name, action_name, reason, tick)

    # ── Step 4: Preconditions ─────────────────────────────────────────────────
    precondition_lines: Tuple[str, ...] = ()
    if grammar_action:
        reason, precondition_lines = _precondition_refusal(grammar_action.preconditions, facts)
        if reason is not None:
            return _blocked(state, actor_name, action_name, reason, tick)

    # ── Step 5: Embargo sweep ─────────────────────────────────────────────────
    # AM-102: an active embargo held by the actor blocks the actions it
    # covers — the Actions that name it via inhibited_by_embargo, else its
    # for_action, else every action (_embargo_coverage()). Applies to
    # discharging actions too.
    # ── Step 6: Permit check ──────────────────────────────────────────────────
    # Both in _deontic_refusal() (2.3.0-1), shared with declare_violation().
    reason, blocked_by = _deontic_refusal(spec, state, actor_name, action_name,
                                          grammar_action or None)
    if reason is not None:
        blocked = _blocked(state, actor_name, action_name, reason, tick, blocked_by)
        if record_refused_attempts:
            return _refused_attempt(*blocked)
        return blocked

    # ── Step 6b: Role fills, check only (2.4.0-3) ─────────────────────────────
    role_fills = list(grammar_action.role_fills) if grammar_action else []
    if role_fills:
        reason = _role_fill_refusal(spec, state, role_fills)
        if reason is not None:
            return _blocked(state, actor_name, action_name, reason, tick)

    # ── Step 7: Effect application ────────────────────────────────────────────
    tokens = list(state.tokens)
    actors = state.actors
    effects_log: list[str] = list(precondition_lines)  # 2.1.0-12: satisfied comparisons
    # Token event causes other than the default ('action'): see _token_events().
    causes: dict = {
        _instance_key(t): ("event", grammar_action.emits.name)
        for t in tokens if (t.token_name, t.holder) in event_keys
    }

    # 7-fill — 2.4.0-3 (§7.6.2, §7.8.2, §7.8.7 NOTE 3): each fill in declared
    # order, through join_role(): the filler is enrolled in the role and the
    # role's on_join tokens are granted in their declared state at this
    # tick. Before 7b, whose create and transfer resolve roles against
    # `actors`, and before 7c, which activates tokens triggered_by the event.
    for fill in role_fills:
        role, filler = fill.role.name, fill.filler.name
        before_fill = list(tokens)
        filled, join_log = join_role(replace(state, actors=actors, tokens=tuple(tokens)),
                                     spec, filler, role)
        actors, tokens = filled.actors, list(filled.tokens)
        _note_causes(causes, before_fill, tokens, "on_join", role)
        effects_log.append(f"filled role '{role}' with '{filler}'")
        effects_log.extend(join_log)

    # 7a — Discharge identified burdens (transition to 'discharged'), then
    # AM-57 any_discharged sibling supersession (_discharge()).
    tokens, discharged_names = _discharge(spec, tokens, discharge_keys, effects_log, causes)

    # 7a-claim — AM-62 (see DN_003): CLAIM transitions and sibling lapse,
    # shared with claim().
    tokens = _claim_burdens(spec, tokens, claimable_now, actor_name, effects_log, causes)

    # 7b — Grammar DeonticEffect operations
    if grammar_action:
        for eff in grammar_action.deontic_effects:
            op, tok_ref = eff.operation, eff.token
            if not tok_ref:
                continue

            if op == "create":
                # Determine target: actors filling eff.to_role, or actor_name
                target_role = eff.to_role
                if target_role:
                    targets = [
                        a.actor_name for a in actors
                        if a.role_name == target_role
                    ] or [target_role]
                else:
                    targets = [actor_name]

                for target in targets:
                    # Idempotency guard: some scenario builders pre-seed a token
                    # that this same create effect also grants to the same
                    # holder (e.g. referralResponseBurden/assessmentSchedulingBurden
                    # in referral_scenario.el/gp_referral_scenario.el — see
                    # docs/CONCEPTS_INDEX.md). Skip creation if the target
                    # already holds a token of this name rather than granting a
                    # second, indistinguishable instance.
                    if any(t.token_name == tok_ref.name and t.holder == target
                           for t in tokens):
                        continue

                    new_tok = TokenInstance(
                        token_name=tok_ref.name,
                        kind=tok_ref.kind,
                        holder=target,
                        state="active",
                        discharge_mode=tok_ref.discharge_mode or "eventual",
                        priority=tok_ref.priority or "normal",
                        granted_at_tick=tick,
                        deadline=deadline_text(tok_ref),   # 2.2.0-7
                        for_action=getattr(tok_ref, "for_action", None),
                    )
                    tokens.append(new_tok)
                    effects_log.append(f"created '{tok_ref.name}' for '{target}'")

            elif op == "destroy":
                # Already added to dischargeable in step 3a; mark as discharged
                # (handled in 7a above — avoid double-processing)
                pass

            elif op == "pend":
                # 2.4.1-2: active instances only, of every holder; an instance
                # in any other state is unchanged. The "pended" line is written
                # only if an instance was pended.
                active = [t for t in tokens
                          if t.token_name == tok_ref.name and t.state == "active"]
                tokens = [_transition(t, "pending") if t in active else t for t in tokens]
                if active:
                    effects_log.append(f"pended '{tok_ref.name}'")

            elif op == "activate":
                # AM-100: stamp activation, as for event-triggered activation
                # (_activate_triggered_tokens()). 2.4.1-1: pending instances
                # only, of every holder, as AM-100 part 2 does for events; an
                # instance in any other state keeps its state and deadline
                # clock. The "activated" line is written only if an instance
                # was activated; after it, each instance neither pending nor
                # active gets a note line, which keeps a no-op act in the
                # token's accountability chain. 2.5.0-1: a permit keeps a
                # stamp it already has (_activate()).
                pending = [t for t in tokens
                           if t.token_name == tok_ref.name and t.state == "pending"]
                tokens = [_activate(t, tick) if t in pending else t for t in tokens]
                if pending:
                    effects_log.append(f"activated '{tok_ref.name}'")
                effects_log.extend(
                    f"activate '{t.token_name}' had no effect: "
                    f"'{t.holder}' holds it {t.state}"
                    for t in tokens
                    if t.token_name == tok_ref.name
                    and t.state not in ("pending", "active")
                )

            elif op == "transfer":
                # AM-85: from_role, when given, is resolved via role
                # membership exactly like to_role already is (with the
                # same graceful literal-name fallback if nobody currently
                # fills that role) — fixes the asymmetry AM-82 diagnosed
                # but deliberately left unfixed (see that entry). When
                # from_role is omitted, actor_name (already a concrete
                # actor, not a role name) is used as-is — it must NOT be
                # re-resolved through role lookup, or the "whoever is
                # performing this action" fallback breaks.
                if eff.from_role:
                    from_actors = [
                        a.actor_name for a in actors
                        if a.role_name == eff.from_role
                    ] or [eff.from_role]
                else:
                    from_actors = [actor_name]
                to_role = eff.to_role
                if to_role:
                    to_actors = [
                        a.actor_name for a in actors
                        if a.role_name == to_role
                    ] or [to_role]
                    updated: list[TokenInstance] = []
                    for t in tokens:
                        if (t.token_name == tok_ref.name and t.holder in from_actors
                                and t.kind == "burden"
                                and t.state not in ("active", "pending", "claimable")):
                            # 2.6.0-5: a finished duty stays with the party it
                            # was recorded for; permits and embargoes move in
                            # any state.
                            updated.append(t)
                            effects_log.append(
                                f"transfer '{t.token_name}' had no effect: "
                                f"'{t.holder}' holds it {t.state}"
                            )
                        elif t.token_name == tok_ref.name and t.holder in from_actors:
                            for tgt in to_actors:
                                updated.append(TokenInstance(
                                    token_name=t.token_name,
                                    kind=t.kind,
                                    holder=tgt,
                                    state=t.state,
                                    discharge_mode=t.discharge_mode,
                                    priority=t.priority,
                                    granted_at_tick=t.granted_at_tick,
                                    deadline=t.deadline,
                                    for_action=t.for_action,
                                    activated_at_tick=t.activated_at_tick,
                                ))
                            effects_log.append(
                                f"transferred '{tok_ref.name}' from '{t.holder}'"
                                f" to {to_actors}"
                            )
                        else:
                            updated.append(t)
                    tokens = updated

            elif op == "clone":
                # Clone: add a copy for actor_name; original remains
                for t in list(tokens):
                    if t.token_name == tok_ref.name:
                        tokens.append(TokenInstance(
                            token_name=t.token_name,
                            kind=t.kind,
                            holder=actor_name,
                            state=t.state,
                            discharge_mode=t.discharge_mode,
                            priority=t.priority,
                            granted_at_tick=t.granted_at_tick,
                            deadline=t.deadline,
                            for_action=t.for_action,
                            activated_at_tick=t.activated_at_tick,
                        ))
                        effects_log.append(f"cloned '{tok_ref.name}' to '{actor_name}'")
                        break

    # 7c — AM-22: event-triggered token activation. 2.1.0-18: first, the
    # event ends the term of the standing duties it names in ended_by.
    if grammar_action and grammar_action.emits:
        before_event = list(tokens)
        discharged_names = list(discharged_names) + _end_standing_by_event(
            spec, tokens, grammar_action.emits.name, effects_log)
        tokens, triggered_log = _activate_triggered_tokens(
            spec, tokens, grammar_action.emits.name, tick
        )
        effects_log.extend(triggered_log)
        _note_causes(causes, before_event, tokens, "event", grammar_action.emits.name)

    new_state = replace(state, actors=actors).with_tokens(tokens).with_tick(tick + 1)
    record = TransitionRecord(
        tick=tick,
        actor_name=actor_name,
        action_name=action_name,
        outcome="ok",
        discharged=tuple(discharged_names),
        effects=tuple(effects_log),
        violations=(),
        token_events=_token_events(state.tokens, new_state.tokens, tick, actor_name,
                                   "action", action_name, causes),
    )
    return new_state, record


# ── WorldState construction helpers ──────────────────────────────────────────

def policy_value_kind(v) -> Optional[str]:
    """2.1.0-3: the kind of a parsed PolicyValue or RangeBound. A STRING
    and an option name (ID) both arrive as str, so both are 'name'."""
    cls = type(v).__name__
    if cls in ("Instant", "Date", "Duration", "Percentage", "Amount"):
        return cls.lower()
    if cls == "CompareDuration":     # 2.2.0-4: a comparison's duration limit
        return "duration"
    if cls == "NumberInterval":
        return "interval"
    if isinstance(v, bool):          # before int: bool is an int subclass
        return "boolean"
    if isinstance(v, int):
        return "integer"
    if isinstance(v, Decimal):
        return "decimal"
    if isinstance(v, str):
        return "name"
    return None


# 2.2.0-11: the policy type keywords (grammar PolicyType); any other type
# is a name, which may name an options set.
POLICY_TYPE_KEYWORDS = frozenset((
    "integer", "decimal", "number", "percentage", "amount", "string",
    "boolean", "duration", "date", "instant"))


def policy_options(pol) -> Optional[Tuple[str, ...]]:
    """2.2.0-11: the options of the options set a policy's type names (the
    first declared), or None when its type is a keyword or names no options
    set (then the type is not checked, as in 2.1.0). Options sets are
    top-level elements of the policy's specification (its parent)."""
    ptype = getattr(pol, "policy_type", None) or ""
    if not ptype or ptype in POLICY_TYPE_KEYWORDS:
        return None
    spec = getattr(pol, "parent", None)
    for el in getattr(spec, "elements", None) or []:
        if type(el).__name__ == "OptionSet" and el.name == ptype:
            return tuple(el.options or ())
    return None


def _plain_number_text(n) -> str:
    """2.1.0-3: a Decimal as written, in plain notation, never with an
    exponent (str(Decimal("0.0000001")) is "1E-7"); an int as str()."""
    return format(n, "f") if isinstance(n, Decimal) else str(n)


def policy_value_text(v) -> str:
    """2.1.0-3: a policy value as plain text, the text held in
    WorldState.policy_values: an int or a Decimal as written (4.50 keeps its
    scale), a percentage as "4.25%", an amount as "250.00 AUD" (code as
    written), a date or instant as written (offset kept, not converted), a
    duration as "<n> <unit>", an interval as "a..b", a boolean as
    "true"/"false", a string as its content, a name as itself."""
    kind = policy_value_kind(v)
    if kind in ("instant", "date"):
        return v.value
    if kind == "duration":
        return f"{v.value} {v.unit}"
    if kind == "percentage":
        return f"{_plain_number_text(v.value)}%"
    if kind == "amount":
        return f"{_plain_number_text(v.value)} {v.code}"
    if kind == "interval":
        return f"{v.lower}..{v.upper}"
    if kind == "boolean":
        return "true" if v else "false"
    return _plain_number_text(v)


def _initial_policy_values(spec: Any) -> Tuple[Tuple[str, str], ...]:
    """2.1.0-3: (name, value text) for each top-level Policy with an
    initial_value, sorted by name. A NormativePolicy is not seeded."""
    values = {
        el.name: policy_value_text(el.initial_value)
        for el in getattr(spec, "elements", None) or []
        if type(el).__name__ == "Policy"
        and getattr(el, "initial_value", None) is not None
    }
    return tuple(sorted(values.items()))


def initial_state(spec: Any = None) -> WorldState:
    """Return a WorldState at tick 0 with no tokens or actors.

    2.1.0-3: with a spec, policy_values is seeded from each Policy's
    initial_value (read-only); with none it is empty, as before."""
    policy_values = _initial_policy_values(spec) if spec is not None else ()
    return WorldState(tokens=(), actors=(), tick=0, policy_values=policy_values)


def enroll(state: WorldState, actor_name: str, role_name: Optional[str] = None,
           community_tag: str = "") -> WorldState:
    """Add an actor (optionally filling role_name) to state.actors.

    community_tag (AM-25): domain name the actor belongs to, used by
    build_from_federation() to track cross-domain membership.
    """
    new_actors = list(state.actors) + [
        ActorState(actor_name=actor_name, role_name=role_name, community_tag=community_tag)
    ]
    return replace(state, actors=tuple(new_actors))   # 2.1.0-3: keeps policy_values


def join_role(state: WorldState, spec: Any, actor_name: str, role_name: str,
              community_tag: str = "") -> Tuple[WorldState, List[str]]:
    """Enroll actor_name into role_name AND apply any declared on_join
    JoinLeaveEffect grants for that role (§7.8.7 NOTE 3).

    enroll() itself has no `spec` parameter and so cannot see
    JoinLeaveEffect declarations at all — this is a separate, additive
    entry point, not a change to enroll()'s signature or behavior; every
    existing bare enroll() call site (across the test suite, el_api.py,
    scenario builders) is untouched and keeps producing zero token
    effects, same as before.

    on_leave/revert is deliberately out of scope: there is no
    leave/unenroll primitive anywhere in this engine — only enroll()
    exists, and nothing removes or reassigns an ActorState — so an
    on_leave counterpart has no state transition to hook into yet
    (see docs/el_grammar_amendments.md AM-83).

    Idempotency mirrors the `create` DeonticEffect handler (~line 673
    above): skip granting a token the actor already holds by name,
    rather than appending a second, indistinguishable instance.

    AM-114: each token is granted in its declared state (token_from_spec()),
    not always 'active'.
    """
    state = enroll(state, actor_name, role_name, community_tag)
    tokens = list(state.tokens)
    effects_log: List[str] = []

    for el in spec.elements:
        if type(el).__name__ not in ("Community", "Domain", "Federation"):
            continue
        for jle in getattr(el, "join_leave_effects", []):
            if jle.kind != "on_join" or jle.role_name != role_name:
                continue
            tok_ref = jle.token
            if not tok_ref:
                continue
            if any(t.token_name == tok_ref.name and t.holder == actor_name
                   for t in tokens):
                continue

            # AM-114: granted in its declared state (a pending token, e.g.
            # one triggered_by an event, stays pending until activated).
            tokens.append(token_from_spec(spec, tok_ref.name, actor_name, state.tick))
            effects_log.append(
                f"on_join '{role_name}': granted '{tok_ref.name}' to '{actor_name}'"
            )

    return state.with_tokens(tokens), effects_log


def role_fillers(spec: Any) -> List[Tuple[str, str]]:
    """AM-114: (actor name, role name) for every `obj fills role` statement
    in a Community or Federation body (§7.8.2), in declaration order."""
    pairs: List[Tuple[str, str]] = []
    for el in spec.elements:
        if type(el).__name__ not in ("Community", "Federation"):
            continue
        for rf in getattr(el, "role_fillers", []):
            pairs.append((rf.obj.name, rf.role.name))
    return pairs


def enroll_role_fillers(state: WorldState, spec: Any,
                        community_tag: str = "") -> Tuple[WorldState, List[str]]:
    """AM-114: enrol every role filler the specification states
    (role_fillers()) through join_role(), so each role's on_join grants
    apply. Returns (state, effects log)."""
    effects: List[str] = []
    for actor_name, role_name in role_fillers(spec):
        state, log = join_role(state, spec, actor_name, role_name, community_tag)
        effects.extend(log)
    return state, effects


def grant_token(state: WorldState, token: TokenInstance) -> WorldState:
    """Add a TokenInstance to the WorldState."""
    return state.with_tokens(list(state.tokens) + [token])


def _find_action_for_burden(model: Any, burden_name: str) -> Optional[str]:
    """
    Search community Role bodies for the Action that carries burden_name as a
    ConditionalAction.favoured_by entry.

    Mirrors the identical helper in el_kripke.py. Duplicated here to avoid
    a circular import (el_engine ← el_kripke would create a cycle).

    Traversal path (post-dissolution attributes):
      model.elements
        → Community | Domain | Federation
          → el.roles (post-P3)
            → role.actions (post-P3, not role.items)
              → action.conditional_actions (post-P4, not action.items)
                → ca.favoured_by (post-P5, not ca.favoured_by_burden)
                  → if name matches → return action.name
    Returns the Action name, or None if no match is found.
    """
    for el in model.elements:
        if type(el).__name__ not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            for action in getattr(role, "actions", []):
                for burden_ref in getattr(action, "favoured_by", []):
                    if getattr(burden_ref, "name", None) == burden_name:
                        return action.name
                for ca in getattr(action, "conditional_actions", []):
                    for burden_ref in getattr(ca, "favoured_by", []):
                        if getattr(burden_ref, "name", None) == burden_name:
                            return action.name
    return None


# ── Obligation descriptor (relocated from el_kripke.py 2026-08-20) ─────────────
# Layer 4 (el_kripke.py) depends on Layer 3 for this: ObligationDescriptor and
# the Commitment/Delegation-chain resolution that builds it are properties of
# the live accountability model, not of the verifier. el_kripke.py imports
# these three back (see its own import block) rather than defining them —
# check_live_violations() below and el_kripke.py's build_kripke_model() /
# build_kripke_from_runtime() now share one implementation instead of two.

@dataclass
class ObligationDescriptor:
    """
    Metadata about one obligation extracted from the DSL-EL spec.
    Used by the Layer 4 reachability builder to generate transitions, and by
    check_live_violations() below to resolve a live Burden's deadline_steps.
    """
    obligation_id: str        # burden name from the DSL (e.g. "paymentProcessingObligation")
    obligation_text: str      # natural language text (e.g. "Process all customer payments…")
    deadline_steps: int       # finite horizon; parsed from deadline string or defaulted
    holder: str               # actor currently responsible (leaf of delegation chain)
    chain: List[str]          # full chain [root_party, …, current_holder]
    revocable: bool
    sub_delegation_allowed: bool
    discharge_mode: str = "eventual"
    # "eventual" (default) — holder may delay; TICK available; AF may not hold
    # "strict"             — holder must act at first opportunity; TICK removed; AF holds
    priority_weight: float = 0.5
    # Numeric weight derived from PriorityLevel (AM-15):
    #   critical → 1.00   high → 0.75   normal → 0.50   low → 0.25
    # Used by the weighted utility function (§C.3) to reflect modeller-specified
    # importance ordering across obligations.
    triggered_by: Optional[str] = None
    # Event name (from DeonticToken.triggered_by) whose firing moves this
    # obligation from WAITING → PENDING. None means obligation starts PENDING.
    fires_event: Optional[str] = None
    # Event name (from DeonticToken.discharged_by) that discharges this
    # obligation when emitted, whoever emits it (AM-113). Before AM-113 the
    # verifier also read it the other way ("bidirectional convention"):
    # discharging the obligation raised the event (T1's P6a cascade).
    for_action: Optional[str] = None
    # Name of the Action (within a community Role body) whose ConditionalAction
    # has this obligation as a favoured_by_burden entry. Resolved by
    # _find_action_for_burden() when not set directly on the DeonticToken.


# AM-111: one step is a fixed duration, defined once; every unit converts
# through it. Before AM-111 each unit had its own step weight (second 2,
# minute 3, hour 5, day 8, week 12, month 20), which reversed real-time
# order: "48 hours" (240) outlasted "14 days" (112), and "5 minutes" (15)
# outlasted "2 hours" (10). AM-110's deadline_scale keeps verification
# tractable whatever the step size.
_STEP_SECONDS = 60  # 1 step = 1 minute

_DEADLINE_UNIT_SECONDS = {
    "second": 1,
    "minute": 60,
    "hour":   3600,
    "day":    86400,
    "week":   7 * 86400,
    "month":  30 * 86400,   # approximation: a 30-day month
    "year":   365 * 86400,  # approximation: a 365-day year
}

# Qualified units, approximations documented in AM-111: a working (or
# business) day is 7/5 of a calendar day (5 working days per 7-day week), a
# business hour is 168/40 elapsed hours (40 business hours per 168-hour
# week). Both ignore the starting weekday and public holidays: exact for
# whole weeks, otherwise off by less than two days (less than two days' worth
# of business hours).
_QUALIFIED_UNIT_FACTOR = {
    "day":  Fraction(7, 5),
    "hour": Fraction(168, 40),
}
_DEADLINE_QUALIFIER_RE = re.compile(r"\b(?:working|business)\b")

# Leading number attached to a unit word, e.g. "5" in "5 working days" or "48"
# in "48 hours from clinical decision" — the digits and the unit need not be
# adjacent (an intervening word like "working" is common in these strings),
# so allow a short run of non-digit characters between them (captured, for
# the qualifier). Bounded at 20 chars so an unrelated number elsewhere in a
# long description (or in a different unit's word) can't accidentally pair
# with this one.
_DEADLINE_MAGNITUDE_RE = re.compile(
    r"(\d+)(\D{0,20}?)(" + "|".join(_DEADLINE_UNIT_SECONDS) + r")"
)

# 2.1.0-6: the shape of a calendar date (YYYY-MM-DD, ASCII digits), with or
# without a time after it. A deadline containing one is never read as a
# duration: before 2.1.0-6 "by 2026-11-30 end of day" paired the 30 with
# "day" and was enforced as 30 days after activation.
_DATE_SHAPE_RE = re.compile(r"(?<![0-9])[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])")

# ── Calendar dates and instants (2.1.0-2 checks, moved here in 2.1.0-7) ──────

# ISO 8601 extended date and time with a fixed UTC offset; the grammar's
# Instant rule matches the same shape. ASCII digits only.
_INSTANT_RE = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?"
    r"(?:Z|([+-])([0-9]{2}):([0-9]{2}))"
)


def _calendar_date(text: str) -> Optional[date]:
    """2.1.0-2: the date of 'YYYY-MM-DD', or None when it is no calendar date."""
    try:
        return date(int(text[0:4]), int(text[5:7]), int(text[8:10]))
    except ValueError:
        return None


def _instant_problem(text: str) -> Optional[str]:
    """2.1.0-2: why an instant's time of day or UTC offset is out of
    range, or None. Its date part is calendar-date's check."""
    m = _INSTANT_RE.fullmatch(text)
    if m is None:
        return "not a date and time with a UTC offset"
    _, _, _, hour, minute, second, sign, off_h, off_m = m.groups()
    if int(hour) > 23 or int(minute) > 59:
        return "not a time of day"
    if second is not None and second != "00":
        return "not a whole minute"
    if sign is not None:
        if int(off_h) > 23 or int(off_m) > 59:
            return "not a UTC offset"
        if sign == "-" and off_h == "00" and off_m == "00":
            return "-00:00 is not a UTC offset"
    return None


def _instant_moment(text: str) -> Optional[datetime]:
    """2.1.0-2: an instant as an aware UTC datetime, or None when its date,
    time or offset is out of range. Ordering by moment is a comparison,
    not arithmetic: 17:00+10:00 equals 07:00Z."""
    if _calendar_date(text[:10]) is None or _instant_problem(text) is not None:
        return None
    year, month, day, hour, minute, _, sign, off_h, off_m = \
        _INSTANT_RE.fullmatch(text).groups()
    tz = timezone.utc
    if sign is not None:
        offset = timedelta(hours=int(off_h), minutes=int(off_m))
        tz = timezone(-offset if sign == "-" else offset)
    try:
        return datetime(int(year), int(month), int(day), int(hour),
                        int(minute), tzinfo=tz).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


# ── Date deadlines (2.1.0-7) ──────────────────────────────────────────────────
#
# A burden deadline that is a date alone ("by 2026-11-30") or a date and time
# with a UTC offset ("2026-11-30T17:00+10:00"), written in the 2.1.0 notation
# of Date and Instant policy values (ISO 8601 extended format), is judged
# against a caller-supplied wall-clock time `as_at`, never against the tick.
# It needs a DeadlineClock: one fixed UTC offset for the run (no daylight
# saving, no holidays). Without a clock or an as_at it is not judged.

@dataclass(frozen=True, kw_only=True)
class DeadlineClock:
    """
    2.1.0-7: a runtime's wall clock, the single opt-in for date deadlines.

    `utc_offset` is one fixed offset (a datetime.timezone): a date alone is
    due at the end of that day in this offset. `epoch`, optional, is the
    wall-clock time of tick 0 on a whole minute (a naive epoch is read in
    the offset). Nothing reads it yet: it is kept for a verifier that
    models date deadlines. Keyword-only: DeadlineClock(utc_offset=...).
    """
    utc_offset: timezone
    epoch: Optional[datetime] = None

    def __post_init__(self) -> None:
        if not isinstance(self.utc_offset, timezone):
            raise ValueError("DeadlineClock.utc_offset must be a datetime.timezone")
        if self.epoch is not None:
            if self.epoch.tzinfo is None:
                object.__setattr__(self, "epoch", self.epoch.replace(tzinfo=self.utc_offset))
            if self.epoch.second or self.epoch.microsecond:
                raise ValueError("DeadlineClock.epoch must fall on a whole minute")


def _require_aware(as_at: Optional[datetime]) -> None:
    """2.1.0-7: an as_at is an exact instant; a naive one is refused."""
    if as_at is not None and (as_at.tzinfo is None or as_at.utcoffset() is None):
        raise ValueError("as_at must be timezone-aware")


# The text a date deadline is read from: a date shape and, when it is
# directly followed by a T, the rest of that word (a time and offset).
_DATE_TOKEN_RE = re.compile(
    r"(?<![0-9])[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])(?:[Tt][0-9A-Za-z:+\-.]*)?")
_DATE_ALONE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

NOT_MEASURED_OTHER_NUMBERS = "a date with other numbers is not measured"
NOT_MEASURED_NOTATION = "date not in the 2.1.0 notation"


def _read_date_deadline(deadline: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """
    2.1.0-7: (date text, None) for a date deadline, (None, reason) for a
    deadline that contains a date shape (_DATE_SHAPE_RE) but will not be
    measured, (None, None) for a deadline with no date shape.

    A date deadline holds exactly one date and no other digit, and the date
    is written as a Date ("2026-11-30") or an Instant ("2026-11-30T17:00+10:00",
    "2026-11-30T07:00Z"; offset required) in the 2.1.0 notation. T and Z are
    case-sensitive, as in the grammar. "2026-11-30 17:00", "2026-11-30T17:00"
    (no offset) and a second number or date are not measured.
    """
    if not deadline or not _DATE_SHAPE_RE.search(deadline):
        return None, None
    tokens = list(_DATE_TOKEN_RE.finditer(deadline))
    if len(tokens) != 1:
        return None, NOT_MEASURED_OTHER_NUMBERS
    token = tokens[0]
    rest = deadline[:token.start()] + deadline[token.end():]
    if any(c in "0123456789" for c in rest):
        return None, NOT_MEASURED_OTHER_NUMBERS
    text = token.group(0)
    if _DATE_ALONE_RE.fullmatch(text) or _INSTANT_RE.fullmatch(text):
        return text, None
    return None, NOT_MEASURED_NOTATION


def _due_instant(date_text: str, clock: DeadlineClock) -> Optional[datetime]:
    """2.1.0-7: when a date deadline is due, or None for an invalid date or
    time. A date alone is due at 00:00 on the next day in the clock's offset
    (the whole day counts); an instant is due at that moment, in its own
    offset. Range checks are those of the 2.1.0 Date and Instant values."""
    if _DATE_ALONE_RE.fullmatch(date_text):
        day = _calendar_date(date_text)
        if day is None:
            return None
        try:
            return datetime(day.year, day.month, day.day,
                            tzinfo=clock.utc_offset) + timedelta(days=1)
        except OverflowError:   # the end of 9999-12-31 is past datetime.max
            return None
    return _instant_moment(date_text)


def _date_verdict(deadline: Optional[str], clock: Optional[DeadlineClock],
                  as_at: Optional[datetime]) -> Tuple[Optional[datetime], Optional[str]]:
    """2.1.0-7: (due, None) when a date deadline can be judged, else
    (None, reason not judged). Only for a deadline with a date shape."""
    text, reason = _read_date_deadline(deadline)
    if reason is not None:
        return None, reason
    if clock is None:
        return None, "date deadline, no clock"
    if as_at is None:
        return None, "date deadline, no as_at"
    due = _due_instant(text, clock)
    if due is None:
        return None, "invalid date"
    return due, None


def _swept_by_deadline(tok: TokenInstance) -> bool:
    """2.1.0-7: the burdens check_live_violations() judges by deadline:
    active, discharge_mode: eventual. Shared with not_judged_date_burdens()
    so the two always select the same burdens."""
    return tok.kind == "burden" and tok.state == "active" and tok.discharge_mode == "eventual"


def _swept_permit(tok: TokenInstance) -> bool:
    """2.5.0-1: the permits check_live_violations() judges by their time
    limit: active or pending, whatever the discharge_mode. Shared with
    not_judged_date_burdens() so the two always select the same permits."""
    return tok.kind == "permit" and tok.state in ("active", "pending")


def _has_date_shape(deadline: Optional[str]) -> bool:
    """2.1.0-7: the deadline contains a calendar date (a date burden)."""
    return bool(deadline) and bool(_DATE_SHAPE_RE.search(deadline))


# ── Policy-fed deadlines (2.2.0-7) ─────────────────────────────────────────
#
# `deadline: NoticePeriod` names a Policy instead of quoting a duration. The
# deadline is the policy's declared duration value, read-only: the engine
# and both verifier builders read the same declared value, so they agree
# while policy values cannot change. Every site that judges, models or
# copies a token's deadline reads it through deadline_text().

# A policy value usable as a deadline: "<n> <unit>", as policy_value_text()
# writes a Duration (a non-negative whole number of a known unit).
_POLICY_DURATION_RE = re.compile(
    r"(\d+) (?:" + "|".join(_DEADLINE_UNIT_SECONDS) + r")s?"
)


def _deadline_policy(token_el: Any, policy_values=None) -> Optional[Tuple[str, str]]:
    """2.2.0-7: (policy name, duration text) feeding token_el's deadline,
    or None: no policy in its deadline slot, a policy not of type duration
    (the validator error deadline-policy-type), or no usable duration value.
    The value is the policy's declared initial_value. `policy_values`
    (name -> text, a mapping or pairs) is for future setting acts: an entry
    there would take precedence. Nothing passes it in 2.2.0, so the engine
    and the verifier never read WorldState.policy_values for a deadline."""
    pol = getattr(token_el, "deadline_policy", None)
    if pol is None or getattr(pol, "policy_type", None) != "duration":
        return None
    values = dict(policy_values or ())
    if pol.name in values:
        value = values[pol.name]
    else:
        init = getattr(pol, "initial_value", None)
        value = policy_value_text(init) if policy_value_kind(init) == "duration" else None
    if not isinstance(value, str) or not _POLICY_DURATION_RE.fullmatch(value):
        return None
    return pol.name, value


def deadline_text(token_el: Any, policy_values=None) -> Optional[str]:
    """2.2.0-7: a spec token's deadline as the deadline readers take it. A
    literal (`deadline: "24 hours"`) comes back unchanged; a policy-fed one
    (`deadline: NoticePeriod`) is the policy's declared duration as text
    ("24 hours"); an unusable policy gives None, no measurable deadline, as
    a token with no deadline. None for no token."""
    if getattr(token_el, "deadline_policy", None) is None:
        return getattr(token_el, "deadline", None)
    resolved = _deadline_policy(token_el, policy_values)
    return resolved[1] if resolved is not None else None


def _policy_deadline_note(token_el: Any) -> str:
    """2.2.0-7: " (policy <name> = <value>)" for a policy-fed deadline, ""
    otherwise; appended to violation lines."""
    resolved = _deadline_policy(token_el)
    return f" (policy {resolved[0]} = {resolved[1]})" if resolved is not None else ""


def _spec_token(spec, token_name: str) -> Optional[Any]:
    return next(
        (e for e in spec.elements
         if type(e).__name__ == "DeonticToken" and e.name == token_name),
        None,
    )


def _spec_deadline(spec, token_name: str) -> Optional[str]:
    return deadline_text(_spec_token(spec, token_name))   # 2.2.0-7: through the resolver


def not_judged_date_burdens(state: WorldState, spec,
                            clock: Optional[DeadlineClock] = None,
                            as_at: Optional[datetime] = None) -> List[Tuple[str, str, str]]:
    """
    2.1.0-7: (token, holder, reason) for every active eventual burden whose
    deadline contains a date that check_live_violations() would not judge
    with this clock and as_at. Reads only; changes nothing. The same
    reasons appear as "not judged" lines in that sweep's effects. A burden
    not judged is never violated by the sweep, so the list is the same
    before and after it.

    2.5.0-1: then the same for every active or pending permit whose own
    deadline contains a date, for the same reasons. The name is kept so the
    API does not change. A permit not judged is never expired by the sweep.
    """
    _require_aware(as_at)
    out: List[Tuple[str, str, str]] = []
    standing = _standing_names(spec)
    for tok in state.tokens:
        if not _swept_by_deadline(tok) or tok.token_name in standing:
            continue
        deadline = _spec_deadline(spec, tok.token_name)
        if not _has_date_shape(deadline):
            continue
        _, reason = _date_verdict(deadline, clock, as_at)
        if reason is not None:
            out.append((tok.token_name, tok.holder, reason))
    for tok in state.tokens:
        if _swept_permit(tok) and _has_date_shape(tok.deadline):
            _, reason = _date_verdict(tok.deadline, clock, as_at)
            if reason is not None:
                out.append((tok.token_name, tok.holder, reason))
    return out


def _duration_steps(seconds: Fraction) -> int:
    """AM-111: a duration in seconds as whole steps, rounded up (a
    deadline is never shorter than stated)."""
    return math.ceil(Fraction(seconds) / _STEP_SECONDS)


def _parse_deadline_steps(deadline_str: Optional[str], default: int = 5) -> int:
    """
    Convert a natural-language deadline string to a finite step count.

    AM-111: one step is _STEP_SECONDS (one minute). A leading number and a
    recognised unit word give magnitude * the unit's duration, rounded up
    to whole steps: "5 minutes" → 5, "48 hours" → 2880, "14 days" → 20160,
    "1 year" → 525600. "working"/"business" between the number and "days"
    or "hours" applies _QUALIFIED_UNIT_FACTOR: "5 working days" → 7 days =
    10080. The real-time order of deadlines is therefore preserved, which
    the per-unit weights before AM-111 did not do.

    History (2026-08-29): before then only the unit word was matched and
    any magnitude ignored, so "5 working days" and "14 days" both resolved
    to the same flat step count and were violated at the same tick in
    check_live_violations(). That function's only use of this value is
    `elapsed = tick - _activation_tick(tok); if elapsed >= deadline_steps`,
    so the step count must scale linearly with the stated duration.

    A magnitude-less deadline (no digit alongside a unit word — e.g. a
    word-form magnitude like "thirty days", or a bare unit-only phrase)
    falls back to one unit's duration; "referral episode", "end of
    session", and other non-unit deadlines fall through to `default`.
    Neither is ever clock-violated (_has_deadline_magnitude(), AM-108): the
    value only fills the descriptor.

    The Kripke verifier (el_kripke.py) reuses this function; deadlines far
    beyond its horizon are made checkable by AM-110's deadline_scale, not
    by changing this function.
    """
    if not deadline_str:
        return default
    s = deadline_str.lower()
    match = _DEADLINE_MAGNITUDE_RE.search(s)
    if match:
        magnitude = int(match.group(1))
        unit = match.group(3)
        seconds = Fraction(magnitude * _DEADLINE_UNIT_SECONDS[unit])
        if unit in _QUALIFIED_UNIT_FACTOR and _DEADLINE_QUALIFIER_RE.search(match.group(2)):
            seconds *= _QUALIFIED_UNIT_FACTOR[unit]
        return _duration_steps(seconds)
    for unit, unit_seconds in _DEADLINE_UNIT_SECONDS.items():
        if unit in s:
            return _duration_steps(unit_seconds)
    return default


def _has_deadline_magnitude(deadline_str: Optional[str]) -> bool:
    """
    True if `deadline_str` contains a genuine elapsed-time magnitude
    _parse_deadline_steps() can compute a value *from* — a leading number
    adjacent to a recognised unit word (`_DEADLINE_MAGNITUDE_RE`). False for
    every case where that function would fall back to its bare `default`
    instead: no digit at all (e.g. "referral episode", a word-form
    magnitude like "thirty days", a bare unit word with no digit, or no
    deadline string at all).

    Exists because _parse_deadline_steps() always returns a plain `int` —
    it cannot distinguish "we computed 5 because the deadline genuinely
    means 5 steps" from "we returned the bare default because there was
    nothing to compute from at all." check_live_violations() needs exactly
    that distinction (see its docstring and
    docs/CONCEPTS_INDEX.md's "referral episode" finding, 2026-08-29): a
    burden whose deadline carries no real magnitude must never be
    tick-violated on a guessed value, so it has to know *before* calling
    _parse_deadline_steps() whether a real value exists to compute.

    Deliberately checks for "any digit adjacent to a unit word" rather than
    "the string contains a digit character anywhere" — a digit that isn't
    part of a genuine magnitude (e.g. an absolute calendar date like
    "by 2026-05-20", which appears only on a permit today, not a burden,
    so this distinction doesn't currently change any behaviour, but would
    if a future burden ever used a deadline shaped like that) is exactly
    as unusable as no digit at all, and should be treated the same way.
    _parse_deadline_steps() itself does not make this distinction — it
    only has an int to return — so this sibling function exists to make it
    without changing that function's return type or its many other
    callers (el_kripke.py's Kripke world-expansion in particular, which is
    unaffected by this fix — see check_live_violations()'s docstring for
    why that's a deliberately separate, still-open question).

    2.1.0-6: a string containing a calendar date (_DATE_SHAPE_RE) has no
    magnitude, whatever follows it. Both Kripke builders take this
    predicate (_build_enforceable_deadlines()), so engine and verifier
    change together.
    """
    if not deadline_str:
        return False
    if _DATE_SHAPE_RE.search(deadline_str):  # 2.1.0-6: a date is no duration
        return False
    return bool(_DEADLINE_MAGNITUDE_RE.search(deadline_str.lower()))


def _priority_weight(priority_str: Optional[str]) -> float:
    """
    §C.3: Convert a PriorityLevel string (AM-15) to a numeric weight.

    Duplicated verbatim from el_kripke.py's identical helper — same
    circular-import rationale as _find_action_for_burden above. el_kripke.py
    keeps its own copy since it is used far more widely there than just by
    the descriptor-building logic that moved here.

      critical → 1.00   (must not be violated under any circumstances)
      high     → 0.75   (strongly preferred to discharge)
      normal   → 0.50   (default — equal weight)
      low      → 0.25   (desirable but not critical)
    """
    return {
        "critical": 1.00,
        "high":     0.75,
        "normal":   0.50,
        "low":      0.25,
    }.get(priority_str or "normal", 0.50)


def _commitment_root_for_token(model: Any, token_name: str) -> Optional[Tuple[str, str]]:
    """Returns (actor_name, obligation_text) for token_name's own Commitment,
    if one exists, else None.

    AM-88a: added here, mirroring el_kripke.py's identical function of the
    same name (not yet shared — el_kripke.py keeps its own copy for now;
    AM-88b switches it to import this one instead), so el_engine.py's
    walk_chain() below can apply the same AM-52 token_group-membership
    guard el_kripke.py's _delegation_chain_for_token() already had —
    without this, a Delegation's
    transfers_token_group is trusted as a genuine transfer path for ANY
    member token, even one with its own independent Commitment that this
    Delegation has nothing to do with (confirmed live: without this guard,
    referralInitiationBurden/clinicalHandoverBurden in
    scenarios/gp_referral/gp_referral_scenario.el pick up a spurious second
    hop, 'GPPracticeParty' -> 'SpecialistClinician', purely from group
    co-membership with referralResponseBurden/assessmentSchedulingBurden,
    which ARE genuinely transferred by that Delegation).

    Rewritten in el_engine.py's own idiom (inline type-name filtering)
    rather than dragging el_kripke.py's _collect()/_obj_name() utilities
    along — confirmed exactly equivalent: _obj_name(ref) is
    getattr(ref, "name", None), and _collect(model, "Commitment") is
    [c for c in model.elements if type(c).__name__ == "Commitment"]."""
    for c in model.elements:
        if type(c).__name__ != "Commitment":
            continue
        burden_ref = getattr(c, "burden", None)
        if burden_ref and getattr(burden_ref, "name", None) == token_name:
            actor_name = getattr(getattr(c, "actor", None), "name", None)
            if actor_name:
                return actor_name, c.obligation
    return None


def _build_obligation_descriptors(model: Any) -> Dict[str, ObligationDescriptor]:
    """
    Extract ObligationDescriptor for each burden that appears in at least
    one CommitmentDecl, ViolationResponse, Authorization, or DelegationDecl.

    Algorithm:
    1. Index all BurdenDecl elements by name.
    2. For each of the three root constructs that create a burden
       (Commitment, ViolationResponse, Authorization), resolve
       (burden_name, actor_name, obl_text) and hand off to the shared
       _add_descriptor() closure below.
    3. Walk the delegation graph forward to find the current holder.
    4. Record the full accountability chain.

    AM-86: added the ViolationResponse and Authorization roots (previously
    only Commitment was iterated, leaving escalationNoticeBurden-shaped
    burdens structurally absent from the Kripke model — see
    docs/CONCEPTS_INDEX.md's now-resolved "escalationNoticeBurden has no
    ObligationDescriptor" finding).
    """
    # Index burdens by name.
    # The grammar uses DeonticToken for all token kinds (burden/permit/embargo);
    # we filter by kind == "burden". (AM-18 renamed DeonticTokenDecl → DeonticToken)
    burdens: Dict[str, Any] = {
        t.name: t
        for t in model.elements
        if type(t).__name__ == "DeonticToken" and getattr(t, "kind", None) == "burden"
    }

    # Build delegation graph: from_name → list of
    # (to_name, obligation_text, sub_delegation_allowed, revocable,
    #  burden_name, group_tokens)
    # burden_name/group_tokens are AM-88a's structural transfer signals
    # (mutually exclusive per V-NEW-10), mirroring el_kripke.py's
    # _delegation_chain_for_token() (AM-51/52); None/None for a Delegation
    # with neither field, which falls back to free-text matching below.
    # (duplicates el_reasoner.delegation_graph but avoids import)
    del_graph: Dict[str, List[Tuple[str, str, bool, bool, Optional[str], Optional[FrozenSet[str]]]]] = {}
    for d in model.elements:
        if type(d).__name__ != "Delegation":  # AM-18: DelegationDecl → Delegation
            continue
        from_name = getattr(getattr(d, "delegator", None), "name", None)
        to_name   = getattr(getattr(d, "delegate", None), "name", None)
        if from_name and to_name:
            burden_ref  = getattr(d, "burden", None)
            burden_name = getattr(burden_ref, "name", None) if burden_ref is not None else None
            group_ref   = getattr(d, "token_group", None)
            group_tokens = (
                frozenset(getattr(t, "name", None) for t in getattr(group_ref, "tokens", []))
                if group_ref is not None else None
            )
            del_graph.setdefault(from_name, []).append((
                to_name,
                d.obligation,
                getattr(d, "sub_delegation_allowed", False),
                getattr(d, "revocable", False),
                burden_name,
                group_tokens,
            ))

    def walk_chain(start: str, obl_text: str, token_name: str) -> Tuple[List[str], bool, bool]:
        """DFS to leaf; returns ([start, …, leaf], sub_delegation_allowed,
        revocable) — the last two taken from the Delegation that produced
        the FINAL hop of THIS token's own walk (False/False if the walk
        took zero hops), replacing AM-88a's pre-fix behaviour of scanning
        all Delegations afterward for "the last one whose delegate ==
        holder", which silently mixed unrelated tokens' delegations
        together whenever two lineages converged on the same holder and
        made the result depend on declaration order.

        AM-88a: structural-first matching, mirroring el_kripke.py's
        _delegation_chain_for_token() (AM-51/52) field-by-field, including
        its fallthrough order: a Delegation transfers token_name if its
        transfers_burden names it directly, OR ELSE (not "OR" — checked
        only when the burden field is absent or names a different token)
        token_name is a member of its transfers_token_group AND EITHER the
        token has no Commitment of its own (trusted unconditionally — e.g.
        a token rooted at ViolationResponse/Authorization instead) OR that
        Commitment's own obligation text is contained in this Delegation's
        obligation text (AM-52 text-relevance guard, rejecting a
        token_group match that's pure incidental co-membership with an
        unrelated Commitment-rooted token — see
        _commitment_root_for_token()'s docstring for the concrete
        gp_referral_scenario.el case this guards against).

        V-NEW-10 declares transfers_burden/transfers_token_group mutually
        exclusive, but does not make matching unambiguous in practice: at
        least one real scenario (gp_referral_scenario.el's
        gpToSpecialistDelegation) violates it today (parsed with
        validate=False, so the violation goes unenforced — logged
        separately, out of scope here) and declares BOTH fields. The
        fallthrough above is what makes such a Delegation still resolve
        correctly for a *different* group member than the one its burden
        field names directly — checking burden first and stopping there
        regardless of match would silently ignore the group field whenever
        both happen to be set, unlike el_kripke.py's version.

        Unlike el_kripke.py's version, no reachability conjunct is needed:
        this is a forward walk that only ever considers del_graph[current]
        — i.e. Delegations whose delegator IS the already-verified current
        chain node — so structural continuity from `start` is guaranteed
        by construction, not by a separate check.

        Free-text obligation-substring matching remains the fallback for a
        Delegation with NEITHER field set (ground-truth confirmed empty
        across the corpus by AM-54; the grammar still permits it).

        AM-88a, open item logged in docs/CONCEPTS_INDEX.md, not fixed here:
        keeping candidates[0] below means more than one structurally
        matching outgoing Delegation for the same token from the same node
        is resolved by declaration order — such a spec is ill-formed
        (§6.4.1/§7.8.7: a token has exactly one active holder) and the
        validator does not currently flag it.
        """
        commitment_root = _commitment_root_for_token(model, token_name)
        chain: List[str] = [start]
        visited: Set[str] = {start}
        current = start
        sda, rev = False, False
        while True:
            candidates: List[Tuple[str, str, bool, bool]] = []
            for to, oblt, hop_sda, hop_rev, burden_name, group_tokens in del_graph.get(current, []):
                if burden_name is None and group_tokens is None:
                    matched = obl_text.lower() in oblt.lower()
                else:
                    matched = burden_name is not None and burden_name == token_name
                    if not matched and group_tokens is not None and token_name in group_tokens:
                        if commitment_root is None:
                            matched = True
                        else:
                            _, commitment_obligation = commitment_root
                            matched = commitment_obligation.lower() in oblt.lower()
                if matched:
                    candidates.append((to, oblt, hop_sda, hop_rev))
            if not candidates or candidates[0][0] in visited:
                break
            to, oblt, sda, rev = candidates[0]
            chain.append(to)
            visited.add(to)
            current = to
        return chain, sda, rev

    descriptors: Dict[str, ObligationDescriptor] = {}

    def _add_descriptor(burden_name: Optional[str], actor_name: Optional[str], obl_text: str,
                        follow: bool = True) -> None:
        """Shared tail logic for every root construct that creates a burden.
        AM-86: extracted from the Commitment-only loop this function used to
        be, so ViolationResponse and Authorization can feed the same chain-
        walking / descriptor-construction logic without duplicating it.
        2.6.0-6: with follow=False no Delegation is followed, and actor_name
        is the holder."""
        if not burden_name or not actor_name:
            return
        burden = burdens.get(burden_name)
        if burden is None:
            return

        deadline_str        = deadline_text(burden)   # 2.2.0-7
        chain, sda, rev     = (walk_chain(actor_name, obl_text, burden_name) if follow
                               else ([actor_name], False, False))
        holder              = chain[-1]

        # P6: extract event wiring from the burden token
        triggered_by = getattr(getattr(burden, "triggered_by", None), "name", None)
        fires_event  = getattr(getattr(burden, "discharged_by", None), "name", None)
        # fires_event: DeonticToken.discharged_by names the event that
        # discharges this obligation, whoever emits it (AM-113; see the
        # ObligationDescriptor field).

        # Tier 1: explicit for_action on the DeonticToken grammar attribute
        # Tier 2: structural search through community Role → Action → ConditionalAction
        for_action = getattr(burden, "for_action", None) or None
        if for_action is None:
            for_action = _find_action_for_burden(model, burden_name)

        descriptors[burden_name] = ObligationDescriptor(
            obligation_id=burden_name,
            obligation_text=obl_text,
            deadline_steps=_parse_deadline_steps(deadline_str),
            holder=holder,
            chain=chain,
            revocable=rev,
            sub_delegation_allowed=sda,
            discharge_mode=getattr(burden, "discharge_mode", "") or "eventual",
            priority_weight=_priority_weight(getattr(burden, "priority", None)),
            triggered_by=triggered_by,
            fires_event=fires_event,
            for_action=for_action,
        )

    # Root 1: Commitment (§6.6.2, §7.10.3) — unchanged behavior/order from
    # pre-AM-86. Always has a mandatory .obligation STRING.
    for c in model.elements:
        if type(c).__name__ != "Commitment":  # AM-18: CommitmentDecl → Commitment
            continue
        burden_name = getattr(getattr(c, "burden", None), "name", None)
        actor_name  = getattr(getattr(c, "actor", None), "name", None)
        obl_text    = getattr(c, "obligation", burden_name)
        _add_descriptor(burden_name, actor_name, obl_text)

    # Root 2: ViolationResponse.creates_burden (§6.3.8, §7.8.6 NOTE 2) — AM-86.
    # Only when creates_burden is actually set (optional grammar field).
    # actor_name comes from .obligates (parsed attribute: responding_actor),
    # mirroring AM-56's Layer-2 precedent (el_reasoner.ultimate_accountability()
    # already treats this as a valid accountability root). No .obligation
    # field exists on this construct; falls back to burden_name, same
    # fallback shape Commitment's own obl_text extraction already uses.
    for vr in model.elements:
        if type(vr).__name__ != "ViolationResponse":
            continue
        burden_name = getattr(getattr(vr, "creates_burden", None), "name", None)
        if burden_name is None:
            continue
        actor_name = getattr(getattr(vr, "responding_actor", None), "name", None)
        # AM-115: creates_burden_for_role — the burden goes to the role's
        # filler (first `fills` statement, as the engine grants to each
        # filler); none, no descriptor ([W-29]).
        burden_role = getattr(getattr(vr, "burden_role", None), "name", None)
        if burden_role:
            actor_name = next((a for a, r in role_fillers(model) if r == burden_role), None)
        obl_text   = getattr(vr, "description", None) or burden_name
        # 2.6.0-6: fire_violation_responses() grants the burden to this party
        # and reads no Delegation, so none is followed. With a Commitment for
        # the same burden there are two copies and one descriptor: that one
        # still follows the Commitment's delegation, and the status route
        # withholds its answers (el_api._response_second_duty()).
        _add_descriptor(burden_name, actor_name, obl_text,
                        follow=_commitment_root_for_token(model, burden_name) is not None)

    # Root 3: Authorization.auth_burden (§6.6.4, §7.10.2, §7.8.8.4) — AM-86.
    # Grammar keyword is 'creates_burden_on_authority'; parsed attribute name
    # is auth_burden. Only when set (optional field). actor_name comes from
    # .authority — "the authority grants a permit AND undertakes a burden to
    # facilitate" (grammar's own comment on Authorization). Zero live usage
    # in the corpus as of AM-86; closed proactively before anything depends
    # on it, same shape as AM-82/T9.
    for auth in model.elements:
        if type(auth).__name__ != "Authorization":
            continue
        burden_name = getattr(getattr(auth, "auth_burden", None), "name", None)
        if burden_name is None:
            continue
        actor_name = getattr(getattr(auth, "authority", None), "name", None)
        obl_text   = getattr(auth, "description", None) or burden_name
        _add_descriptor(burden_name, actor_name, obl_text)

    # Second pass: Delegation elements that transfer a token_group (§7.8.7 NOTE).
    # These obligations are held by the delegate but may not have a Commitment.
    for d in model.elements:
        if type(d).__name__ != "Delegation":
            continue
        group_ref = getattr(d, "token_group", None)
        if group_ref is None:
            continue
        delegate_name = getattr(getattr(d, "delegate", None), "name", None)
        if not delegate_name:
            continue
        for tok_ref in getattr(group_ref, "tokens", []):
            burden_name = getattr(tok_ref, "name", None)
            if not burden_name or burden_name in descriptors:
                continue
            burden = burdens.get(burden_name)
            if burden is None:
                continue
            triggered_by = getattr(getattr(burden, "triggered_by", None), "name", None)
            fires_event  = getattr(getattr(burden, "discharged_by", None), "name", None)
            for_action = getattr(burden, "for_action", None) or None
            if for_action is None:
                for_action = _find_action_for_burden(model, burden_name)
            deadline_str = deadline_text(burden)   # 2.2.0-7
            descriptors[burden_name] = ObligationDescriptor(
                obligation_id=burden_name,
                obligation_text=burden_name,
                deadline_steps=_parse_deadline_steps(deadline_str),
                holder=delegate_name,
                chain=[delegate_name],
                revocable=getattr(d, "revocable", False),
                sub_delegation_allowed=getattr(d, "sub_delegation_allowed", False),
                discharge_mode=getattr(burden, "discharge_mode", "") or "eventual",
                priority_weight=_priority_weight(getattr(burden, "priority", None)),
                triggered_by=triggered_by,
                fires_event=fires_event,
                for_action=for_action,
            )

    return descriptors


def token_from_spec(spec, token_name: str, holder: str, granted_at_tick: int) -> TokenInstance:
    """
    Construct a TokenInstance from a top-level DeonticToken in the spec.

    Raises KeyError if token_name is not found.
    """
    for el in spec.elements:
        if type(el).__name__ == "DeonticToken" and el.name == token_name:
            return TokenInstance(
                token_name=el.name,
                kind=el.kind,
                holder=holder,
                state=el.state or "active",
                discharge_mode=el.discharge_mode or "eventual",
                priority=el.priority or "normal",
                granted_at_tick=granted_at_tick,
                deadline=deadline_text(el),   # 2.2.0-7: the resolved text
                for_action=(
                    getattr(el, "for_action", None)
                    or _find_action_for_burden(spec, el.name)
                ),
            )
    raise KeyError(f"DeonticToken '{token_name}' not found in spec")


def revoke_authorization(
    state: WorldState, spec, authorization_name: str
) -> Tuple[WorldState, TransitionRecord]:
    """
    AM-31: Withdraw a revocable Authorization at runtime.

    1. Transitions the granted permit's TokenInstance(s) to 'superseded'.
    2. Activates the on_revocation embargo — transitions it if already
       granted, otherwise instantiates and grants it fresh to the permit's
       former holder.
    3. Returns a TransitionRecord documenting the revocation for the ledger.

    2.5.0-1: 'expired' is final for that instance. After the strict guard,
    if every instance of the permit is expired, the revoke changes nothing:
    outcome 'ok', the input state with its tick, no embargo, no token events
    and one note line per instance. With other instances beside them, the
    expired ones are skipped (_apply_revocation()).

    Raises KeyError if authorization_name is not declared, or has no
    on_revocation embargo (AM-31-V2 catches this at spec-validation time;
    this is a runtime defensive check).
    """
    auth = None
    for el in spec.elements:
        if type(el).__name__ == "Authorization" and el.name == authorization_name:
            auth = el
            break
    if auth is None:
        raise KeyError(f"Authorization '{authorization_name}' not found in spec")

    # on_revocation_embargo is a plain ID: absent → "" per textX default, not None
    if not getattr(auth, "on_revocation_embargo", ""):
        raise KeyError(f"Authorization '{authorization_name}' has no on_revocation embargo")

    tick = state.tick

    blocking = _unaddressed_strict_burdens(state)
    if blocking:
        reason = _strict_block_reason(blocking, "before the authorization can be revoked")
        return _blocked(state, auth.authority.name, f"revoke:{authorization_name}", reason, tick)

    instances = [t for t in state.tokens
                 if t.token_name == auth.permit.name and t.kind == "permit"]
    if instances and all(t.state == "expired" for t in instances):
        return state, TransitionRecord(
            tick=tick,
            actor_name=auth.authority.name,
            action_name=f"revoke:{authorization_name}",
            outcome="ok",
            discharged=(),
            effects=tuple(_revoke_note_lines(instances)),
            violations=(),
        )

    tokens, effects_log = _apply_revocation(state.tokens, spec, auth, tick)

    new_state = state.with_tokens(tokens).with_tick(tick + 1)
    record = TransitionRecord(
        tick=tick,
        actor_name=auth.authority.name,
        action_name=f"revoke:{authorization_name}",
        outcome="ok",
        discharged=(),
        effects=tuple(effects_log),
        violations=(),
        token_events=_token_events(state.tokens, new_state.tokens, tick, auth.authority.name,
                                   "revocation", authorization_name),
    )
    return new_state, record


def _revoke_note_lines(instances) -> List[str]:
    """2.5.0-1: one line for each expired instance a revoke leaves alone, in
    the wording of `effect activate` (2.4.1-1)."""
    return [
        f"revoke '{t.token_name}' had no effect: '{t.holder}' holds it expired"
        for t in instances
        if t.state == "expired"
    ]


def _apply_revocation(
    tokens_in, spec, auth, tick: int
) -> Tuple[List[TokenInstance], List[str]]:
    """
    AM-104: the token effects of revoking Authorization `auth` — steps 1
    and 2 of revoke_authorization() — with no strict-mode guard and no
    tick or ledger handling. Returns (tokens, effects_log).

    revoke_authorization() applies its strict guard first, then calls
    this. A terminate ViolationResponse calls it directly from
    fire_violation_responses(): a response is an institutional act, not
    an ordinary governed action, so it may revoke while a strict burden
    is actionable. Step 3.5 is unchanged for advance().

    2.5.0-1: an expired instance is skipped and gets a note line, on the
    direct route and on the response routes. The test is the state, not
    _permit_usable(): a response's revoke ignores time, so an active permit
    past its limit is still revoked. A new embargo goes to the first holder
    not expired, in any state; an embargo that already exists keeps its
    holder.
    """
    permit_name = auth.permit.name
    embargo_name = auth.on_revocation_embargo
    effects_log: List[str] = []

    # 1 — supersede the granted permit(s)
    instances = [t for t in tokens_in if t.token_name == permit_name and t.kind == "permit"]
    holders = [t.holder for t in instances if t.state != "expired"]
    tokens = [
        _transition(t, "superseded")
        if t.token_name == permit_name and t.kind == "permit" and t.state != "expired"
        else t
        for t in tokens_in
    ]
    effects_log.append(f"superseded permit '{permit_name}'")
    effects_log.extend(_revoke_note_lines(instances))

    # 2 — activate the on_revocation embargo
    if any(t.token_name == embargo_name for t in tokens):
        tokens = [
            _transition(t, "active") if t.token_name == embargo_name else t
            for t in tokens
        ]
    else:
        target = holders[0] if holders else auth.authority.name
        tokens.append(_transition(token_from_spec(spec, embargo_name, target, tick), "active"))
    effects_log.append(f"activated embargo '{embargo_name}'")
    return tokens, effects_log


def reinstate_authorization(
    state: WorldState, spec, authorization_name: str
) -> Tuple[WorldState, TransitionRecord]:
    """
    R30 Option B: (Re-)establish a revocable Authorization's grant at runtime.

    Mirrors revoke_authorization() in reverse:
    1. Transitions the granted permit's TokenInstance to 'active' — if one
       already exists (most likely 'superseded' from a prior revoke),
       reuses it; otherwise instantiates and grants it fresh (first-time
       grant, no prior revoke). This single branch correctly handles both
       cases without needing to distinguish them explicitly.
    2. Lifts the on_revocation embargo — if a TokenInstance for it exists
       and is 'active', transitions it to 'lifted' (a state distinct from
       'superseded': 'superseded' means a Permit lost governance to an
       Embargo taking over the same action; 'lifted' means an Embargo's
       own restriction has been rescinded — the opposite relationship).
       If no embargo TokenInstance exists at all, there is nothing to
       lift — unlike revoke's embargo branch, reinstate never creates an
       embargo token.
    3. Returns a TransitionRecord documenting the reinstatement for the
       ledger.

    2.5.0-1: 'expired' is final for that instance; only a new grant brings
    it back. After the strict guard, if every instance of the permit is
    expired, the reinstate is refused: outcome 'blocked', a reason naming
    the expiry, empty effects, the input state with its tick, the embargo
    untouched. With other instances beside them, the expired ones are
    skipped with no note line, and the first instance not expired decides
    as above. Step 2 still lifts an active embargo. So with several holders
    the result depends on list order (docs/CONCEPTS_INDEX.md).

    Raises KeyError if authorization_name is not declared, or has no
    on_revocation embargo — same defensive check as revoke_authorization().
    """
    auth = None
    for el in spec.elements:
        if type(el).__name__ == "Authorization" and el.name == authorization_name:
            auth = el
            break
    if auth is None:
        raise KeyError(f"Authorization '{authorization_name}' not found in spec")

    permit_name = auth.permit.name
    # on_revocation_embargo is a plain ID: absent → "" per textX default, not None
    embargo_name = getattr(auth, "on_revocation_embargo", "")
    if not embargo_name:
        raise KeyError(f"Authorization '{authorization_name}' has no on_revocation embargo")

    tick = state.tick

    blocking = _unaddressed_strict_burdens(state)
    if blocking:
        reason = _strict_block_reason(blocking, "before the authorization can be reinstated")
        return _blocked(state, auth.authority.name, f"reinstate:{authorization_name}", reason, tick)

    instances = [t for t in state.tokens if t.token_name == permit_name and t.kind == "permit"]
    not_expired = [t for t in instances if t.state != "expired"]
    if instances and not not_expired:
        reason = f"permit '{permit_name}' has expired; only a new grant restores it"
        return _blocked(state, auth.authority.name, f"reinstate:{authorization_name}", reason, tick)

    effects_log: list[str] = []

    # 1 — (re-)activate the permit. Only append to effects_log when a real
    # state change happens — mirrors fire_event()'s convention (empty
    # effects means nothing was activated). With an 'ok' outcome,
    # handle_consent_event() reads that to distinguish "already_active"
    # from "reinstated"; a refusal is outcome 'blocked', returned above,
    # and also has empty effects, so effects alone do not say which.
    if not_expired and not_expired[0].state == "active":
        tokens = list(state.tokens)
    elif not_expired:
        # 2.5.0-1: _activate() keeps a stamp and stamps a permit that was
        # never active. Another holder's instance that is already active
        # keeps its clock, so it is left as it is. An expired one is final.
        tokens = [
            _activate(t, tick)
            if t.token_name == permit_name and t.kind == "permit"
            and t.state not in ("active", "expired")
            else t
            for t in state.tokens
        ]
        effects_log.append(f"activated permit '{permit_name}'")
    else:
        # First-time grant: no prior permit TokenInstance to reactivate.
        # Target the Authorization's declared recipient. to_role is not
        # resolved to a concrete actor anywhere in this codebase (same
        # degrade-gracefully convention as _build_permit_descriptors's
        # Tier-2), so fall back to the authority as a last resort.
        target = auth.authorized_agent.name if auth.authorized_agent else auth.authority.name
        tokens = list(state.tokens) + [
            _transition(token_from_spec(spec, permit_name, target, tick), "active")
        ]
        effects_log.append(f"activated permit '{permit_name}'")

    # 2 — lift the on_revocation embargo, if one is currently active
    if any(t.token_name == embargo_name and t.state == "active" for t in tokens):
        tokens = [
            _transition(t, "lifted") if t.token_name == embargo_name else t
            for t in tokens
        ]
        effects_log.append(f"lifted embargo '{embargo_name}'")

    new_state = state.with_tokens(tokens).with_tick(tick + 1)
    record = TransitionRecord(
        tick=tick,
        actor_name=auth.authority.name,
        action_name=f"reinstate:{authorization_name}",
        outcome="ok",
        discharged=(),
        effects=tuple(effects_log),
        violations=(),
        token_events=_token_events(state.tokens, new_state.tokens, tick, auth.authority.name,
                                   "reinstatement", authorization_name),
    )
    return new_state, record


def revoke_delegation(
    state: WorldState, spec, delegation_name: str
) -> Tuple[WorldState, TransitionRecord]:
    """
    AM-81: Revoke a revocable Delegation at runtime, reassigning its
    burden's holder from the delegate back to the delegator.

    Scoped narrowly (AM-81): single `transfers_burden` Delegations only —
    a Delegation using `transfers_token_group` is out of scope and raises
    KeyError. See reinstate_delegation() (AM-84) for the reverse direction.

    1. Raises KeyError if delegation_name is not declared.
    2. Raises KeyError if delegation.revocable is not True — enforced
       properly here, unlike revoke_authorization()'s existing looseness
       (a known, separately-tracked gap; not carried over into this path).
    3. Raises KeyError if delegation.burden is not set (i.e. this is a
       transfers_token_group delegation) — out of scope this pass.
    4. Blocked (not raised) while an unaddressed strict burden is
       outstanding elsewhere — same guard/reason convention as
       revoke_authorization()/reinstate_authorization().
    5. No-op (outcome='ok', empty effects) if no live 'active'
       TokenInstance for the burden is currently held by the delegate —
       already discharged/violated, or never delegated to that holder.
       'active', not 'pending': no burden anywhere in this codebase is
       ever granted or left 'pending' while delegated — 'pending' means
       AM-57's unrelated TokenGroup any_discharged sibling-masking state,
       and matching on it here would make this function a permanent
       no-op against every real scenario (confirmed empirically against
       referral_scenario.el before fixing this). Mirrors
       reinstate_authorization()'s "already_active" convention for
       distinguishing a real effect from a no-op.
    6. Otherwise reassigns that token's holder to the delegator; its
       state is left unchanged (still 'active').
    """
    deleg = None
    for el in spec.elements:
        if type(el).__name__ == "Delegation" and el.name == delegation_name:
            deleg = el
            break
    if deleg is None:
        raise KeyError(f"Delegation '{delegation_name}' not found in spec")

    if not deleg.revocable:
        raise KeyError(f"Delegation '{delegation_name}' is not revocable")

    if deleg.burden is None:
        raise KeyError(
            f"Delegation '{delegation_name}' has no direct burden "
            "(transfers_token_group delegations are out of scope for AM-81)"
        )

    tick = state.tick
    delegator_name = deleg.delegator.name
    delegate_name = deleg.delegate.name
    burden_name = deleg.burden.name

    blocking = _unaddressed_strict_burdens(state)
    if blocking:
        reason = _strict_block_reason(blocking, "before the delegation can be revoked")
        return _blocked(state, delegator_name, f"revoke_delegation:{delegation_name}", reason, tick)

    if not any(
        t.token_name == burden_name and t.kind == "burden"
        and t.holder == delegate_name and t.state == "active"
        for t in state.tokens
    ):
        record = TransitionRecord(
            tick=tick,
            actor_name=delegator_name,
            action_name=f"revoke_delegation:{delegation_name}",
            outcome="ok",
            discharged=(),
            effects=(),
            violations=(),
        )
        return state, record

    tokens = [
        _reassign_holder(t, delegator_name)
        if t.token_name == burden_name and t.kind == "burden"
        and t.holder == delegate_name and t.state == "active"
        else t
        for t in state.tokens
    ]
    effects_log = (f"reassigned '{burden_name}' from '{delegate_name}' to '{delegator_name}'",)

    new_state = state.with_tokens(tokens).with_tick(tick + 1)
    record = TransitionRecord(
        tick=tick,
        actor_name=delegator_name,
        action_name=f"revoke_delegation:{delegation_name}",
        outcome="ok",
        discharged=(),
        effects=effects_log,
        violations=(),
        token_events=_token_events(state.tokens, new_state.tokens, tick, delegator_name,
                                   "delegation_revoked", delegation_name),
    )
    return new_state, record


def reinstate_delegation(
    state: WorldState, spec, delegation_name: str
) -> Tuple[WorldState, TransitionRecord]:
    """
    AM-84: Reinstate a previously-revoked Delegation at runtime, reassigning
    its burden's holder from the delegator back to the delegate. Closes the
    one-way gap AM-81 deliberately left open in revoke_delegation() — same
    scope, not a reopening of AM-81's other scope decisions.

    Simpler than reinstate_authorization()'s mirror of revoke_authorization():
    delegation revocation never creates a new token (no embargo-equivalent),
    it only moves an existing Burden's holder — so there is no first-time-
    grant branch to handle here, just "is it currently with the delegator,
    and if so move it back."

    1. Raises KeyError if delegation_name is not declared.
    2. Raises KeyError if delegation.revocable is not True — same
       precondition as revoke_delegation().
    3. Raises KeyError if delegation.burden is not set (i.e. this is a
       transfers_token_group delegation) — out of scope, same as
       revoke_delegation().
    4. Blocked (not raised) while an unaddressed strict burden is
       outstanding elsewhere — same guard/reason convention as
       revoke_delegation()/reinstate_authorization(): reinstating doesn't
       discharge anything either.
    5. No-op (outcome='ok', empty effects) if no live 'active'
       TokenInstance for the burden is currently held by the delegator —
       already back with the delegate, or discharged/violated.
    6. Otherwise reassigns that token's holder back to the delegate via the
       existing _reassign_holder() helper (AM-81); its state is left
       unchanged (still 'active').
    """
    deleg = None
    for el in spec.elements:
        if type(el).__name__ == "Delegation" and el.name == delegation_name:
            deleg = el
            break
    if deleg is None:
        raise KeyError(f"Delegation '{delegation_name}' not found in spec")

    if not deleg.revocable:
        raise KeyError(f"Delegation '{delegation_name}' is not revocable")

    if deleg.burden is None:
        raise KeyError(
            f"Delegation '{delegation_name}' has no direct burden "
            "(transfers_token_group delegations are out of scope for AM-81/AM-84)"
        )

    tick = state.tick
    delegator_name = deleg.delegator.name
    delegate_name = deleg.delegate.name
    burden_name = deleg.burden.name

    blocking = _unaddressed_strict_burdens(state)
    if blocking:
        reason = _strict_block_reason(blocking, "before the delegation can be reinstated")
        return _blocked(state, delegator_name, f"reinstate_delegation:{delegation_name}", reason, tick)

    if not any(
        t.token_name == burden_name and t.kind == "burden"
        and t.holder == delegator_name and t.state == "active"
        for t in state.tokens
    ):
        record = TransitionRecord(
            tick=tick,
            actor_name=delegator_name,
            action_name=f"reinstate_delegation:{delegation_name}",
            outcome="ok",
            discharged=(),
            effects=(),
            violations=(),
        )
        return state, record

    tokens = [
        _reassign_holder(t, delegate_name)
        if t.token_name == burden_name and t.kind == "burden"
        and t.holder == delegator_name and t.state == "active"
        else t
        for t in state.tokens
    ]
    effects_log = (f"reassigned '{burden_name}' from '{delegator_name}' to '{delegate_name}'",)

    new_state = state.with_tokens(tokens).with_tick(tick + 1)
    record = TransitionRecord(
        tick=tick,
        actor_name=delegator_name,
        action_name=f"reinstate_delegation:{delegation_name}",
        outcome="ok",
        discharged=(),
        effects=effects_log,
        violations=(),
        token_events=_token_events(state.tokens, new_state.tokens, tick, delegator_name,
                                   "delegation_reinstated", delegation_name),
    )
    return new_state, record


def claim(
    state: WorldState, spec, token_name: str, actor_name: str,
) -> Tuple[WorldState, TransitionRecord]:
    """
    DN_005 §3 Option C: actor_name takes a claimable burden, and performs
    nothing. The token changes are those of advance()'s claim step, by the
    same code (_claim_burdens()): the burden becomes active and its
    claimable siblings in an any_discharged group lapse. The burden's
    for_action is not run, so no effect, event, role fill or discharge
    happens; the actor performs it later through advance(), which then
    discharges the burden. The specification need not declare an accept
    Evaluation: the call is the acceptance.

    The record is 'ok', with action_name "claim:<token_name>", which is
    also the cause_ref (cause 'action') of the claimed burden's token
    event. The tick advances by one, as for every applied act.

    Refused with a blocked record that carries for_action as its
    action_name:
    - when actor_name is not enrolled, or fills no role declaring
      for_action: a duty is taken only by an actor that may perform it;
    - while an enrolled holder has an active strict burden, as decline()
      and advance_clock() are: time may not pass then.
    The permits, embargoes and preconditions of for_action are not
    checked here; they apply when the work is performed.

    Raises KeyError if token_name is not declared as a DeonticToken
    in spec.elements (spec-level error, mirrors discharge_burden()).

    Returns a blocked TransitionRecord (not an exception) if no
    matching 'claimable' TokenInstance held by actor_name currently
    exists — a genuine runtime/state condition, not a spec error.
    """
    token_el = None
    for el in spec.elements:
        if type(el).__name__ == "DeonticToken" and el.name == token_name:
            token_el = el
            break
    if token_el is None:
        raise KeyError(f"DeonticToken '{token_name}' not found in spec")

    tick = state.tick
    tok = next(
        (t for t in state.tokens
         if t.token_name == token_name and t.holder == actor_name
         and t.kind == "burden" and t.state == "claimable"),
        None,
    )
    if tok is None:
        return _blocked(
            state, actor_name, f"claim:{token_name}",
            f"no claimable '{token_name}' token held by '{actor_name}'",
            tick,
        )

    if actor_name not in {a.actor_name for a in state.actors}:
        return _blocked(state, actor_name, tok.for_action,
                        f"actor '{actor_name}' is not enrolled", tick)
    role_reason = _role_refusal(spec, state, actor_name, tok.for_action)
    if role_reason:
        return _blocked(state, actor_name, tok.for_action, role_reason, tick)

    blocking = _strict_actionable_burdens(state)
    if blocking:
        reason = _strict_block_reason(blocking, "before this action can proceed")
        return _blocked(state, actor_name, tok.for_action, reason, tick)

    effects_log: List[str] = []
    causes: dict = {}
    # One entry per claimable copy, as advance() builds its list.
    claimed = [t.token_name for t in state.tokens
               if t.token_name == token_name and t.holder == actor_name
               and t.kind == "burden" and t.state == "claimable"]
    tokens = _claim_burdens(spec, list(state.tokens), claimed, actor_name,
                            effects_log, causes)
    new_state = state.with_tokens(tokens).with_tick(tick + 1)
    label = f"claim:{token_name}"
    record = TransitionRecord(
        tick=tick,
        actor_name=actor_name,
        action_name=label,
        outcome="ok",
        discharged=(),
        effects=tuple(effects_log),
        violations=(),
        token_events=_token_events(state.tokens, new_state.tokens, tick, actor_name,
                                   "action", label, causes),
    )
    return new_state, record


def decline(
    state: WorldState, spec, token_name: str, actor_name: str,
) -> Tuple[WorldState, TransitionRecord]:
    """
    Record that actor_name declines a claimable burden, and perform
    nothing: the burden's for_action is not run, so no effect, event,
    role fill or discharge happens and no token changes. The offer stays
    open: the same actor may still claim or accept it later.

    Declining is not doing the work, so the role, permits, embargoes and
    preconditions of for_action are not checked.

    The record is 'ok', with action_name "decline:<token_name>" and the
    single effect line "declined burden '<token_name>'". It keeps
    "declined" apart from "never touched" in the caller's ledger. The
    tick advances by one, as for every applied act.

    Because it moves the tick, a decline is refused while an enrolled
    holder has an active strict burden, as advance_clock() is: time may
    not pass then. This is a rule about time, not a check on the work.
    That blocked record carries for_action as its action_name.

    Raises KeyError for an undeclared token_name, and returns a blocked
    record when actor_name holds no claimable copy, both as claim() does.
    """
    token_el = None
    for el in spec.elements:
        if type(el).__name__ == "DeonticToken" and el.name == token_name:
            token_el = el
            break
    if token_el is None:
        raise KeyError(f"DeonticToken '{token_name}' not found in spec")

    tick = state.tick
    tok = next(
        (t for t in state.tokens
         if t.token_name == token_name and t.holder == actor_name
         and t.kind == "burden" and t.state == "claimable"),
        None,
    )
    if tok is None:
        return _blocked(
            state, actor_name, f"decline:{token_name}",
            f"no claimable '{token_name}' token held by '{actor_name}'",
            tick,
        )

    blocking = _strict_actionable_burdens(state)
    if blocking:
        reason = _strict_block_reason(blocking, "before this action can proceed")
        return _blocked(state, actor_name, tok.for_action, reason, tick)

    record = TransitionRecord(
        tick=tick,
        actor_name=actor_name,
        action_name=f"decline:{token_name}",
        outcome="ok",
        discharged=(),
        effects=(f"declined burden '{token_name}'",),
        violations=(),
    )
    return state.with_tick(tick + 1), record


def discharge_burden(
    state: WorldState, spec, burden_name: str
) -> Tuple[WorldState, TransitionRecord]:
    """
    Directly discharge a Burden token by name — no Action, no actor-initiated
    step. For callers (e.g. a future FHIR bridge) that need to mark an
    obligation fulfilled based on an external signal with no corresponding
    modelled Action, the same relationship fire_event() has to advance().

    Unlike revoke_authorization()/reinstate_authorization(), a Burden's
    TokenInstance carries .holder directly — no Authorization-style
    permit/authority indirection to resolve first.

    Raises KeyError if burden_name is not declared as a DeonticToken in
    spec.elements, or is declared with a kind other than 'burden'.

    Idempotent: discharging an already-'discharged' burden, or one with no
    live TokenInstance at all (declared but never granted), is a no-op —
    outcome stays 'ok', effects and discharged both stay empty (the same
    signal reinstate_authorization() uses for its "already_active" case —
    outcome alone never distinguishes a no-op, callers must inspect
    effects). tick still advances by 1 regardless — matches revoke/
    reinstate's unconditional-advance convention, not check_live_violations'
    poll-safe exception (this is a real external call, not a repeatable
    poll). When multiple TokenInstances share burden_name (e.g. cloned to
    several holders), every open one (active or pending) is discharged, and
    any other is left as it is. actor_name is the first holder whose instance
    this call discharged; if it discharged none, the first holder of an
    instance already discharged; and 'system' if there is no instance, or if
    the call is refused because none is open.

    2.6.0-4: a claimable or lapsed instance is an offer its holder has not
    taken, so there is no work of theirs to record. If every instance is
    claimable or lapsed, the call is refused: outcome 'blocked' with the
    reason, no token change and no tick. claim() takes an offer.

    A breach stays a breach: a violated instance is not discharged by work
    reported late, so a ViolationResponse that has not fired yet still fires.
    A superseded instance ended when another duty was done. When an open
    instance is discharged beside them, each gets a "had no effect" line.
    With no instance open and none discharged, the call is refused in the
    same way, naming who holds what. So this call cannot clear a violation
    recorded by mistake.
    """
    token_el = None
    for el in spec.elements:
        if type(el).__name__ == "DeonticToken" and el.name == burden_name:
            token_el = el
            break
    if token_el is None:
        raise KeyError(f"DeonticToken '{burden_name}' not found in spec")
    if token_el.kind != "burden":
        raise KeyError(
            f"DeonticToken '{burden_name}' is a '{token_el.kind}', not a burden"
        )

    tick = state.tick
    if getattr(token_el, "standing", False):   # 2.1.0-17
        holders = [t.holder for t in state.tokens if t.token_name == burden_name]
        return _blocked(state, holders[0] if holders else "system", f"discharge:{burden_name}",
                        f"'{burden_name}' is a standing duty: it ends only at its term "
                        f"end, not by discharge_burden() (clause to be confirmed)", tick)
    effects_log: list[str] = []
    discharged_names: list[str] = []

    matching = [
        t for t in state.tokens
        if t.token_name == burden_name and t.kind == "burden"
    ]
    # 2.6.0-4: nobody has taken a claimable or lapsed instance.
    not_taken = [t for t in matching if t.state in ("claimable", "lapsed")]
    if not_taken and len(not_taken) == len(matching):
        held = _list_and([f"'{t.holder}' holds it {t.state}" for t in not_taken])
        return _blocked(state, "system", f"discharge:{burden_name}",
                        f"nobody has taken '{burden_name}', so there is no work to "
                        f"record: {held}", tick)
    newly_discharged = [t for t in matching if t.state in ("active", "pending")]
    already = [t for t in matching if t.state == "discharged"]
    # Late work does not undo a breach, and a superseded duty has ended.
    if matching and not newly_discharged and not already:
        held = _list_and([f"'{t.holder}' holds it {t.state}" for t in matching])
        return _blocked(state, "system", f"discharge:{burden_name}",
                        f"no open copy of '{burden_name}' to record work on: {held}", tick)
    holder = (newly_discharged or already)[0].holder if matching else "system"

    # AM-78: no strict-mode guard here — a successful call always discharges
    # burden_name by construction, so it can never be a no-progress action.
    tokens = [_transition(t, "discharged") if t in newly_discharged else t
              for t in state.tokens]
    if newly_discharged:
        discharged_names.append(burden_name)
        holders = sorted({t.holder for t in newly_discharged})
        effects_log.append(f"discharged burden '{burden_name}' (holder(s): {', '.join(holders)})")
        effects_log.extend(
            f"discharge '{burden_name}' had no effect: '{t.holder}' holds it {t.state}"
            for t in matching if t.state in ("violated", "superseded"))

    new_state = state.with_tokens(tokens).with_tick(tick + 1)
    record = TransitionRecord(
        tick=tick,
        actor_name=holder,
        action_name=f"discharge:{burden_name}",
        outcome="ok",
        discharged=tuple(discharged_names),
        effects=tuple(effects_log),
        violations=(),
        token_events=_token_events(state.tokens, new_state.tokens, tick, holder,
                                   "discharge_call"),
    )
    return new_state, record


def fire_event(
    state: WorldState, spec, event_name: str, source: str = "external"
) -> Tuple[WorldState, TransitionRecord]:
    """
    Directly fire a named event against state, activating any token whose
    triggered_by matches it — without requiring an Action/emits. Used for
    externally-driven events (e.g. FHIR resource state changes) that have
    no corresponding DSL action. AM-113: it also discharges every active
    burden whose discharged_by names the event, whoever holds it, as an
    emitting action does in advance().

    Mirrors revoke_authorization()'s direct-call pattern (AM-31): there is
    no calling actor the way advance() has one, so `source` documents the
    event's origin for the ledger (analogous to advance()'s actor_name
    parameter) instead of attributing it to an EnterpriseObject. Callers
    with more specific provenance (e.g. a FHIR resource id) should pass it
    via `source`; this module stays domain-generic and assumes nothing
    about the calling context.
    """
    tick = state.tick

    # AM-113: the event discharges every active burden whose discharged_by
    # names it, as an emitting action's does (advance() Step 3); a call
    # that discharges something passes the strict guard, as in Step 3.5.
    discharge_keys = _event_discharge_keys(spec, state, event_name)
    if not discharge_keys:
        blocking = _unaddressed_strict_burdens(state)
        if blocking:
            reason = _strict_block_reason(blocking, "before the event can be fired")
            return _blocked(state, source, f"fire_event:{event_name}", reason, tick)

    effects_log: list[str] = []
    causes: dict = {}
    tokens, discharged_names = _discharge(spec, list(state.tokens), discharge_keys, effects_log,
                                          causes)
    discharged_names = discharged_names + _end_standing_by_event(   # 2.1.0-18
        spec, tokens, event_name, effects_log)
    tokens, triggered_log = _activate_triggered_tokens(spec, tokens, event_name, tick)
    effects_log.extend(triggered_log)

    new_state = state.with_tokens(tokens).with_tick(tick + 1)
    record = TransitionRecord(
        tick=tick,
        actor_name=source,
        action_name=f"fire_event:{event_name}",
        outcome="ok",
        discharged=tuple(discharged_names),
        effects=tuple(effects_log),
        violations=(),
        token_events=_token_events(state.tokens, new_state.tokens, tick, source,
                                   "event", event_name, causes),
    )
    return new_state, record


def _declaration_action_for(spec, state: WorldState, declarer: str, actions, facts: dict):
    """The first declaration Action in `actions` the declarer passes every
    check for: role (AM-114), preconditions (Step 4), embargo and permit
    (Steps 5 and 6, 2.3.0-1). Returns (action, precondition lines, None,
    None), or (None, (), the first candidate's refusal, its blocked_by).
    Shared by declare_violation() and declare_breach() (2.3.0-2)."""
    first_reason = None
    first_blocked_by: Optional[TokenRef] = None   # the token behind first_reason, if any
    for candidate in actions:
        blocked_by: Optional[TokenRef] = None
        precondition_lines: Tuple[str, ...] = ()
        reason = _role_refusal(spec, state, declarer, candidate.name)
        if reason is None:
            reason, precondition_lines = _precondition_refusal(candidate.preconditions, facts)
        if reason is None:
            reason, blocked_by = _deontic_refusal(spec, state, declarer, candidate.name,
                                                  candidate)
        if reason is None:
            return candidate, precondition_lines, None, None
        if first_reason is None:
            first_reason, first_blocked_by = reason, blocked_by
    return None, (), first_reason, first_blocked_by


def declare_violation(
    state: WorldState,
    spec,
    burden_name: str,
    declarer: str,
    at_tick: int,
    facts: Optional[dict] = None,
) -> Tuple[WorldState, TransitionRecord]:
    """
    AM-115: an authorised violation declaration (§6.6.5): the declarer
    establishes, by the act itself, that a strict burden is violated.

    A strict burden is never violated by the engine's clock
    (check_live_violations() excludes it): while it is actionable the
    engine refuses advance_clock() and every non-discharging action (AM-49,
    Step 3.5), so WorldState.tick cannot measure how long its holder has
    failed to act. The declarer — in deployment an automated watchdog —
    evaluates (§6.6.7) the burden against wall-clock time, then declares.
    `at_tick` is that time in steps: ceil((now - epoch) / step duration),
    one step being _STEP_SECONDS. check_live_violations() makes the same
    evaluate-and-declare move implicitly, on the tick, for eventual burdens.

    The declaration is an Action carrying `declares_violation_of
    burden_name` (V-NEW-24: the burden is strict and the Action requires a
    permit, §7.10.4). The declarer must pass, for one such Action, the
    checks advance() applies: enrolled (Step 2), fills a role declaring the
    Action (AM-114), preconditions (Step 4, fail-safe on `facts`), no
    active embargo it holds covering the Action (Step 5), and every
    required permit held (Step 6). advance() refuses declaration Actions.

    Prohibitions, enforced here (refused, not only monitored):
      - no declaration before the deadline: every declared instance must
        satisfy at_tick - _activation_tick(instance) >= its deadline in
        steps (the two-tier lookup check_live_violations() uses), and the
        burden's deadline must carry an elapsed-time magnitude
        (_has_deadline_magnitude(), [W-19]);
      - no declaration of a burden the declarer holds;
      - a declaration produces 'violated' only: an instance that is not
        'active' (discharged, violated, pending, ...) is never touched.
    Only discharge_mode: strict instances are declared.

    No strict-mode guard: the declaration resolves the burden that blocks,
    so it can end a Step 3.5 freeze (the "strict burden whose discharge
    is itself blocked deadlocks" finding). It fires no ViolationResponse:
    fire_violation_responses() stays the separate, once-only responder
    (AM-104), as after check_live_violations(). Tick advances by 1 on
    success (a real external act, like discharge_burden()/fire_event()),
    never to at_tick: the caller catches the clock up with advance_clock()
    once no strict burden blocks it.

    Raises KeyError if burden_name is not a declared burden. Returns
    (new_state, record); record.outcome is 'violation' with the burden in
    record.violations, or 'blocked' with a reason (state unchanged).
    """
    if facts is None:
        facts = {}
    token_el = next(
        (el for el in spec.elements
         if type(el).__name__ == "DeonticToken" and el.name == burden_name),
        None,
    )
    if token_el is None:
        raise KeyError(f"DeonticToken '{burden_name}' not found in spec")
    if token_el.kind != "burden":
        raise KeyError(
            f"DeonticToken '{burden_name}' is a '{token_el.kind}', not a burden"
        )

    tick = state.tick
    if getattr(token_el, "standing", False):   # 2.1.0-17
        return _blocked(state, declarer, f"declare_violation:{burden_name}",
                        f"'{burden_name}' is a standing duty: declaring its breach is not "
                        f"supported; a check that finds its keeps condition false breaches "
                        f"it (clause to be confirmed)", tick)
    label = f"declare_violation:{burden_name}"

    # Step 2 — the declarer
    if declarer not in {a.actor_name for a in state.actors}:
        return _blocked(state, declarer, label, f"actor '{declarer}' is not enrolled", tick)

    # The declaration Action: the first one the declarer passes every check for.
    actions = _declaration_actions(spec).get(burden_name, [])
    if not actions:
        return _blocked(state, declarer, label,
                        f"no action declares '{burden_name}' violated "
                        f"(declares_violation_of)", tick)
    action, precondition_lines, first_reason, first_blocked_by = _declaration_action_for(
        spec, state, declarer, actions, facts)
    if action is None:
        return _blocked(state, declarer, label, first_reason, tick, first_blocked_by)
    label = action.name

    # Prohibition: not a burden the declarer holds.
    if any(t.token_name == burden_name and t.kind == "burden" and t.holder == declarer
           for t in state.tokens):
        return _blocked(state, declarer, label,
                        f"'{declarer}' holds '{burden_name}' and may not declare it violated",
                        tick)

    # Prohibition: only an active instance becomes violated.
    instances = [t for t in state.tokens if t.token_name == burden_name and t.kind == "burden"]
    live = [t for t in instances if t.state == "active"]
    if not live:
        states = ", ".join(sorted({t.state for t in instances})) or "never granted"
        return _blocked(state, declarer, label,
                        f"'{burden_name}' has no active instance ({states}); a declaration "
                        f"can only make an active burden violated", tick)
    live = [t for t in live if t.discharge_mode == "strict"]
    if not live:
        return _blocked(state, declarer, label,
                        f"'{burden_name}' is not strict; its deadline violates it "
                        f"(check_live_violations())", tick)

    # Prohibition: not before the deadline.
    raw_deadline = deadline_text(token_el)   # 2.2.0-7
    if not _has_deadline_magnitude(raw_deadline):
        return _blocked(state, declarer, label,
                        f"'{burden_name}' has no deadline with an elapsed-time magnitude "
                        f"to judge against", tick)
    desc = _build_obligation_descriptors(spec).get(burden_name)
    deadline_steps = (desc.deadline_steps if desc is not None
                      else _parse_deadline_steps(raw_deadline, default=5))
    overdue = [t for t in live if at_tick - _activation_tick(t) >= deadline_steps]
    if not overdue:
        elapsed = max(at_tick - _activation_tick(t) for t in live)
        return _blocked(state, declarer, label,
                        f"'{burden_name}' is not overdue: {elapsed} of {deadline_steps} "
                        f"steps elapsed at step {at_tick}", tick)

    tokens = [_transition(t, "violated") if t in overdue else t for t in state.tokens]
    effects = precondition_lines + tuple(   # 2.1.0-12: satisfied comparisons first
        f"declared '{burden_name}' held by '{t.holder}' violated "
        f"(elapsed {at_tick - _activation_tick(t)} >= deadline {deadline_steps} steps "
        f"at step {at_tick})" + _policy_deadline_note(token_el)   # 2.2.0-7
        for t in overdue
    )
    new_state = state.with_tokens(tokens).with_tick(tick + 1)
    record = TransitionRecord(
        tick=tick,
        actor_name=declarer,
        action_name=label,
        outcome="violation",
        discharged=(),
        effects=effects,
        violations=(burden_name,),
        token_events=_token_events(state.tokens, new_state.tokens, tick, declarer,
                                   "declaration", label),
    )
    return new_state, record


_BREACH_KINDS = ("permit", "embargo", "permit_requirement")
_KIND_TEXT = {"permit": "permit", "embargo": "embargo",
              "permit_requirement": "permit requirement"}


def _breach_token(spec, token_name: str, kind: str):
    """2.3.0-2: the spec DeonticToken a breach declaration names, checked
    against `kind`. Raises ValueError for a burden or an unknown kind, or a
    token of the wrong kind; KeyError for an undeclared token."""
    if kind == "burden":
        raise ValueError("a burden's violation is declared with declare_violation()")
    if kind not in _BREACH_KINDS:
        raise ValueError(
            f"kind must be 'permit', 'embargo' or 'permit_requirement', not '{kind}'")
    token_el = _spec_token(spec, token_name)
    if token_el is None:
        raise KeyError(f"DeonticToken '{token_name}' not found in spec")
    need = "embargo" if kind == "embargo" else "permit"
    if token_el.kind != need:
        raise ValueError(f"DeonticToken '{token_name}' is a '{token_el.kind}', not a {need}")
    return token_el


def breach_history_queries(
    spec, token_name: str, kind: str, violator: str, behaviour: str,
    rule_holder: Optional[str] = None,
) -> Tuple[Tuple[str, str], ...]:
    """2.3.0-2: the (token, holder) pairs whose standing at the occurrence
    declare_breach() judges, taken from the spec (an instance may be gone
    by now): the embargo and the violator; the permit and its holder; the
    required permit and the violator. 2.3.0-3: for a denial of permission,
    also every embargo covering the behaviour, held by the permit's holder
    (_justifying_embargoes()). Runtime.declare_breach() answers each with
    Runtime.in_force_at(token, holder, occurred_at)."""
    _breach_token(spec, token_name, kind)
    if kind in ("embargo", "permit_requirement"):
        return ((token_name, violator),)
    if not rule_holder:
        return ()
    return ((token_name, rule_holder),) + tuple(
        (embargo, rule_holder) for embargo in _justifying_embargoes(spec, behaviour))


def _justifying_embargoes(spec, behaviour: str) -> List[str]:
    """2.3.0-3: the spec's embargoes that cover `behaviour`
    (_embargo_coverage()), in declaration order. One of them in force on
    the permit's holder justifies preventing the behaviour (B.1.7.4)."""
    coverage = _embargo_coverage(spec)
    return [el.name for el in spec.elements
            if type(el).__name__ == "DeonticToken" and el.kind == "embargo"
            and _embargo_covers(coverage, el.name, getattr(el, "for_action", None), behaviour)]


def _permit_covers(spec, token_el, action) -> bool:
    """2.3.0-2: the permit covers the action: the action requires it, or it
    is the permit's for_action."""
    if any(req.kind == "requires_permit" and req.token and req.token.name == token_el.name
           for req in getattr(action, "deontic_requirements", []) or []):
        return True
    return getattr(token_el, "for_action", None) == action.name


def _role_names(spec) -> Set[str]:
    return {role.name for el in spec.elements
            if type(el).__name__ in ("Community", "Domain", "Federation")
            for role in getattr(el, "roles", []) or []}


def declare_breach(
    state: WorldState,
    spec,
    token_name: str,
    kind: str,
    violator: str,
    behaviour: str,
    declarer: str,
    occurred_at: int,
    rule_holder: Optional[str] = None,
    facts: Optional[dict] = None,
    in_force: Optional[Dict[Tuple[str, str], Optional[bool]]] = None,
) -> Tuple[WorldState, TransitionRecord]:
    """
    2.3.0-2: declare a violation of a permit or an embargo (§6.3.8, §7.8.6,
    §7.8.7). It is recorded as an event, a ViolationRecord on the record and
    in WorldState.violation_records; no token changes state. A burden's
    violation is declared with declare_violation(), unchanged.

    Kinds:
      - embargo: `violator` held the embargo `token_name` and performed
        `behaviour`, an action it covers (_embargo_coverage());
      - permit: `violator` prevented `rule_holder` from performing
        `behaviour`, an action the permit covers (the action requires it,
        or it is the permit's for_action) — a denial of permission. It is
        refused when an embargo covering the behaviour was in force on
        `rule_holder` at `occurred_at`: that prevention is justified, not a
        violation (2.3.0-3, Annex B.1.7.4);
      - permit_requirement: `violator` performed `behaviour` without the
        permit `token_name` that the action requires; the rule is the
        requirement, named by the permit.

    `occurred_at` is the step the behaviour took place (a tick, at most the
    current one). `in_force` holds, for each pair breach_history_queries()
    lists, whether that holder held that token active at `occurred_at`
    (Runtime.in_force_at()); a missing or None answer is unknown, and the
    declaration is accepted with a warning on the record and in the effects.
    Runtime.declare_breach() supplies it.

    The declarer passes, for one Action with `declares_violation_of
    token_name`, the checks declare_violation() applies (role,
    preconditions on `facts`, embargo, permit) and is not the violator.
    The same occurrence (rule, violator, behaviour, occurred_at) is declared
    once; a second declaration is refused. 2.3.0-7: an occurrence recorded
    as a refused attempt (source 'refused_attempt') may still be declared:
    a second record, source 'declared', with the effect line 'confirms the
    refused attempt recorded at step N'.

    The tick does not advance: no token changes, so the declaration is not
    governed by the strict-mode guard and does not let time pass. It fires
    no ViolationResponse. Raises KeyError for an undeclared token and
    ValueError for a burden, an unknown kind or a token of another kind.
    Returns (new_state, record): record.outcome is 'violation' with
    token_name in violations and the ViolationRecord in violation_records,
    or 'blocked' with a reason (state unchanged).
    """
    if facts is None:
        facts = {}
    token_el = _breach_token(spec, token_name, kind)
    tick = state.tick
    label = f"declare_violation:{token_name}"
    kind_text = _KIND_TEXT[kind]

    def refuse(reason, blocked_by=None):
        return _blocked(state, declarer, label, reason, tick, blocked_by)

    if occurred_at > tick:
        return refuse(f"'{behaviour}' at step {occurred_at} has not happened yet: "
                      f"the current step is {tick}")
    if declarer not in {a.actor_name for a in state.actors}:
        return refuse(f"actor '{declarer}' is not enrolled")
    actions = _declaration_actions(spec).get(token_name, [])
    if not actions:
        return refuse(f"no action declares '{token_name}' violated (declares_violation_of)")
    action, precondition_lines, reason, blocked_by = _declaration_action_for(
        spec, state, declarer, actions, facts)
    if action is None:
        return refuse(reason, blocked_by)
    label = action.name

    if declarer == violator:
        return refuse(f"'{declarer}' is the violator and may not declare its own "
                      f"violation of '{token_name}'")
    objects = {el.name for el in spec.elements if type(el).__name__ == "EnterpriseObject"}
    if violator not in objects and violator not in {a.actor_name for a in state.actors}:
        if violator in _role_names(spec):
            return refuse(f"'{violator}' is a role; name the enterprise object that filled it")
        return refuse(f"'{violator}' is not an enterprise object of the specification")
    behaviour_action, _ = _find_action(spec, behaviour)
    if behaviour_action is None:
        return refuse(f"no role declares an action '{behaviour}'")

    answers = in_force or {}
    warnings: List[str] = []

    def standing(token: str, holder: str, word: str, note: str = "") -> Optional[bool]:
        known = answers.get((token, holder))
        if known is None:
            warnings.append(
                f"history unknown: could not establish whether '{holder}' held {word} "
                f"'{token}' at step {occurred_at}; accepted on the declaration{note}")
        return known

    if kind == "embargo":
        rule_holder = violator
        if not _embargo_covers(_embargo_coverage(spec), token_name,
                               getattr(token_el, "for_action", None), behaviour):
            return refuse(f"embargo '{token_name}' does not apply to '{behaviour}'")
        if standing(token_name, violator, "embargo") is False:
            return refuse(f"'{violator}' did not hold embargo '{token_name}' in force "
                          f"at step {occurred_at}")
    elif kind == "permit":
        if not rule_holder:
            return refuse("a denial of permission names the holder whose action was "
                          "prevented (rule_holder)")
        if rule_holder == violator:
            return refuse(f"'{violator}' holds '{token_name}': the holder cannot deny its "
                          f"own permission")
        if not _permit_covers(spec, token_el, behaviour_action):
            return refuse(f"permit '{token_name}' does not cover '{behaviour}'")
        if standing(token_name, rule_holder, "permit") is False:
            return refuse(f"'{rule_holder}' did not hold permit '{token_name}' in force "
                          f"at step {occurred_at}")
        # 2.3.0-3: prevention justified by an embargo on the holder is not a
        # violation of the permission (B.1.7.4).
        for embargo in _justifying_embargoes(spec, behaviour):
            if standing(embargo, rule_holder, "embargo",
                        " (an embargo would justify the prevention)") is True:
                return refuse(f"preventing '{behaviour}' at step {occurred_at} was justified "
                              f"by embargo '{embargo}' held by '{rule_holder}': not a "
                              f"violation of permit '{token_name}'")
    else:
        rule_holder = None
        if not any(req.kind == "requires_permit" and req.token
                   and req.token.name == token_name
                   for req in behaviour_action.deontic_requirements):
            return refuse(f"'{behaviour}' does not require permit '{token_name}'")
        if standing(token_name, violator, "permit") is True:
            return refuse(f"'{violator}' held permit '{token_name}' at step {occurred_at}: "
                          f"acting under it is not a violation")

    record_ = ViolationRecord(
        rule=token_name, kind=kind, violator=violator, behaviour=behaviour,
        declared_by=declarer, occurred_at=occurred_at, declared_at=tick,
        source="declared", rule_holder=rule_holder, warnings=tuple(warnings),
    )
    # 2.3.0-7: the identity holds the source, so only an earlier declaration
    # refuses this one; a refused attempt of the occurrence is confirmed.
    confirms: Tuple[str, ...] = ()
    for earlier in state.violation_records:
        if earlier.identity == record_.identity:
            return refuse(f"already recorded: violation of '{token_name}' by '{violator}' "
                          f"in '{behaviour}' at step {occurred_at}, declared at step "
                          f"{earlier.declared_at} by '{earlier.declared_by}'")
        if earlier.occurrence == record_.occurrence and not confirms:
            confirms = (f"confirms the refused attempt recorded at step "
                        f"{earlier.declared_at}",)

    effects = precondition_lines + (
        f"declared violation of {kind_text} '{token_name}' by '{violator}' in "
        f"'{behaviour}' at step {occurred_at} (declared at step {tick})",
    ) + confirms + tuple(warnings)
    new_state = state.with_violation_records(state.violation_records + (record_,))
    return new_state, TransitionRecord(
        tick=tick,
        actor_name=declarer,
        action_name=label,
        outcome="violation",
        discharged=(),
        effects=effects,
        violations=(token_name,),
        violation_records=(record_,),
    )


def check_live_violations(
    state: WorldState,
    spec,
    clock: Optional[DeadlineClock] = None,
    as_at: Optional[datetime] = None,
    facts: Optional[dict] = None,
    report: Optional[list] = None,
) -> Tuple[WorldState, TransitionRecord]:
    """
    Sweep every live, active, discharge_mode: eventual Burden for an elapsed
    deadline and transition it to 'violated'.

    2.1.0-18: and judge every active standing duty, in its own pass
    (_judge_standing()): its term end against `as_at` under the clock, then
    its keeps comparison against `facts`, the values the caller reports
    with this check (not stored). Met duties are listed in the record's
    discharged; breached ones in its violations. 2.1.0-21: when `report` is
    a list, one (token, holder, verdict, text) tuple per judged standing duty
    is appended to it (verdict: "kept", "breached", "met" or "not judged";
    text: the comparison, the reason, or the end), so callers need not read
    the effect lines. The return value is unchanged.

    2.5.0-1: and move every active or pending permit whose time is up to
    'expired', in its own pass (_expire_permits()). An expiry is not a
    violation: the outcome, violations and discharged do not count it, and
    no ViolationResponse fires on it. Its token event is named 'expired' with
    the cause 'deadline', for both forms of deadline.

    2.1.0-7: a Burden whose deadline contains a calendar date is a date
    burden. It is judged only against `as_at` (timezone-aware, ValueError
    otherwise), never against the tick: with a clock, an as_at and a date
    deadline (_read_date_deadline()), it is violated when as_at is at or
    after its due instant (_due_instant()). Otherwise it is not judged, and
    a line "not judged 'X' held by 'H': <reason>" is added to the effects,
    even when the outcome is 'ok' (reasons: no clock, no as_at, a date with
    other numbers, not in the 2.1.0 notation, invalid date). It is never
    reported as met, and never takes the episode-conclusion path below.
    not_judged_date_burdens() returns the same reasons as data.

    Closes the live-detection gap logged in docs/CONCEPTS_INDEX.md ("Live
    violation triggering — detection mechanism exists and is tested; wiring
    to on_violation_of effects is the actual gap", corrected same day):
    the only deadline→VIOLATED logic that existed anywhere in the codebase
    lived inside el_kripke.py's BFS world-expansion, walking the verifier's
    own hypothetical `step` counter — it had no connection to a live
    WorldState.tick at all. This function is that connection: tick-based
    (not wall-clock-based — the open design question the finding left
    undecided), reusing the Kripke model's own deadline_steps vocabulary
    against the real WorldState.tick instead of a hypothetical one. Elapsed
    time counts from _activation_tick(tok) (AM-100): a token's
    activated_at_tick when an event or `activate` effect made it live after
    grant, otherwise its granted_at_tick. A C1-claimed token deliberately
    keeps counting from grant (pool deadlines are worded from the offer).
    It is deliberately an explicit call, not
    something advance() invokes automatically — the finding's other open
    question — so callers control when a deadline sweep happens (e.g. an
    explicit "check deadlines" endpoint) rather than it firing silently on
    unrelated actions.

    A Burden whose deadline string carries no genuine elapsed-time
    magnitude — see _has_deadline_magnitude() — e.g. "referral episode"
    (clinicalHandoverBurden/aiExaminationBurden in referral_scenario.el) —
    is never checked against elapsed ticks (2026-08-29 mitigation: before
    this, such a Burden silently fell back to _parse_deadline_steps()'s bare
    default (5) and violated almost immediately — logged in
    docs/CONCEPTS_INDEX.md, "referral episode" finding). Instead, DN_010
    option (b) (2026-08-29, corrected scoping same day): such a Burden is
    checked against _owning_group_concluded() — has every OTHER member of
    its owning Community/Federation/Domain's declared satisfaction-condition
    group (all_discharged) or at least one other member (any_discharged)
    already resolved, AND did that element opt in via lifecycle {
    terminating { on_objective_achieved: true } }? If so, the episode has
    concluded around this Burden and it violates; otherwise it remains
    exactly as the (a) mitigation left it — never tick-violating. This is a
    strict extension of (a), not a replacement: a Burden whose owning
    element has no satisfaction condition, or didn't opt in via
    terminating, still never violates via this path. Only the successful-
    conclusion path (all_discharged/any_discharged) is covered here;
    unsuccessful conclusion (patient withdrawal, abandonment) is explicitly
    out of scope (DN_010 §3).

    Deliberately excludes discharge_mode: strict Burdens entirely — not
    checked, not transitioned, regardless of elapsed time. While a strict
    Burden is actionable, the engine refuses advance_clock() (AM-49) and
    every non-discharging action (Step 3.5, AM-78). Elapsed ticks then come
    only from other actors' discharges and other burdens' violations, so
    they do not measure how long the holder has failed to act. A strict
    Burden is violated live only by an authorised declaration against the
    declarer's wall-clock step (declare_violation(), AM-115), not by this
    clock.

    deadline_steps is resolved via the same two-tier lookup
    build_kripke_from_runtime() (el_kripke.py) already uses for exactly
    this reason — some scenario builders pre-seed a Burden directly onto
    WorldState.tokens without a matching Commitment (e.g.
    referralResponseBurden/assessmentSchedulingBurden; see
    docs/CONCEPTS_INDEX.md, the double-grant/pre-seed finding), so a token
    absent from the Commitment-derived index still needs a deadline:

      Tier 1 — _build_obligation_descriptors(spec)[token_name].deadline_steps
               (Commitment-derived: real accountability chain, real
               discharge_mode/priority context)
      Tier 2 — direct DeonticToken lookup + _parse_deadline_steps(), default 5
               (bare-string fallback, for a token with no Commitment)

    Returns (new_state, record). record.outcome is 'violation' if at least
    one Burden was transitioned this call, 'ok' otherwise (checked, nothing
    past deadline) — the first live code path to ever produce
    outcome == 'violation'; TransitionRecord.outcome has documented
    'violation' as a valid value since its own docstring was written, but
    no code path produced it until now (also logged in the same finding).

    Deliberate exception to the "every engine mutation advances tick
    unconditionally" convention established by reinstate_authorization()'s
    own no-op branch (its tick advances even when the permit was already
    active and nothing changed): here, tick only advances when at least
    one Burden actually transitions to VIOLATED. This is the endpoint most
    likely to be polled repeatedly during a live demo ("is anything
    overdue yet?") — if a no-op poll silently advanced the global tick the
    same as a real mutation, every unrelated poll would bring every other
    live Burden's elapsed-vs-deadline count closer to violation,
    independent of any real actor action. Confirmed deliberate 2026-08-20.
    2.5.0-1: the tick also advances, once, when at least one permit expires,
    however many do: token_states_at() relies on every act that changes a
    token advancing the tick.
    """
    _require_aware(as_at)  # 2.1.0-7
    tick = state.tick
    standing = _standing_names(spec)
    standing_els = _standing_elements(spec)
    met_names: List[str] = []
    spec_descriptors = _build_obligation_descriptors(spec)
    satisfaction_conditions = _build_satisfaction_conditions(spec)
    concludes_by_element = {
        el.name: _concludes_on_objective_achieved(el)
        for el in spec.elements
        if type(el).__name__ in ("Community", "Federation", "Domain")
    }
    tokens = list(state.tokens)
    violated_names: List[str] = []
    effects_log: List[str] = []
    causes: dict = {}   # token event causes other than the default ('deadline')

    for i, tok in enumerate(tokens):
        # AM-57: superseded burdens are already excluded here (state != "active"
        # required above) — no change needed for sibling-supersession parity.
        if not _swept_by_deadline(tok):  # 2.1.0-7: shared selection
            continue
        if tok.token_name in standing:   # 2.1.0-17: no deadline, date or conclusion path
            # 2.1.0-18: judged by its term end and keeps condition instead
            verdict, detail = _judge_standing(standing_els[tok.token_name], tok, clock,
                                              as_at, facts or {}, effects_log)
            if report is not None:
                report.append((tok.token_name, tok.holder, verdict, detail))
            if verdict == "met":
                tokens[i] = _transition(tok, "discharged")
                met_names.append(tok.token_name)
                causes[_instance_key(tok)] = ("term_end", None)
            elif verdict == "breached":
                tokens[i] = _transition(tok, "violated")
                violated_names.append(tok.token_name)
                causes[_instance_key(tok)] = ("standing_breach", None)
            continue

        spec_tok = _spec_token(spec, tok.token_name)
        raw_deadline = deadline_text(spec_tok)   # 2.2.0-7: through the resolver
        if _has_date_shape(raw_deadline):
            # 2.1.0-7: a date burden is judged only against as_at, never the
            # tick, and never takes the episode-conclusion path below.
            due, not_judged = _date_verdict(raw_deadline, clock, as_at)
            if not_judged is not None:
                effects_log.append(
                    f"not judged '{tok.token_name}' held by '{tok.holder}': {not_judged}"
                )
            elif as_at >= due:
                tokens[i] = _transition(tok, "violated")
                violated_names.append(tok.token_name)
                causes[_instance_key(tok)] = ("date_due", None)
                effects_log.append(
                    f"violated '{tok.token_name}' held by '{tok.holder}' "
                    f"(due {due.isoformat()}; as_at {as_at.isoformat()}; "
                    f"activated at tick {_activation_tick(tok)})"
                )
            continue

        if not _has_deadline_magnitude(raw_deadline):
            # No genuine elapsed-time magnitude to check against (e.g.
            # "referral episode" — see docs/CONCEPTS_INDEX.md, 2026-08-29).
            # DN_010 option (b): fall back to episode-conclusion checking
            # instead of leaving this Burden permanently non-violatable —
            # see _owning_group_concluded()'s docstring for why token_name
            # is excluded from its own group's membership check.
            if _owning_group_concluded(tokens, tok.token_name,
                                        satisfaction_conditions, concludes_by_element):
                tokens[i] = _transition(tok, "violated")
                violated_names.append(tok.token_name)
                causes[_instance_key(tok)] = ("episode_concluded", None)
                effects_log.append(
                    f"violated '{tok.token_name}' held by '{tok.holder}' "
                    f"(owning community/federation concluded; no elapsed-time "
                    f"magnitude to check against)"
                )
            continue

        spec_desc = spec_descriptors.get(tok.token_name)
        if spec_desc is not None:
            deadline_steps = spec_desc.deadline_steps
        else:
            deadline_steps = _parse_deadline_steps(raw_deadline, default=5)

        elapsed = tick - _activation_tick(tok)  # AM-100: from activation, not grant
        if elapsed >= deadline_steps:
            tokens[i] = _transition(tok, "violated")
            violated_names.append(tok.token_name)
            effects_log.append(
                f"violated '{tok.token_name}' held by '{tok.holder}' "
                f"(elapsed {elapsed} >= deadline {deadline_steps} steps)"
                + _policy_deadline_note(spec_tok)   # 2.2.0-7
            )

    expired_any = _expire_permits(tokens, spec, tick, clock, as_at, effects_log)  # 2.5.0-1

    # Tick only advances when something actually happened — deliberate
    # departure from reinstate_authorization()'s "always advance, even on
    # a no-op" precedent; see docstring above.
    new_tick = tick + 1 if (violated_names or met_names or expired_any) else tick   # 2.1.0-18: or met
    new_state = state.with_tokens(tokens).with_tick(new_tick)
    record = TransitionRecord(
        tick=tick,
        actor_name="system",
        action_name="check_live_violations",
        outcome="violation" if violated_names else "ok",
        discharged=tuple(met_names),
        effects=tuple(effects_log),
        violations=tuple(violated_names),
        token_events=_token_events(state.tokens, new_state.tokens, tick, "system",
                                   "deadline", None, causes),
    )
    return new_state, record


def _expire_permits(tokens: List[TokenInstance], spec, tick: int,
                    clock: Optional[DeadlineClock], as_at: Optional[datetime],
                    effects_log: List[str]) -> bool:
    """2.5.0-1: the sweep's permit pass. Moves each selected permit
    (_swept_permit()) whose time is up to 'expired', in `tokens`, and adds one
    line to effects_log for each permit expired or not judged. True if any
    expired.

    A deadline with a date shape is judged here only, against as_at
    (_date_verdict()); it does not depend on activation, so it also expires a
    pending permit that was never active. Any other deadline is judged by
    _permit_elapsed(), the test the use check shares, so a never-active
    permit (no clock) and a deadline with no magnitude are left alone. Reads
    the instance's deadline, as that test does."""
    expired_any = False
    for i, tok in enumerate(tokens):
        if not _swept_permit(tok):
            continue
        if _has_date_shape(tok.deadline):
            due, not_judged = _date_verdict(tok.deadline, clock, as_at)
            if not_judged is not None:
                effects_log.append(
                    f"not judged '{tok.token_name}' held by '{tok.holder}': {not_judged}"
                )
                continue
            if as_at < due:
                continue
            detail = f"due {due.isoformat()}; as_at {as_at.isoformat()}"
        elif _permit_elapsed(tok, tick):
            detail = (f"elapsed {tick - _permit_clock_start(tok)} >= deadline "
                      f"{_parse_deadline_steps(tok.deadline)} steps")
        else:
            continue
        tokens[i] = _transition(tok, "expired")
        expired_any = True
        effects_log.append(
            f"expired permit '{tok.token_name}' held by '{tok.holder}' ({detail})"
            + _policy_deadline_note(_spec_token(spec, tok.token_name))
        )
    return expired_any


def _judge_standing(el, tok: TokenInstance, clock: Optional[DeadlineClock],
                    as_at: Optional[datetime], facts: dict, effects_log: list) -> Tuple[str, str]:
    """2.1.0-18: judge one active standing duty at a check. Returns (verdict,
    detail): verdict "met", "breached", "kept" or "not judged"; detail the
    end, the comparison or the reason (2.1.0-21). Adds one line to
    effects_log.

    1. Term end by date or instant (ends_at): judged only with a clock and
       an as_at; at or after the end the duty is met, and its keeps is not
       judged (the observation is outside the term). A duty with an ends_at
       that cannot be judged is not judged at all.
    2. Otherwise keeps is judged with judge_comparison() against `facts`,
       and only with an as_at (the verdict records when it was observed):
       true kept, false breached, not established not judged. Never "kept"
       without a value that holds."""
    name, holder = tok.token_name, tok.holder
    has_end, end_text = _term_end_text(el)
    if has_end:
        reason = None
        if clock is None:
            reason = "term end, no clock"
        elif as_at is None:
            reason = "term end, no as_at"
        else:
            end = _due_instant(end_text, clock) if end_text is not None else None
            if end is None:
                reason = "term end, invalid date"
            elif as_at >= end:
                shown = end.astimezone(clock.utc_offset).isoformat()   # in the clock's offset
                effects_log.append(f"term ended '{name}' held by '{holder}' (ends_at "
                                   f"{shown}; as_at {as_at.isoformat()}); no breach recorded")
                return "met", f"ends_at {shown}"
        if reason is not None:
            effects_log.append(f"not judged '{name}' held by '{holder}': {reason}")
            return "not judged", reason
    if as_at is None:
        effects_log.append(f"not judged '{name}' held by '{holder}': no as_at")
        return "not judged", "no as_at"
    judged = judge_comparison(el.keeps, facts)
    if judged.value is True:
        effects_log.append(f"kept '{name}' held by '{holder}': {judged.text} at as_at "
                           f"{as_at.isoformat()}")
        return "kept", judged.text
    if judged.value is False:
        effects_log.append(f"breached '{name}' held by '{holder}': {judged.text} at as_at "
                           f"{as_at.isoformat()}")
        return "breached", judged.text
    effects_log.append(f"not judged '{name}' held by '{holder}': {judged.text}")
    return "not judged", judged.text


def _violator_chain(spec, holder: str) -> Set[str]:
    """
    AM-104: the enterprise objects a terminate response treats as the
    violator — the violated instance's holder, every object whose
    delegated_from chain leads to it, and every object it is (transitively)
    principal_of (§6.6.8, §7.10.1). In the terms-of-engagement scenarios
    the operator violates and its agent holds the Authorizations. Static
    declarations only; runtime Delegations are not followed.
    """
    objects = [el for el in spec.elements if type(el).__name__ == "EnterpriseObject"]
    chain = {holder}
    changed = True
    while changed:
        changed = False
        for eo in objects:
            if eo.name in chain:
                for p in getattr(eo, "principal_of", []) or []:
                    # P2 folds PrincipalOf wrappers; accept either shape.
                    agent_name = getattr(getattr(p, "agent", p), "name", None)
                    if agent_name and agent_name not in chain:
                        chain.add(agent_name)
                        changed = True
            elif any(getattr(getattr(df, "delegator", None), "name", None) in chain
                     for df in getattr(eo, "delegated_from", []) or []):
                chain.add(eo.name)
                changed = True
    return chain


def _revoke_for_response(
    tokens, spec, auth, responder: str, tick: int, effects_log: List[str],
    causes: Optional[dict] = None,
) -> List[TokenInstance]:
    """AM-104/AM-115: revoke one Authorization for a firing response via
    _apply_revocation(), if it is revocable with an on_revocation embargo,
    granted by the responder, and its permit is still active; otherwise
    log why not. Returns the new token list; appends to effects_log."""
    if not getattr(auth, "revocable", False) or not getattr(auth, "on_revocation_embargo", ""):
        effects_log.append(f"not revoked '{auth.name}': not revocable with an on_revocation embargo")
        return list(tokens)
    authority = getattr(getattr(auth, "authority", None), "name", None)
    if authority != responder:
        effects_log.append(
            f"not revoked '{auth.name}': authority is '{authority}', not '{responder}'"
        )
        return list(tokens)
    permit_name = auth.permit.name
    if not any(t.token_name == permit_name and t.kind == "permit" and t.state == "active"
               for t in tokens):
        effects_log.append(f"not revoked '{auth.name}': permit '{permit_name}' is not active")
        return list(tokens)
    before = list(tokens)
    tokens, revocation_effects = _apply_revocation(tokens, spec, auth, tick)
    _note_causes(causes, before, tokens, "revocation", auth.name)
    to_agent = getattr(getattr(auth, "authorized_agent", None), "name", None)
    target = f"to '{to_agent}'" if to_agent else f"to role '{getattr(auth, 'authorized_role', None)}'"
    effects_log.append(f"revoked '{auth.name}' ({target})")
    effects_log.extend(f"  {e}" for e in revocation_effects)
    return list(tokens)


def _response_target_text(auth) -> str:
    """2.5.0-2: the target of an Authorization as a response's lines name it,
    `to '<agent>'` or `to role '<role>'`, the same words _revoke_for_response()
    writes."""
    to_agent = getattr(getattr(auth, "authorized_agent", None), "name", None)
    if to_agent:
        return f"to '{to_agent}'"
    return f"to role '{getattr(auth, 'authorized_role', None)}'"


# 2.5.0-2: what a response clause naming an Authorization does to the permit
# it grants. verb -> (past tense, new state, states acted on, moved word).
_RESPONSE_PERMIT_ACTS = {
    "suspend": ("suspended", "pending", ("active",), "pended"),
    "expire": ("expired", "expired", ("active", "pending"), "expired"),
}


def _act_on_response_permit(
    tokens, actors, auth, responder: str, response_name: str, verb: str,
    effects_log: List[str], causes: Optional[dict] = None,
) -> List[TokenInstance]:
    """2.5.0-2: one `suspends:` or `expires:` line of a firing response, with
    the verb "suspend" or "expire". Acts on the permit the Authorization
    grants, held by its to_agent or by the actors filling its to_role, never
    on another holder's instance. Returns the new token list; appends to
    effects_log.

    Checks in this order, each writing one line and changing nothing when it
    fails: the Authorization's authority is the responder; a to_role has at
    least one filler (an unknown role has none); a target holds at least one
    instance of the permit. Then each target instance, in token order, in a
    state the verb acts on (suspend: active, to pending; expire: active or
    pending, to expired) moves through _transition(), the only place the
    permit's activation stamp is set, so a pending permit that was never
    active keeps no stamp when it expires; every other instance, an expired
    one included, is left as it is and gets a "had no effect" line.
    Identical instances all move. A response is an institutional act, so
    there is no strict-mode guard; no embargo is touched, and the
    Authorization need not be revocable. Each instance moved has the cause
    ("response", response_name) in its token event."""
    past, new_state, acted_on, moved_word = _RESPONSE_PERMIT_ACTS[verb]
    authority = getattr(getattr(auth, "authority", None), "name", None)
    if authority != responder:
        effects_log.append(
            f"not {past} '{auth.name}': authority is '{authority}', not '{responder}'"
        )
        return list(tokens)
    to_agent = getattr(getattr(auth, "authorized_agent", None), "name", None)
    if to_agent:
        holders = {to_agent}
    else:
        role = getattr(auth, "authorized_role", "") or ""
        holders = {a.actor_name for a in actors if a.role_name == role}
        if not holders:
            effects_log.append(f"not {past} '{auth.name}': no actor fills role '{role}'")
            return list(tokens)
    target = _response_target_text(auth)
    permit_name = auth.permit.name
    tokens = list(tokens)
    indexes = [i for i, t in enumerate(tokens)
               if t.kind == "permit" and t.token_name == permit_name and t.holder in holders]
    if not indexes:
        effects_log.append(
            f"not {past} '{auth.name}' ({target}): no instance of permit '{permit_name}'"
        )
        return tokens
    lines: List[str] = []
    moved = False
    for i in indexes:
        t = tokens[i]
        if t.state in acted_on:
            tokens[i] = _transition(t, new_state)
            moved = True
            if causes is not None:
                causes[_instance_key(t)] = ("response", response_name)
            lines.append(f"  {moved_word} permit '{permit_name}' held by '{t.holder}'")
        else:
            lines.append(
                f"  {verb} '{permit_name}' had no effect: '{t.holder}' holds it {t.state}"
            )
    if moved:
        effects_log.append(f"{past} '{auth.name}' ({target})")
    else:
        effects_log.append(f"not {past} '{auth.name}' ({target}): nothing to {verb}")
    effects_log.extend(lines)
    return tokens


def _terminate_authorizations(
    tokens, spec, violators: Set[str], responder: str, tick: int, effects_log: List[str],
    causes: Optional[dict] = None,
) -> List[TokenInstance]:
    """AM-104: effect 4 of fire_violation_responses() for response_kind
    terminate with no revokes list. Revokes each qualifying to_agent
    Authorization in the violator chain via _revoke_for_response(), which
    logs why any other one in the chain is not revoked. Returns the new
    token list; appends to effects_log."""
    for auth in spec.elements:
        if type(auth).__name__ != "Authorization":
            continue
        to_agent = getattr(getattr(auth, "authorized_agent", None), "name", None)
        if to_agent not in violators:
            continue
        tokens = _revoke_for_response(tokens, spec, auth, responder, tick, effects_log, causes)
    return list(tokens)


def fire_violation_responses(state: WorldState, spec) -> Tuple[WorldState, TransitionRecord]:
    """
    Fire each declared ViolationResponse whose on_violation_of Burden is
    currently VIOLATED in the live state — exactly once per violation, never
    again once fired, regardless of what happens to the created burden
    afterward.

    Deliberately separate from check_live_violations(), not folded into it —
    a considered reversal of this session's earlier "automatic, same call"
    recommendation. check_live_violations() stays a pure, poll-safe detector
    with zero response-firing side effects: detection is freely pollable/
    displayable on its own; response-firing is a distinct, deliberate beat.
    See docs/CONCEPTS_INDEX.md for the fuller rationale.

    AM-104: fires VR once per violated instance — for each token named
    VR.on_violation_of.name in state 'violated' anywhere in live state (NOT
    scoped by holder: the violated Burden's holder and VR.obligates are
    commonly different parties, e.g. referralResponseBurden/
    SpecialistClinician vs. escalationNoticeBurden/SpecialistPractice)
    whose key (VR name, token name, holder, granted_at_tick) is not yet in
    state.responded. Firing adds the key. 'violated' never reverts, so the
    marker, not the created burden's state, is what stops a re-fire; a
    re-granted instance of the violated Burden has a new granted_at_tick
    and can fire again. Before AM-104 the once-only condition was "obligates
    does not hold creates_burden 'active' or 'discharged'", which only
    worked for responses with creates_burden; it survives only as the
    duplicate-grant guard in effect 1.

    On fire, effects in this order (ledger lines likewise):
      1. creates_burden, if set: grant it to obligates as a real
         TokenInstance via token_from_spec(), granted_at_tick stamped —
         unless obligates already holds it 'active' (logged, not granted
         again).
      2. escalate_to, if set: an informational effects-log entry only, no
         token or event fired. The genuine ISO/IEC 15414 X.902 §8.4 outbound
         notification-to-a-non-participant this conceptually is does NOT
         map onto this toolchain's `emits` construct (that implements
         intra-spec token choreography — discharged_by/triggered_by — not
         §8.4 notification; see docs/CONCEPTS_INDEX.md's emits-vs-
         notification finding). Revisit only if/when a real GP-side
         consumer token exists.
      3. A ledger line naming the response_kind (§7.8.6) and the violator.
         It comes first when there is no grant line.
      4. response_kind terminate: revoke, via _apply_revocation() (no
         strict-mode guard: a response is an institutional act, not an
         ordinary governed action), every Authorization whose to_agent is
         in _violator_chain() of the violated instance's holder, that is
         revocable with an on_revocation embargo, whose permit is still
         active, and whose authority is VR.obligates. An Authorization in
         the chain that fails any of these is not revoked; the ledger says
         why, and the response still counts as fired. to_role
         Authorizations are not covered.
      AM-115: a response with a revokes list revokes exactly those
         Authorizations instead, whatever its response_kind, under the same
         conditions (V-NEW-23 checks them statically); a to_role one is
         covered this way. With creates_burden_for_role, effect 1 grants
         the burden to each actor filling that role instead of obligates
         (none: nothing granted, logged).
      5. 2.5.0-2: each `suspends:` line moves the permit its Authorization
         grants from active to pending, and each `expires:` line moves it
         from active or pending to expired, for the Authorization's
         to_agent or the actors filling its to_role; every other instance
         gets a "had no effect" line. All suspends lines run first, then
         all expires lines, after any revocation in 4. Neither touches an
         embargo or needs a revocable Authorization.
    escalate, remediate and penalise have no effect beyond 1–3 without a
    revokes, suspends or expires list.

    2.3.0-4: VR also fires once per ViolationRecord (declare_breach()) in
    state.violation_records whose rule is VR.on_violation_of — a permit,
    embargo or permit requirement — with source 'declared', or any source
    when VR has also_on_refused_attempts. The marker key is (VR name, rule,
    violator, behaviour, occurred_at), the record's occurrence (2.3.0-7):
    one firing per occurrence, so a refused attempt and its later
    declaration fire a flagged response once; the effects are 1–5 above, with the
    record's violator as the violator (terminate: its chain). Instances
    are taken first, then records, per response.

    Tick only advances when at least one response actually fires — same
    conditional-advance pattern and poll-safety rationale as
    check_live_violations(); a no-op poll (nothing currently violated, or
    already responded to) must not consume a tick.

    Returns (new_state, record). record.fired_responses holds the
    ViolationResponse names fired this call (empty if none). outcome is
    always 'ok' — nothing here is ever 'blocked', and nothing newly
    'violates' (that's check_live_violations()'s vocabulary, not this
    function's).
    """
    tick = state.tick
    tokens = list(state.tokens)
    responded = set(state.responded)
    fired: List[str] = []
    effects_log: List[str] = []
    causes: dict = {}   # token event causes: the response, or the revocation it made

    for vr in spec.elements:
        if type(vr).__name__ != "ViolationResponse":
            continue

        violated_burden_name = getattr(getattr(vr, "violated_burden", None), "name", None)
        responding_actor = getattr(getattr(vr, "responding_actor", None), "name", None)
        if not violated_burden_name or not responding_actor:
            continue
        kind = getattr(vr, "response_kind", "") or ""
        creates_burden_ref = getattr(vr, "creates_burden", None)
        escalate_to_ref = getattr(vr, "escalate_to", None)
        burden_role = getattr(getattr(vr, "burden_role", None), "name", None)  # AM-115
        revokes = getattr(vr, "revokes", None) or []  # AM-115
        suspends = getattr(vr, "suspends", None) or []  # 2.5.0-2
        expires = getattr(vr, "expires", None) or []  # 2.5.0-2

        # (responded key, what was violated, violator): each violated
        # instance, then (2.3.0-4) each violation record naming the token.
        occurrences = [
            ((vr.name, inst.token_name, inst.holder, inst.granted_at_tick),
             f"'{inst.token_name}' by '{inst.holder}'", inst.holder)
            for inst in tokens
            if inst.token_name == violated_burden_name and inst.state == "violated"
        ]
        also_refused = getattr(vr, "also_on_refused_attempts", False)
        occurrences += [
            ((vr.name,) + rec.occurrence,
             f"{_KIND_TEXT[rec.kind]} '{rec.rule}' by '{rec.violator}' in "
             f"'{rec.behaviour}' at step {rec.occurred_at}", rec.violator)
            for rec in state.violation_records
            if rec.rule == violated_burden_name and rec.kind in _BREACH_KINDS
            and (rec.source == "declared" or also_refused)
        ]
        for key, violation, violator in occurrences:
            if key in responded:
                continue
            responded.add(key)
            fired.append(vr.name)
            kind_line = f"fired '{vr.name}' ({kind}) on violation of {violation}"

            # 1 — creates_burden, to obligates or (AM-115) to each actor
            # filling creates_burden_for_role; with no filler, nobody.
            if creates_burden_ref is not None:
                cb = creates_burden_ref.name
                if burden_role:
                    recipients = sorted({a.actor_name for a in state.actors
                                         if a.role_name == burden_role})
                    if not recipients:
                        effects_log.append(
                            f"fired '{vr.name}': no actor fills role '{burden_role}'; "
                            f"'{cb}' not granted"
                        )
                else:
                    recipients = [responding_actor]
                for recipient in recipients:
                    if any(t.token_name == cb and t.holder == recipient
                           and t.state == "active" for t in tokens):
                        effects_log.append(
                            f"fired '{vr.name}': '{recipient}' already holds "
                            f"active '{cb}'; not granted again"
                        )
                    else:
                        tokens.append(token_from_spec(spec, cb, recipient, tick))
                        causes[_instance_key(tokens[-1])] = ("response", vr.name)
                        effects_log.append(f"fired '{vr.name}': granted '{cb}' to '{recipient}'")
            else:
                effects_log.append(kind_line)

            # 2 — escalate_to
            if escalate_to_ref is not None:
                effects_log.append(f"escalated '{vr.name}' to '{escalate_to_ref.name}'")

            # 3 — response_kind line, after the grant line
            if creates_burden_ref is not None:
                effects_log.append(kind_line)

            # 4 — AM-115: revoke exactly the listed Authorizations, whatever
            # the response_kind; else terminate revokes the violator chain's.
            if revokes:
                for auth in revokes:
                    tokens = _revoke_for_response(
                        tokens, spec, auth, responding_actor, tick, effects_log, causes)
            elif kind == "terminate":
                tokens = _terminate_authorizations(
                    tokens, spec, _violator_chain(spec, violator),
                    responding_actor, tick, effects_log, causes,
                )

            # 5 — 2.5.0-2: suspend, then expire, each listed Authorization's
            # permit, each list in written order, after any revocation above:
            # every suspends line first, then every expires line.
            for auth in suspends:
                tokens = _act_on_response_permit(
                    tokens, state.actors, auth, responding_actor, vr.name, "suspend",
                    effects_log, causes)
            for auth in expires:
                tokens = _act_on_response_permit(
                    tokens, state.actors, auth, responding_actor, vr.name, "expire",
                    effects_log, causes)

    new_tick = tick + 1 if fired else tick
    new_state = state.with_tokens(tokens).with_tick(new_tick).with_responded(responded)
    record = TransitionRecord(
        tick=tick,
        actor_name="system",
        action_name="fire_violation_responses",
        outcome="ok",
        discharged=(),
        effects=tuple(effects_log),
        violations=(),
        fired_responses=tuple(fired),
        token_events=_token_events(state.tokens, new_state.tokens, tick, "system",
                                   "response", None, causes),
    )
    return new_state, record


def _strict_actionable_burdens(state: WorldState) -> List[Tuple[str, str]]:
    """(token_name, holder) for every active, discharge_mode: strict burden
    whose holder is enrolled — the live-engine mirror of el_kripke.py's
    has_strict_pending_dischargeable check (Rule T3). state == 'active',
    never 'pending' — §7.8.7's masked/suspended state is a different thing,
    not what this predicate means."""
    enrolled = {a.actor_name for a in state.actors}
    return sorted(
        (tok.token_name, tok.holder)
        for tok in state.tokens
        if tok.kind == "burden"
        and tok.discharge_mode == "strict"
        and tok.state == "active"
        and tok.holder in enrolled
    )


def _list_and(items: List[str]) -> str:
    """Serial-comma join for reason strings: a / a and b / a, b, and c."""
    if len(items) <= 1:
        return items[0] if items else ""
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def _unaddressed_strict_burdens(
    state: WorldState, addressed: Optional[Set[str]] = None
) -> List[Tuple[str, str]]:
    """AM-76: _strict_actionable_burdens(state) minus any token_name in
    `addressed` — the strict burdens THIS call would still leave
    outstanding if it proceeded. `addressed` names burdens the current
    call discharges, not burdens already resolved by some earlier call."""
    addressed = addressed or set()
    return [(n, h) for n, h in _strict_actionable_burdens(state) if n not in addressed]


def _strict_block_reason(blocking: List[Tuple[str, str]], tail: str) -> str:
    """AM-76: shared reason-string builder, extracted from advance_clock()'s
    AM-49 logic so every strict-mode guard reads identically. `tail` names
    what can't proceed yet, e.g. 'before time can advance' or 'before this
    action can proceed'."""
    parts = [f"'{name}' (held by '{holder}')" for name, holder in blocking]
    noun = "strict burden" if len(parts) == 1 else "strict burdens"
    verb = "is" if len(parts) == 1 else "are"
    return f"{noun} {_list_and(parts)} {verb} actionable and must be discharged {tail}"


def advance_clock(state: WorldState, ticks: int) -> Tuple[WorldState, TransitionRecord]:
    """
    Let simulated time pass without performing any domain action.

    Exists purely so a caller can drive WorldState.tick forward to reach a
    Burden's deadline_steps threshold — the "time passes" primitive that
    check_live_violations()'s elapsed-vs-deadline check needs — without
    burning ticks via unrelated no-op actions (e.g. re-reinstating an
    already-active authorization N times just to advance the clock, which
    would pollute the ledger with N fake events that never really happened).
    Deliberately has no action semantics: it never discharges a burden,
    grants or transitions any token, or triggers any event. It is the
    honest alternative to that no-op-action workaround, not a shortcut
    around governance — check_live_violations()/fire_violation_responses()
    are still the only things that ever act on elapsed time.

    Advances tick by exactly `ticks` — unless blocked (see AM-49 below).
    Otherwise unconditional, like revoke_authorization()/
    reinstate_authorization(), not the conditional-advance exception
    check_live_violations()/fire_violation_responses() make for no-op
    polls: there is no such thing as a no-op call here, every successful
    call is a real, deliberate jump forward. Raises ValueError if ticks < 1
    — mirrors the KeyError-on-bad-input convention
    revoke_authorization()/reinstate_authorization() already use for
    invalid arguments, just ValueError since this is a bad value rather
    than a bad lookup key (same distinction el_api.py's consent_event()
    already draws, catching ValueError separately from KeyError).

    AM-49: blocked when one or more discharge_mode: strict Burdens are
    currently active and actionable (holder enrolled) — mirrors
    el_kripke.py Rule T3's tick-suppression (a strict obligation that CAN
    be discharged right now MUST be; time may not pass while its holder is
    active). Returns outcome='blocked' via the same _blocked()/
    TransitionRecord convention advance() uses — never raises for this
    case. tick is left completely untouched, regardless of ticks
    requested. reason names every blocking burden and its holder.

    Returns (new_state, record). record.effects holds a single line
    documenting the jump, e.g. "clock advanced 8 tick(s): 0 → 8", when
    outcome == 'ok'. outcome is 'blocked' for the strict-burden case
    above, 'ok' otherwise — never 'violation', that part of the original
    convention is unchanged.
    """
    if ticks < 1:
        raise ValueError(f"ticks must be >= 1, got {ticks}")

    tick = state.tick

    blocking = _unaddressed_strict_burdens(state)
    if blocking:
        reason = _strict_block_reason(blocking, "before time can advance")
        return _blocked(state, "system", "advance_clock", reason, tick)

    new_tick = tick + ticks
    new_state = state.with_tick(new_tick)
    record = TransitionRecord(
        tick=tick,
        actor_name="system",
        action_name="advance_clock",
        outcome="ok",
        discharged=(),
        effects=(f"clock advanced {ticks} tick(s): {tick} → {new_tick}",),
        violations=(),
    )
    return new_state, record


# ── CLI / test ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    from pathlib import Path

    _here = Path(__file__).parent
    sys.path.insert(0, str(_here))

    from el_parser import parse

    scenario = _here.parent / "scenarios" / "consent" / "consent_scenario.el"
    result = parse(scenario, validate=False)
    if not result.ok:
        print(f"Parse failed: {result.errors}")
        sys.exit(1)

    spec = result.model
    print(f"Parsed '{spec.name}' — {len(spec.elements)} elements")

    # ── Build initial WorldState ──────────────────────────────────────────────
    # Three EnterpriseObjects enrolled in their community roles.
    # AIDiagnosticAgent holds seekConsentObligation (end of delegation chain)
    # and aiAnalysisPermit (required by seekConsent per grammar).
    s = initial_state()
    s = enroll(s, "GPPracticeParty",    "gpRole")
    s = enroll(s, "SpecialistAgent",    "specialistRole")
    s = enroll(s, "AIDiagnosticAgent",  "aiAgentRole")
    s = grant_token(s, token_from_spec(spec, "seekConsentObligation", "AIDiagnosticAgent", s.tick))
    s = grant_token(s, token_from_spec(spec, "aiAnalysisPermit",      "AIDiagnosticAgent", s.tick))

    print(f"\nInitial WorldState (tick {s.tick}):")
    for tok in s.tokens:
        print(f"  {tok.kind} '{tok.token_name}' held by {tok.holder} [{tok.state}]"
              f" for_action={tok.for_action!r}")

    passed = 0

    # ── Test 1: blocked — precondition absent from facts ──────────────────────
    _, r1 = advance(s, "seekConsent", spec, "AIDiagnosticAgent", facts={})
    assert r1.outcome == "blocked", f"T1 expected blocked, got {r1}"
    assert "precondition" in (r1.reason or "").lower(), f"T1 wrong reason: {r1.reason}"
    print(f"\nPASS T1: seekConsent blocked — {r1.reason}")
    passed += 1

    # ── Test 2: blocked — permit not held ─────────────────────────────────────
    s_no_permit = initial_state()
    s_no_permit = enroll(s_no_permit, "AIDiagnosticAgent", "aiAgentRole")
    s_no_permit = grant_token(
        s_no_permit,
        token_from_spec(spec, "seekConsentObligation", "AIDiagnosticAgent", s_no_permit.tick)
    )
    # aiAnalysisPermit intentionally NOT granted
    _, r2 = advance(s_no_permit, "seekConsent", spec, "AIDiagnosticAgent",
                    facts={"Patient must be contactable": True})
    assert r2.outcome == "blocked", f"T2 expected blocked, got {r2}"
    assert "permit" in (r2.reason or "").lower(), f"T2 wrong reason: {r2.reason}"
    print(f"PASS T2: seekConsent blocked — {r2.reason}")
    passed += 1

    # ── Test 3: seekConsent passes — permit held, precondition met ────────────
    s3, r3 = advance(s, "seekConsent", spec, "AIDiagnosticAgent",
                     facts={"Patient must be contactable": True})
    assert r3.outcome == "ok", f"T3 expected ok, got {r3}"
    # seekConsent has no DeonticEffect destroy, for_action mismatch → no discharge yet
    assert "seekConsentObligation" not in r3.discharged, \
        "T3 should not have discharged (no effect or for_action match)"
    print(f"PASS T3: seekConsent executed (permit held, precondition met)"
          f" — effects: {r3.effects or '(none)'}")
    passed += 1

    # ── Test 4: discharge seekConsentObligation via for_action match ──────────
    # seekConsentObligation.for_action = "seek_patient_consent"
    # Calling advance with that exact string triggers step-3b discharge.
    s4, r4 = advance(s, "seek_patient_consent", spec, "AIDiagnosticAgent")
    assert r4.outcome == "ok", f"T4 expected ok, got {r4}"
    assert "seekConsentObligation" in r4.discharged, \
        f"T4 expected burden discharged, discharged={r4.discharged}"
    discharged_tok = next(
        t for t in s4.tokens if t.token_name == "seekConsentObligation"
    )
    assert discharged_tok.state == "discharged", \
        f"T4 token state should be 'discharged', got '{discharged_tok.state}'"
    print(f"PASS T4: seekConsentObligation discharged via for_action match"
          f" — tick {r4.tick} → {s4.tick}")
    passed += 1

    # ── Test 5: non-enrolled actor blocked ────────────────────────────────────
    _, r5 = advance(s, "seekConsent", spec, "UnknownActor")
    assert r5.outcome == "blocked", f"T5 expected blocked, got {r5}"
    print(f"PASS T5: non-enrolled actor blocked — {r5.reason}")
    passed += 1

    print(f"\n{passed}/5 tests passed.")
