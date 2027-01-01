"""
el_runtime.py
=============
Stateful facade over el_engine.py with an append-only ledger (Layer 3).

Standard reference: ISO/IEC 15414:2015 §6.6, §7.8, §7.10
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import List, Optional, Tuple

from el_engine import (
    DeadlineClock,
    _has_date_shape,
    _has_deadline_magnitude,
    _permit_elapsed,
    _require_aware,
    _spec_deadline,
    _token_events,
    WorldState,
    TokenInstance,
    TransitionRecord,
    advance as _engine_advance,
    advance_clock as _engine_advance_clock,
    breach_history_queries,
    check_live_violations as _engine_check_live_violations,
    claim as _engine_claim,
    decline as _engine_decline,
    declare_breach as _engine_declare_breach,
    declare_violation as _engine_declare_violation,
    discharge_burden as _engine_discharge_burden,
    enroll,
    enroll_role_fillers,
    fire_event as _engine_fire_event,
    fire_violation_responses as _engine_fire_violation_responses,
    grant_token,
    initial_state,
    join_role,
    reinstate_authorization as _engine_reinstate_authorization,
    revoke_authorization as _engine_revoke_authorization,
    role_fillers,
    token_from_spec,
)

# ── Federation helpers ────────────────────────────────────────────────────────

def _collect_domain_actors(domain) -> list:
    """Return [(actor_name, domain_name)] for all objects in a Domain.

    Reads controlling_objects and controlled_objects populated by P8.
    """
    result = []
    for obj in getattr(domain, "controlling_objects", []):
        result.append((obj.name, domain.name))
    for obj in getattr(domain, "controlled_objects", []):
        result.append((obj.name, domain.name))
    return result


def _build_delegation_chain(spec, token_name: str) -> list:
    """Trace the Commitment → Delegation* accountability chain for token_name.

    Returns a list of (step_kind, actor_name) tuples in chain order:
      ('commitment', actor_name)
      ('delegation', delegator_name → delegate_name)
    """
    chain = []

    # Find the Commitment that creates the token
    root_actor = None
    for el in spec.elements:
        if type(el).__name__ == "Commitment":
            burden = getattr(el, "burden", None)
            if burden and getattr(burden, "name", None) == token_name:
                root_actor = getattr(el, "actor", None)
                actor_name = root_actor.name if root_actor else "?"
                chain.append(("commitment", actor_name))
                break

    # Walk the Delegation chain (order: each step's from = previous delegate)
    visited = set()
    changed = True
    while changed:
        changed = False
        for el in spec.elements:
            if type(el).__name__ == "Delegation" and el.name not in visited:
                burden = getattr(el, "burden", None)
                if burden and getattr(burden, "name", None) == token_name:
                    delegator = getattr(el, "delegator", None)
                    delegate  = getattr(el, "delegate", None)
                    d_from = delegator.name if delegator else "?"
                    d_to   = delegate.name  if delegate  else "?"
                    chain.append(("delegation", f"{d_from} → {d_to}"))
                    visited.add(el.name)
                    changed = True
    return chain


class Runtime:
    """Stateful governance runtime: WorldState + EnterpriseSpec + append-only ledger."""

    def __init__(self, state: WorldState, spec,
                 clock: Optional[DeadlineClock] = None) -> None:
        self._state = state
        self._spec = spec
        self._ledger: List[TransitionRecord] = []
        # The build record: one 'granted' event (by 'model', cause 'initial')
        # for each token in the state the runtime starts from. Kept out of
        # _ledger, which records acts; history() returns both.
        self._build_record = TransitionRecord(
            tick=state.tick,
            actor_name="model",
            action_name="build",
            outcome="ok",
            discharged=(),
            effects=(),
            violations=(),
            token_events=_token_events((), state.tokens, state.tick, "model", "initial"),
        )
        # 2.1.0-7: the run's wall clock (None: date deadlines are not judged)
        # and the latest as_at accepted by check_live_violations().
        self._clock = clock
        self._last_as_at: Optional[datetime] = None

    @property
    def clock(self) -> Optional[DeadlineClock]:
        """2.1.0-7: the runtime's DeadlineClock, or None."""
        return self._clock

    @property
    def last_as_at(self) -> Optional[datetime]:
        """2.1.0-7: the latest as_at accepted by check_live_violations(), or None."""
        return self._last_as_at

    def _check_as_at(self, as_at: Optional[datetime]) -> None:
        """2.1.0-7: as_at is timezone-aware and not earlier than last_as_at
        (an equal one is accepted); ValueError otherwise."""
        _require_aware(as_at)
        if as_at is not None and self._last_as_at is not None and as_at < self._last_as_at:
            raise ValueError(
                f"as_at {as_at.isoformat()} is earlier than the last as_at "
                f"{self._last_as_at.isoformat()}"
            )

    @classmethod
    def build_from_spec(cls, spec, clock: Optional[DeadlineClock] = None) -> "Runtime":
        """
        Factory: enroll all EnterpriseObject actors from spec; grant their
        declared tokens instantiated as TokenInstance objects.

        AM-114: an object that `fills` roles (Community/Federation body) is
        enrolled once per role through join_role(), so on_join grants apply;
        every other object is enrolled with no role, and fills none.
        """
        state = initial_state(spec)   # 2.1.0-3: seeds policy_values

        fillers = {actor for actor, _ in role_fillers(spec)}
        for el in spec.elements:
            if type(el).__name__ == "EnterpriseObject" and el.name not in fillers:
                state = enroll(state, el.name)
        state, _ = enroll_role_fillers(state, spec)

        for el in spec.elements:
            if type(el).__name__ != "EnterpriseObject":
                continue

            for tok_ref in getattr(el, "holds_tokens", []) or []:
                tok_name = tok_ref.name if hasattr(tok_ref, "name") else str(tok_ref)
                if any(t.token_name == tok_name and t.holder == el.name
                       for t in state.tokens):
                    continue  # AM-114: already granted by an on_join
                try:
                    state = grant_token(state, token_from_spec(spec, tok_name, el.name, state.tick))
                except KeyError:
                    pass

        # Known gap: tokens assigned via top-level CommitmentDecl and
        # DelegationDecl are not enrolled here.  Callers must grant those
        # tokens manually with grant_token() / el_engine.token_from_spec()
        # after calling build_from_spec().  Resolving the CommitmentDecl /
        # DelegationDecl chains automatically is a future refinement.
        return cls(state, spec, clock)

    @classmethod
    def build_from_federation(cls, spec,
                              clock: Optional[DeadlineClock] = None) -> "Runtime":
        """
        Factory (AM-25): enroll all actors from every Domain member of every
        Federation in spec, tagged with their domain name. Then traverse
        CommitmentDecl → DelegationDecl chains to auto-grant the burden token
        to the terminal delegate in each chain.

        This resolves the Step 6 known gap noted in build_from_spec(): tokens
        assigned via CommitmentDecl/DelegationDecl were not enrolled automatically.

        Steps:
          1. Find all Federation elements in spec.
          2. For each Federation member that is a Domain, collect its
             controlling and controlled EnterpriseObjects.
          3. Enroll each object with community_tag = domain.name.
          4. For each Commitment, find the terminal delegate in its
             Delegation chain and grant the committed burden token to them.
        """
        state = initial_state(spec)   # 2.1.0-3: seeds policy_values

        # Step 1–3: enroll actors from domain members
        for el in spec.elements:
            if type(el).__name__ != "Federation":
                continue
            for member_ref in getattr(el, "members", []):
                # AM-26: members is List[MemberRef]; dereference to the community
                member = getattr(member_ref, "community", member_ref)
                if type(member).__name__ != "Domain":
                    continue
                for actor_name, domain_name in _collect_domain_actors(member):
                    # Avoid duplicate enrolment if actor appears in multiple domains
                    already = any(a.actor_name == actor_name for a in state.actors)
                    if not already:
                        state = enroll(state, actor_name, community_tag=domain_name)

        # AM-114: role fillers stated in Community/Federation bodies, through
        # join_role() (on_join grants apply), tagged with the filler's domain
        # when it has one.
        tags = {a.actor_name: a.community_tag for a in state.actors}
        for actor_name, role_name in role_fillers(spec):
            state, _ = join_role(state, spec, actor_name, role_name,
                                 tags.get(actor_name, ""))

        # Step 4: auto-grant terminal burden via Commitment → Delegation chain
        for el in spec.elements:
            if type(el).__name__ != "Commitment":
                continue
            burden_ref = getattr(el, "burden", None)
            if not burden_ref:
                continue
            token_name = getattr(burden_ref, "name", None)
            if not token_name:
                continue

            # Find the terminal delegate for this token using set arithmetic:
            # terminal = {delegates} − {delegators}  (a delegate who never delegates further)
            delegators: set = set()
            delegate_objs: dict = {}   # name → EnterpriseObject
            for d in spec.elements:
                if type(d).__name__ != "Delegation":
                    continue
                d_burden = getattr(d, "burden", None)
                if not d_burden or getattr(d_burden, "name", None) != token_name:
                    continue
                from_obj = getattr(d, "delegator", None)
                to_obj   = getattr(d, "delegate",  None)
                if from_obj:
                    delegators.add(from_obj.name)
                if to_obj:
                    delegate_objs[to_obj.name] = to_obj

            terminals = set(delegate_objs) - delegators
            terminal = delegate_objs.get(next(iter(terminals))) if terminals else None
            found_any_delegation = bool(delegate_objs)

            # If no delegation exists, grant directly to the committing actor
            if not found_any_delegation:
                actor_ref = getattr(el, "actor", None)
                if actor_ref:
                    terminal = actor_ref

            if terminal is None:
                continue

            # Grant the token to the terminal actor if they are enrolled
            enrolled_names = {a.actor_name for a in state.actors}
            if terminal.name in enrolled_names:
                try:
                    state = grant_token(state, token_from_spec(spec, token_name, terminal.name, state.tick))
                except KeyError:
                    pass

        return cls(state, spec, clock)

    def advance(self, action_name: str, actor_name: str,
                facts: Optional[dict] = None) -> TransitionRecord:
        """Execute one governed action step and append the record to the ledger.
        2.3.0-8: a refusal at Step 5 (embargo) or Step 6 (permit not held) is
        also recorded as a refused attempt (record_refused_attempts)."""
        new_state, record = _engine_advance(
            self._state, action_name, self._spec, actor_name, facts,
            record_refused_attempts=True,
        )
        self._state = new_state
        self._ledger.append(record)
        return record

    def revoke_authorization(self, authorization_name: str) -> TransitionRecord:
        """Withdraw a revocable Authorization and append the event to the ledger. (AM-31)"""
        new_state, record = _engine_revoke_authorization(
            self._state, self._spec, authorization_name
        )
        self._state = new_state
        self._ledger.append(record)
        return record

    def reinstate_authorization(self, authorization_name: str) -> TransitionRecord:
        """(Re-)establish a revocable Authorization's grant and append the event
        to the ledger. (R30 Option B)"""
        new_state, record = _engine_reinstate_authorization(
            self._state, self._spec, authorization_name
        )
        self._state = new_state
        self._ledger.append(record)
        return record

    def claim(self, token_name: str, actor_name: str) -> TransitionRecord:
        """Take a CLAIMABLE burden token as actor_name, and append the record
        to the ledger. The burden becomes active and its claimable siblings
        lapse; its action is not performed, which takes a later advance().
        (DN_005 §3 Option C)"""
        new_state, record = _engine_claim(
            self._state, self._spec, token_name, actor_name
        )
        self._state = new_state
        self._ledger.append(record)
        return record

    def decline(self, token_name: str, actor_name: str) -> TransitionRecord:
        """Record that actor_name declines a CLAIMABLE burden token, and
        append the record to the ledger. Nothing is performed: the burden's
        action does not run, no token changes, and the offer stays open.
        The tick advances by one, so a decline is refused while a strict
        burden stops time. (DN_005 §3 Option C)"""
        new_state, record = _engine_decline(
            self._state, self._spec, token_name, actor_name
        )
        self._state = new_state
        self._ledger.append(record)
        return record

    def discharge_burden(self, burden_name: str) -> TransitionRecord:
        """Directly discharge a Burden by name — no Action, no actor-initiated
        step — and append the event to the ledger. Idempotent on an
        already-discharged burden; refused ('blocked') when no instance is
        open or discharged: nobody has taken the burden (claimable or lapsed),
        or it is violated or superseded; see el_engine.discharge_burden()'s
        docstring."""
        new_state, record = _engine_discharge_burden(
            self._state, self._spec, burden_name
        )
        self._state = new_state
        self._ledger.append(record)
        return record

    def declare_violation(self, burden_name: str, declarer: str, at_tick: int,
                          facts: Optional[dict] = None) -> TransitionRecord:
        """AM-115: declare an overdue strict Burden violated, as `declarer`,
        judged at wall-clock step `at_tick`; append the event to the ledger.
        Fires no ViolationResponse — call fire_violation_responses() next.
        See el_engine.declare_violation()'s docstring."""
        new_state, record = _engine_declare_violation(
            self._state, self._spec, burden_name, declarer, at_tick, facts
        )
        self._state = new_state
        self._ledger.append(record)
        return record

    def declare_breach(self, token_name: str, kind: str, violator: str, behaviour: str,
                       declarer: str, occurred_at: int, rule_holder: Optional[str] = None,
                       facts: Optional[dict] = None) -> TransitionRecord:
        """2.3.0-2: declare a violation of a permit or embargo that occurred at
        step `occurred_at`, as `declarer`; append the record to the ledger.
        Whether each token was in force then is read from history()
        (in_force_at()) and passed to el_engine.declare_breach(), which stays
        pure; see its docstring. Fires no ViolationResponse."""
        in_force = {
            (token, holder): self.in_force_at(token, holder, occurred_at)
            for token, holder in breach_history_queries(
                self._spec, token_name, kind, violator, behaviour, rule_holder)
        }
        new_state, record = _engine_declare_breach(
            self._state, self._spec, token_name, kind, violator, behaviour, declarer,
            occurred_at, rule_holder, facts, in_force)
        self._state = new_state
        self._ledger.append(record)
        return record

    def check_live_violations(self, as_at: Optional[datetime] = None,
                              facts: Optional[dict] = None,
                              report: Optional[list] = None) -> TransitionRecord:
        """Sweep active, discharge_mode: eventual Burdens for elapsed deadlines,
        transitioning any past due to 'violated'; append the event to the
        ledger. discharge_mode: strict Burdens are never touched here — see
        el_engine.check_live_violations()'s docstring for why. Mirrors
        revoke_authorization()/reinstate_authorization()'s direct-call
        pattern: no calling actor, so the ledger entry attributes to
        'system' the same way fire_event() attributes to `source`. Unlike
        revoke/reinstate, tick only advances on a real transition, not on
        a no-op poll — deliberate exception, see el_engine.py.

        2.1.0-7: date-deadline Burdens are judged against `as_at`
        (timezone-aware) under the runtime's clock. An as_at earlier than
        last_as_at raises ValueError, with nothing ledgered; an accepted one
        becomes last_as_at, whether or not anything was violated.

        2.1.0-18: `facts` are the values reported for the standing duties'
        keeps conditions at this check; they are passed through, not
        stored.

        2.5.0-1: also moves active and pending permits whose time is up to
        'expired'. An expiry is not a violation; the tick advances once if
        any permit expired."""
        self._check_as_at(as_at)
        new_state, record = _engine_check_live_violations(
            self._state, self._spec, self._clock, as_at, facts,   # 2.1.0-18: facts not stored
            report)                                                # 2.1.0-21: per-duty verdicts
        self._state = new_state
        self._ledger.append(record)
        if as_at is not None:
            self._last_as_at = as_at
        return record

    def fire_violation_responses(self) -> TransitionRecord:
        """Fire each declared ViolationResponse whose on_violation_of Burden is
        currently VIOLATED; append the event to the ledger. Idempotent per
        violated instance (AM-104: WorldState.responded) — see
        el_engine.fire_violation_responses()'s docstring for
        the exact predicate. Deliberately separate from
        check_live_violations() (kept a pure detector); mirrors its
        direct-call pattern and conditional tick-advance (no-op stays free).
        2.5.0-2: a response can also suspend or expire the permit an
        Authorization grants: `suspends:` moves it from active to pending,
        `expires:` from active or pending to expired, for the
        Authorization's to_agent or the actors filling its to_role; every
        other instance gets a "had no effect" line."""
        new_state, record = _engine_fire_violation_responses(self._state, self._spec)
        self._state = new_state
        self._ledger.append(record)
        return record

    def advance_clock(self, ticks: int) -> TransitionRecord:
        """Let simulated time pass by `ticks`, with no domain action performed;
        append the event to the ledger. Mirrors check_live_violations()/
        fire_violation_responses()'s direct-call pattern (no calling actor,
        so the ledger entry attributes to 'system'). See
        el_engine.advance_clock()'s docstring for why this exists — the
        honest alternative to burning ticks via unrelated no-op actions."""
        new_state, record = _engine_advance_clock(self._state, ticks)
        self._state = new_state
        self._ledger.append(record)
        return record

    def fire_event(self, event_name: str, source: str = "external") -> TransitionRecord:
        """
        Directly fire a named event against the current state, activating any
        token whose triggered_by matches it — without requiring an Action/emits.
        Used for externally-driven events (e.g. FHIR resource state changes)
        that have no corresponding DSL action, mirroring revoke_authorization()'s
        direct-call pattern (AM-31) rather than routing through advance().
        AM-113: also discharges every active burden whose discharged_by names
        the event, whoever holds it.

        `source` documents the event's origin in the ledger (e.g. a FHIR
        resource reference) since there is no DSL actor performing this event.
        """
        new_state, record = _engine_fire_event(
            self._state, self._spec, event_name, source
        )
        self._state = new_state
        self._ledger.append(record)
        return record

    def accountability_chain(self, token_name: str) -> List[TransitionRecord]:
        """Return all ledger entries that mention the named token, in order."""
        return [
            r for r in self._ledger
            if token_name in r.discharged
            or any(token_name in e for e in r.effects)
            or any(token_name in v for v in r.violations)
        ]

    @property
    def build_record(self) -> TransitionRecord:
        """The record of the initial grants: the tokens the runtime started with."""
        return self._build_record

    def history(self) -> Tuple[TransitionRecord, ...]:
        """The build record, then the ledger, in order."""
        return (self._build_record, *self._ledger)

    def _fold_instances(self, token_name: str, holder: str,
                        tick: Optional[int] = None) -> Optional[Counter]:
        """The (instance key, state) pairs held by `holder` under
        `token_name` that history()'s events describe: after the build
        record and every record with a tick below `tick` (all of them when
        `tick` is None). None if an event changes an instance the fold
        does not have."""
        live: Counter = Counter()
        for record in self.history():
            if tick is not None and record is not self._build_record and record.tick >= tick:
                continue
            for e in record.token_events:
                if e.token_name != token_name or e.holder != holder:
                    continue
                key = (e.token_kind, e.granted_at_tick)
                if e.from_state is not None:
                    if live[(key, e.from_state)] < 1:
                        return None
                    live[(key, e.from_state)] -= 1
                if e.to_state is not None:
                    live[(key, e.to_state)] += 1
        return +live

    def token_states_at(self, token_name: str, holder: str,
                        tick: int) -> Optional[Tuple[str, ...]]:
        """The states of the instances of `token_name` held by `holder` when
        an act at `tick` was judged: after the build record and every event
        of a record with a lower tick (every act that changes a token
        advances the tick). One state per instance, by grant tick; () if
        none was held. None (unknown) when `tick` is before the build
        record's tick or after the current tick, or when the history does
        not reproduce the holder's current instances of the token (a change
        made outside the runtime's methods)."""
        if tick < self._build_record.tick or tick > self._state.tick:
            return None
        current = +Counter(((t.kind, t.granted_at_tick), t.state) for t in self._state.tokens
                           if t.token_name == token_name and t.holder == holder)
        if self._fold_instances(token_name, holder) != current:
            return None
        live = self._fold_instances(token_name, holder, tick)
        if live is None:
            return None
        return tuple(state for (_, state) in sorted(live.elements(),
                                                    key=lambda ks: (ks[0][1], ks[1])))

    def in_force_at(self, token_name: str, holder: str, tick: int) -> Optional[bool]:
        """Whether `holder` held `token_name` in force when an act at `tick`
        was judged: True or False, or None when that is unknown. In force
        means active (token_states_at()) and, for a permit, not elapsed at
        `tick` (2.5.0-1). A holder with several active instances is in force
        if any of them is."""
        states = self.token_states_at(token_name, holder, tick)
        if states is None:
            return None
        if "active" not in states:
            return False
        answers = [self._active_instance_in_force(token_name, holder, key, tick)
                   for key, state in self._fold_instances(token_name, holder, tick)
                   if state == "active"]
        if True in answers:
            return True
        return None if None in answers else False

    def _active_instance_in_force(self, token_name: str, holder: str,
                                  key: Tuple[str, int], tick: int) -> Optional[bool]:
        """For an instance the fold shows active at `tick`, identified by
        `key` (kind, grant tick): whether it was also in force. A burden or
        an embargo was. A permit's clock start and deadline come from the
        holder's current instance with the same key; instances with the same
        key cannot be told apart, so any of them not elapsed is enough. With
        no current instance (the holder transferred it away), None if the
        specification gives the permit a duration with a measurable
        magnitude, and True if it does not."""
        kind, granted_at_tick = key
        if kind != "permit":
            return True
        current = [t for t in self._state.tokens
                   if t.token_name == token_name and t.holder == holder
                   and t.kind == kind and t.granted_at_tick == granted_at_tick]
        if current:
            return any(not _permit_elapsed(t, tick) for t in current)
        deadline = _spec_deadline(self._spec, token_name)
        return None if _has_deadline_magnitude(deadline) and not _has_date_shape(deadline) else True

    def current_state(self) -> WorldState:
        """Return the current immutable WorldState."""
        return self._state


# ── Federation demo (AM-25) ───────────────────────────────────────────────────

if __name__ == "__main__":
    import sys
    from pathlib import Path

    _here = Path(__file__).parent
    sys.path.insert(0, str(_here))

    from el_parser import parse

    scenario = _here.parent / "scenarios" / "consent" / "federation_consent_scenario.el"
    result = parse(scenario, validate=False)
    if not result.ok:
        print(f"Parse failed:")
        for e in result.errors:
            print(f"  {e}")
        sys.exit(1)

    spec = result.model
    print(f"Parsed '{spec.name}' — {len(spec.elements)} elements")

    # ── build_from_federation ─────────────────────────────────────────────────
    runtime = Runtime.build_from_federation(spec)
    state = runtime.current_state()

    print(f"\nEnrolled actors ({len(state.actors)}):")
    for a in state.actors:
        tag = f"  [{a.community_tag}]" if a.community_tag else ""
        print(f"  {a.actor_name}{tag}")

    print(f"\nGranted tokens ({len(state.tokens)}):")
    for t in state.tokens:
        print(f"  {t.kind} '{t.token_name}' → {t.holder}"
              f"  [{t.state}] discharge_mode={t.discharge_mode} priority={t.priority}")

    # ── Static accountability chain from spec ─────────────────────────────────
    print(f"\nStatic accountability chain for 'seekConsentObligation':")
    for step_kind, detail in _build_delegation_chain(spec, "seekConsentObligation"):
        if step_kind == "commitment":
            print(f"  commitment  by {detail}")
        else:
            print(f"  delegation  {detail}")

    # ── Runtime discharge ─────────────────────────────────────────────────────
    print(f"\nDischarging seekConsentObligation via seek_patient_consent ...")
    r = runtime.advance("seek_patient_consent", "AISpecialistAgent")
    print(f"  outcome   : {r.outcome}")
    print(f"  discharged: {r.discharged}")
    print(f"  effects   : {r.effects or '(none)'}")
    if r.reason:
        print(f"  reason    : {r.reason}")

    print(f"\nRuntime ledger accountability chain for 'seekConsentObligation':")
    chain = runtime.accountability_chain("seekConsentObligation")
    for entry in chain:
        print(f"  tick={entry.tick}  actor={entry.actor_name}"
              f"  action={entry.action_name}  outcome={entry.outcome}"
              f"  discharged={entry.discharged}")
    if not chain:
        print("  (none — token not yet referenced in ledger)")
