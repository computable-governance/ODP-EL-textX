"""
el_kripke.py
============
Layer 4 — Kripke Semantics for ODP-EL / ISO 15414:2015

Implements Annex C of ISO/IEC 15414:2015 as a Python module.

Annex C specifies:
  C.1 — Why labelled transition systems are insufficient for obligations:
         a transition system can record what happened but cannot express
         "must eventually be discharged." Kripke models can.
  C.2 — Kripke frames: worlds W, reachability relation R ⊆ W×W,
         satisfaction relation ⊨ between worlds and behavioural formulae.
  C.3 — Utility function u: W → ℝ assigns a preference value to each world,
         weighted by modeller-specified obligation priority (AM-15).
  C.4 — Utility-weighted path prioritisation: expected_future_utility() over
         all reachable worlds from a given state; recommend_action() ranks
         available actions by expected future utility; walk_recommended_path()
         follows the best recommendation step by step — the BDI planner.

The modal operators implemented are (CTL-style over finite horizon H):
  AF φ  (inevitably φ)  — φ holds on ALL maximal paths eventually
                          → used for OBLIGATION verification
  EF φ  (possibly φ)    — φ holds on SOME path eventually
                          → used for PERMISSION verification
  AG φ  (always φ)      — φ holds in ALL reachable worlds
                          → used for INVARIANT checking

This module answers the Layer 4 question:
  "Across all possible futures, will obligation O eventually be discharged?"

Relationship to other layers
-----------------------------
  Layer 1 — computable-governance grammar (Igor Dejanovic)
  Layer 2 — el_grammar.tx + el_validator.py + el_reasoner.py
  Layer 3 — Runtime engine: WorldState, transitions, ledger
  Layer 4 — THIS MODULE

The reachability relation R is built from the DSL-EL delegation structure
alone — obligations, deadlines, and actor assignments generate the full
branching tree of possible futures. This is the primary and complete mode
of Layer 4 verification: it asks "across all conceivable futures, does the
obligation inevitably discharge?" before anything has happened at runtime.

An optional HYBRID mode (not yet implemented) would allow the
Layer 3 transition ledger to anchor the initial world to the current runtime
state and prune branches that are no longer reachable. This would support
post-hoc verification: "given what has already happened, is the obligation
still guaranteed to discharge from here?" The ledger supplements Layer 4;
it is not required for it.

Validation scenario (from position paper §6.4):
  Does GPPracticeParty → SpecialistAgent → AIDiagnosticAgent guarantee
  eventual discharge of seekConsentObligation?

Usage
-----
    from el_parser import parse
    from el_kripke import build_kripke_model, check_obligation, check_permission

    result = parse("my_spec.el")
    km     = build_kripke_model(result.model, horizon=10)

    report = km.check_obligation("seekConsentObligation")
    print(report.render())

    report = km.check_permission("seekConsentObligation")
    print(report.render())

    # Utility-ranked worlds from the initial world
    for w, u in km.ranked_reachable(km.initial):
        print(f"  step={w.step}  utility={u:.2f}  {dict(w.obligation_states)}")

Standalone test (consent scenario)
-----------------------------------
    python el_kripke.py
"""

from __future__ import annotations

import math
import sys
from collections import deque
from dataclasses import dataclass, field, replace
from enum import Enum, auto
from typing import Any, Callable, Dict, FrozenSet, Iterable, Iterator, List, Optional, Set, Tuple

# Relocated 2026-08-20 (see docs/CONCEPTS_INDEX.md, "discharge_mode: strict —
# enforcement exists only in the verifier, not the live runtime" and "Live
# violation triggering"): ObligationDescriptor and the Commitment/Delegation
# two-tier deadline lookup are Layer 3 accountability-chain concepts that
# Layer 4 depends on, not the reverse. el_engine.py now owns them;
# check_live_violations() there reuses the same logic build_kripke_model()
# and build_kripke_from_runtime() below already relied on.
from el_engine import (
    ObligationDescriptor,
    _activation_tick,
    _embargo_coverage,
    _build_obligation_descriptors,
    _commitment_root_for_token,
    _declaration_action_names,
    _declaring_roles,
    _find_spec_tokens_for_event,
    role_fillers,
    _parse_deadline_steps,
    deadline_text,   # 2.2.0-8
)


# ══════════════════════════════════════════════════════════════════════════════
# §C.1  —  Why we need Kripke models
# (Documented here as a comment; the code below embodies the alternative)
#
# A labelled transition system records whether a specific trace of actions
# conforms to a specification. It cannot express:
#
#   "For ALL possible sequences of future events, obligation O will
#    eventually be discharged."
#
# This is the AF□ operator in CTL, which requires quantification over the
# entire branching tree of futures — exactly what a Kripke model provides.
# ══════════════════════════════════════════════════════════════════════════════


# ══════════════════════════════════════════════════════════════════════════════
# §C.2  —  Worlds and the reachability relation
# ══════════════════════════════════════════════════════════════════════════════

class ObligationState(Enum):
    """
    The deontic lifecycle of a single obligation in one world.

    Corresponds to the deontic token states in ISO 15414 Annex A
    (Figure A.6: pending → active → discharged / violated / expired).
    """
    PENDING    = auto()   # obligation is active and awaiting discharge
    DISCHARGED = auto()   # obligation has been fulfilled — the goal state
    VIOLATED   = auto()   # deadline elapsed without discharge
    EXPIRED    = auto()   # context no longer applies (actor left community etc.)
    SUPERSEDED = auto()   # a sibling in the same TokenGroup discharged first;
                          # this obligation's purpose is fulfilled — not a failure.
                          # Excluded from utility() numerator and denominator (P3).
    WAITING    = auto()   # triggered_by event has not yet fired; not eligible for
                          # T1 discharge or T2 violation. Transitions to PENDING
                          # when its trigger event fires (P6 cascade).
    CLAIMABLE  = auto()   # AM-61 (see DN_003): masked pending an
                          # accept/reject Evaluation, distinct from WAITING's
                          # trigger-based masking. Only assigned at world
                          # construction to obligations that are members of an
                          # any_discharged TokenGroup AND have an associated
                          # structured Evaluation (see _build_claim_evaluations).
                          # Transitions to PENDING via C1 when a matching accept
                          # Evaluation exists for the holder; a reject Evaluation
                          # is a no-op (leaves the obligation CLAIMABLE, still
                          # available to the pool) — see C1 in successors().
    LAPSED     = auto()   # AM-61: a sibling CLAIMABLE obligation
                          # in the same any_discharged group whose claim
                          # opportunity was overtaken when a peer claimed first
                          # (C1). Distinct from SUPERSEDED (which marks a peer
                          # relieved because another member DISCHARGED, not
                          # merely claimed) — see DN_003 §5.3's rejected-vs-
                          # lapsed distinction, itself grounded in AU eRequesting's
                          # own rejected/cancelled split (DN_003 §1).


class ActorStatus(Enum):
    """
    Whether a given actor (party or agent) is currently active in its role.
    Actors can become INACTIVE through revocation or community departure.
    """
    ACTIVE   = auto()
    INACTIVE = auto()


# Immutable alias types used in World
_ObligStates = FrozenSet[Tuple[str, ObligationState]]   # (obligation_id, state)
_ActorStates = FrozenSet[Tuple[str, ActorStatus]]       # (actor_name, status)
_ActionOccurrences = FrozenSet[str]                     # action names that have occurred
_PermitStates = FrozenSet[Tuple[str, str]]              # (permit_name, "active"|"superseded")
_EmbargoStates = FrozenSet[Tuple[str, str]]             # (embargo_name, "active"|"lifted")
_DelegationStates = FrozenSet[Tuple[str, str]]           # (delegation_name, "active"|"revoked")
_HolderOverrides = FrozenSet[Tuple[str, str]]             # (obligation_id, current_holder_actor_name)
_ActivationSteps = FrozenSet[Tuple[str, int]]             # (obligation_id, step it became PENDING)


@dataclass(frozen=True)
class World:
    """
    A single possible world in the Kripke model.

    §C.2(a): "a set of worlds W, expressed in terms of arbitrarily many
    propositional variables."

    We represent a world as:
      - obligation_states : the deontic state of every tracked obligation
      - actor_states      : the active/inactive status of every tracked actor
      - occurred_actions  : action names that have occurred by this world
                            (T5 — Exercise; §7.8.8.2/§7.8.8.3 permit-occurrence).
                            Action occurrence is a fact about the world, not
                            about a token's lifecycle: a Permit is a standing
                            grant and does not itself transition when exercised
                            (unlike Burden's PENDING→DISCHARGED), so occurrence
                            cannot be recorded in obligation_states keyed by
                            token name — it needs its own action-indexed set.
      - permit_states     : per-world Permit activity ("active"|"superseded"),
                            DN_014 — mirrors obligation_states' role for
                            Burdens. Defaults to frozenset() ("not tracked
                            here"); only hybrid-mode worlds reached via T7/T8
                            (or w0, per DN_014 §4) populate this.
      - embargo_states    : per-world Embargo activity ("active"|"lifted"),
                            DN_014 — same rationale as permit_states.
      - delegation_states : per-world Delegation activity
                            ("active"|"revoked"), AM-81 — same rationale
                            as permit_states/embargo_states. Only
                            revocable, direct-burden (`transfers_burden`)
                            Delegations are tracked; `transfers_token_group`
                            Delegations never appear here (out of scope).
      - holder_overrides  : per-world Burden holder reassignment via a
                            Rule T9 (Transfer) edge, AM-82 — a SEPARATE
                            field from delegation_states, deliberately
                            not merged into it: T9 models a live Action's
                            `transfer` DeonticEffect (§6.4.7/§7.8.7), a
                            distinct mechanism from delegation revocation
                            (AM-81) that happens to need the same shape
                            (obligation_id -> current holder actor name).
                            Only Burden-kind tokens ever appear here —
                            Permit/Embargo transfers are out of scope for
                            T9 (their per-world state tracks activity,
                            not holder identity).
      - activation_steps  : per-world record of the step at which an
                            obligation became PENDING after w0, AM-99a.
                            Rule T2 counts an obligation's deadline from
                            this step rather than from step 0. The live
                            engine's counterpart is
                            TokenInstance.activated_at_tick (AM-100), so both
                            layers count an event-triggered obligation from
                            activation. C1 records no step here and the
                            engine stamps nothing on claim: both count a
                            claimed obligation from grant, deliberately
                            (AM-100).
                            In the static builder, obligations PENDING at
                            w0 are not recorded (implicit activation step
                            0); it is populated by event firings (Rules
                            T5, T6 and T11; the T1 P6a cascade until
                            AM-113). The hybrid builder seeds every
                            obligation PENDING at w0 with its engine
                            activation tick (activated_at_tick, else
                            granted_at_tick — AM-99b), in the same
                            absolute-tick unit as its w.step.
      - step              : discrete time step (0 = initial)

    Frozen so that worlds are hashable and can appear in sets/dict keys.
    The tuple representation makes equality and hashing unambiguous.
    """
    obligation_states: _ObligStates   # frozenset of (obligation_id, ObligationState)
    actor_states: _ActorStates        # frozenset of (actor_name, ActorStatus)
    occurred_actions: _ActionOccurrences  # frozenset of action names
    permit_states: _PermitStates = frozenset()   # frozenset of (permit_name, "active"|"superseded")
    embargo_states: _EmbargoStates = frozenset() # frozenset of (embargo_name, "active"|"lifted")
    delegation_states: _DelegationStates = frozenset()  # frozenset of (delegation_name, "active"|"revoked")
    holder_overrides: _HolderOverrides = frozenset()  # frozenset of (obligation_id, holder_actor_name)
    activation_steps: _ActivationSteps = frozenset()  # frozenset of (obligation_id, activation step), AM-99a
    step: int = 0

    # ── Convenience accessors ─────────────────────────────────────────────────

    def get_obligation(self, obligation_id: str) -> ObligationState:
        """Return the state of a named obligation in this world."""
        for oid, state in self.obligation_states:
            if oid == obligation_id:
                return state
        raise KeyError(f"Obligation '{obligation_id}' not tracked in this model")

    def get_actor(self, actor_name: str) -> ActorStatus:
        """Return the status of a named actor in this world."""
        for name, status in self.actor_states:
            if name == actor_name:
                return status
        raise KeyError(f"Actor '{actor_name}' not tracked in this model")

    def obligation_dict(self) -> Dict[str, ObligationState]:
        return dict(self.obligation_states)

    def actor_dict(self) -> Dict[str, ActorStatus]:
        return dict(self.actor_states)

    def get_permit(self, permit_name: str) -> str:
        """Return the state of a named permit in this world."""
        for name, state in self.permit_states:
            if name == permit_name:
                return state
        raise KeyError(f"Permit '{permit_name}' not tracked in this world")

    def get_embargo(self, embargo_name: str) -> str:
        """Return the state of a named embargo in this world."""
        for name, state in self.embargo_states:
            if name == embargo_name:
                return state
        raise KeyError(f"Embargo '{embargo_name}' not tracked in this world")

    def permit_dict(self) -> Dict[str, str]:
        return dict(self.permit_states)

    def embargo_dict(self) -> Dict[str, str]:
        return dict(self.embargo_states)

    def get_delegation(self, delegation_name: str) -> str:
        """Return the state of a named delegation in this world."""
        for name, state in self.delegation_states:
            if name == delegation_name:
                return state
        raise KeyError(f"Delegation '{delegation_name}' not tracked in this world")

    def delegation_dict(self) -> Dict[str, str]:
        return dict(self.delegation_states)

    def get_holder_override(self, obligation_id: str) -> str:
        """Return the transferred-to holder for obligation_id in this world."""
        for oid, holder in self.holder_overrides:
            if oid == obligation_id:
                return holder
        raise KeyError(f"Obligation '{obligation_id}' has no holder override in this world")

    def holder_override_dict(self) -> Dict[str, str]:
        return dict(self.holder_overrides)

    def has_occurred(self, action_name: str) -> bool:
        """True iff action_name has occurred by this world (T5)."""
        return action_name in self.occurred_actions

    def all_discharged(self) -> bool:
        """True iff every obligation in this world is DISCHARGED or SUPERSEDED.

        SUPERSEDED obligations had their purpose fulfilled by a group sibling,
        so they count as resolved for the all_discharged test.
        """
        return all(
            s in (ObligationState.DISCHARGED, ObligationState.SUPERSEDED)
            for _, s in self.obligation_states
        )

    def any_violated(self) -> bool:
        """True iff any obligation in this world is VIOLATED."""
        return any(s == ObligationState.VIOLATED for _, s in self.obligation_states)

    def __repr__(self) -> str:
        obl = ", ".join(f"{k}={v.name}" for k, v in sorted(self.obligation_states))
        return f"World(step={self.step}, [{obl}])"

    def sort_key(self) -> Tuple:
        """AM-107: a total order over worlds that does not depend on hash
        order (PYTHONHASHSEED), for deterministic tie-breaking. Covers every
        field; __repr__ shows only step and obligation states."""
        return (
            self.step,
            tuple(sorted((k, v.name) for k, v in self.obligation_states)),
            tuple(sorted((k, v.name) for k, v in self.actor_states)),
            tuple(sorted(self.occurred_actions)),
            tuple(sorted(self.permit_states)),
            tuple(sorted(self.embargo_states)),
            tuple(sorted(self.delegation_states)),
            tuple(sorted(self.holder_overrides)),
            tuple(sorted(self.activation_steps)),
        )


def _make_world(
    obligation_states: Dict[str, ObligationState],
    actor_states: Dict[str, ActorStatus],
    occurred_actions: FrozenSet[str],
    permit_states: _PermitStates = frozenset(),
    embargo_states: _EmbargoStates = frozenset(),
    delegation_states: _DelegationStates = frozenset(),
    holder_overrides: _HolderOverrides = frozenset(),
    activation_steps: _ActivationSteps = frozenset(),
    step: int = 0,
) -> World:
    """Convenience constructor from plain dicts (+ frozensets of action names
    and permit/embargo/delegation/holder-override (name, state) pairs —
    DN_014, AM-81, AM-82).

    permit_states/embargo_states/delegation_states/holder_overrides accept
    either a plain dict (as built at w0, DN_014 §4) or an already-frozen
    set of (name, state) pairs (as threaded through unchanged from a
    parent world in the BFS loop) — normalized via dict(...) first so
    frozenset(...) always yields pairs, never bare keys (frozenset() on a
    dict alone iterates its keys, silently dropping state).
    """
    return World(
        obligation_states=frozenset(obligation_states.items()),
        actor_states=frozenset(actor_states.items()),
        occurred_actions=frozenset(occurred_actions),
        permit_states=frozenset(dict(permit_states).items()),
        embargo_states=frozenset(dict(embargo_states).items()),
        delegation_states=frozenset(dict(delegation_states).items()),
        holder_overrides=frozenset(dict(holder_overrides).items()),
        activation_steps=frozenset(dict(activation_steps).items()),
        step=step,
    )


# ── Obligation descriptor ─────────────────────────────────────────────────────
# ObligationDescriptor itself is defined in el_engine.py now (relocated
# 2026-08-20, imported above) — PermitDescriptor below is its Permit-side
# analogue and stays here; there was never a circular-import constraint on it.

@dataclass
class PermitDescriptor:
    """
    Metadata about one Permit token extracted from the DSL-EL spec, analogous
    to ObligationDescriptor but for a standing grant rather than an obligation.

    Used by Rule T5 (Exercise) to generate action-occurrence edges. Unlike
    ObligationDescriptor, a Permit has no deadline, chain, or discharge_mode —
    it is not delegated along an accountability chain in the same sense as a
    burden (§7.10.1); it is granted directly via HoldsToken or Authorization
    (§6.6.4) and remains ACTIVE, standing, until revoked.
    """
    permit_id: str             # permit token name
    holder: str                # actor currently holding the permit
    for_action: Optional[str] = None
    # Name of the Action this permit governs. Tier 1 only for now: the
    # explicit for_action attribute on the DeonticToken. No structural
    # (requires_permit / ConditionalAction) fallback yet — every Permit in
    # every current scenario declares for_action directly, so the Tier-2
    # search mirroring _find_action_for_burden()/_find_action_for_permit()
    # is deferred until a real scenario needs it. May be None if the token
    # omits for_action; T5 must skip such descriptors (nothing to occur).


def _extract_permit_structure(model: Any) -> Dict[str, PermitDescriptor]:
    """
    Structural extraction only for Permit tokens: permit_id, holder,
    for_action. No state filtering — callers apply their own state source
    (spec-static for pre-exec, live-runtime for hybrid). Mirrors
    _build_obligation_descriptors()'s existing purity for Burdens.

    Holder resolution, in priority order (first match wins):
      1. HoldsToken — some EnterpriseObject.holds_tokens names this permit.
         V-09 already enforces at most one such holder per token.
      2. Authorization.to_agent — some Authorization grants this permit
         directly to a named EnterpriseObject.

    Authorization.to_role is deliberately NOT resolved here: doing so would
    require statically inferring which EnterpriseObject(s) fill a given
    Role, which no existing Layer 4 code path performs (el_engine.py's
    equivalent runtime resolution over state.actors has no static
    counterpart here). A permit granted only via to_role is skipped —
    consistent with find_governing_element_via_authorization's documented
    "degrades gracefully, never raises" convention for unresolvable cases.

    A Permit whose holder cannot be resolved by either path is omitted
    entirely (no descriptor built), mirroring how _build_obligation_descriptors
    skips Commitments with an unresolved actor or burden.
    """
    permits: Dict[str, Any] = {
        t.name: t
        for t in _collect(model, "DeonticToken")
        if getattr(t, "kind", None) == "permit"
    }

    # Tier: HoldsToken — EnterpriseObject.holds_tokens (first match wins).
    holder_by_permit: Dict[str, str] = {}
    for obj in _collect(model, "EnterpriseObject"):
        for tok in getattr(obj, "holds_tokens", []):
            tok_name = _obj_name(tok)
            if tok_name in permits and tok_name not in holder_by_permit:
                holder_by_permit[tok_name] = obj.name

    # Tier: Authorization.to_agent (first match wins; only fills gaps left
    # by HoldsToken above).
    for auth in _collect(model, "Authorization"):
        permit_name = _obj_name(getattr(auth, "permit", None))
        to_agent = _obj_name(getattr(auth, "authorized_agent", None))
        if permit_name in permits and to_agent and permit_name not in holder_by_permit:
            holder_by_permit[permit_name] = to_agent

    descriptors: Dict[str, PermitDescriptor] = {}
    for permit_name, permit_tok in permits.items():
        holder = holder_by_permit.get(permit_name)
        if not holder:
            continue
        descriptors[permit_name] = PermitDescriptor(
            permit_id=permit_name,
            holder=holder,
            for_action=getattr(permit_tok, "for_action", None) or None,
        )

    return descriptors


def _build_permit_descriptors(model: Any) -> Dict[str, PermitDescriptor]:
    """
    Pre-exec: structure + spec-static state filter (§7.8.7 active|pending).
    Thin wrapper over _extract_permit_structure() for backward
    compatibility with existing callers/tests.
    """
    structural = _extract_permit_structure(model)
    active_permit_names = {
        t.name
        for t in _collect(model, "DeonticToken")
        if getattr(t, "kind", None) == "permit" and getattr(t, "state", None) == "active"
    }
    # §7.8.7: state active|pending. A pending (masked/suspended) Permit
    # confers no standing grant yet — T5 must not generate occurrence
    # edges for it. Filtered here at extraction time rather than in T5
    # itself, consistent with this function's "which grants are usable"
    # framing.
    return {
        name: desc for name, desc in structural.items()
        if name in active_permit_names
    }


def _build_embargo_inhibition_index(model: Any) -> Dict[str, List[str]]:
    """
    Map action_name -> [embargo_token_name, ...] for every embargo that
    covers the action. AM-102: built from el_engine._embargo_coverage(), the
    rule the engine's Step 5 uses too — the Actions naming the embargo via
    `inhibited_by_embargo` (§6.4.6: the Action declares what inhibits it),
    else the embargo's for_action. General embargoes (no for_action, named
    by no Action) cover every action and are listed separately by
    _build_general_embargoes().

    Before AM-102 this read only the Action-level `inhibited_by_embargo`
    linkage, so an embargo named by no Action blocked nothing here while
    the engine blocked its for_action. It also walked
    `action.conditional_actions`, a Role field that is never set on an
    Action, so that loop never ran (see the CONCEPTS_INDEX finding on
    ConditionalAction); the ConditionalAction path stays out of both layers.
    The DeonticToken-level `inhibited_by_embargo` STRING field is still
    unread. State-free, built once before the BFS.
    """
    index: Dict[str, List[str]] = {}
    for name, covered in _embargo_coverage(model).items():
        for action_name in sorted(covered or ()):
            index.setdefault(action_name, []).append(name)
    return index


def _build_general_embargoes(model: Any) -> List[str]:
    """AM-102: embargoes that cover every action of their holder (no
    for_action, named by no Action) — el_engine._embargo_coverage()'s None
    case. Consulted for every action alongside _build_embargo_inhibition_index()."""
    return sorted(n for n, covered in _embargo_coverage(model).items() if covered is None)


def _build_permit_requirement_index(model: Any) -> Dict[str, List[str]]:
    """
    Map action_name -> [required_permit_name, ...] via the
    'requires_permit' linkage on that Action (§6.4.6 conditional action).
    Built the same way as _build_embargo_inhibition_index: walks every
    action in every Community/Domain/Federation unconditionally, keyed
    by action.name. State-free (deontic_requirements is set once at
    parse time), reused as-is across all worlds in the BFS — same
    rationale as every other index built once before the loop.

    Deliberately returns a LIST per action, not a single name: the
    grammar permits more than one requires_permit clause on an Action
    (ActionBodyItem is a *=-collected alternation with no cap), so an
    action may require several permits. T5 and T6 must check all: every
    listed permit active and held by the actor, not just one.
    """
    index: Dict[str, List[str]] = {}
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            for action in getattr(role, "actions", []):
                names: List[str] = [
                    _obj_name(getattr(req, "token", None))
                    for req in getattr(action, "deontic_requirements", [])
                    if getattr(req, "kind", None) == "requires_permit"
                    and _obj_name(getattr(req, "token", None))
                ]
                if names:
                    index[action.name] = names
    return index


def _extract_embargo_holder(model: Any) -> Dict[str, str]:
    """
    Structural extraction only for Embargo tokens: embargo_name -> holder.
    No state read — callers apply their own state source (spec-static for
    pre-exec, live-runtime for hybrid). Mirrors _extract_permit_structure()'s
    purity.

    Single tier: HoldsToken only (EnterpriseObject.holds_tokens) — the same
    single mechanism el_reasoner.can_perform uses for its held_token_names
    set (el_reasoner.py:367-371). No Authorization-based tier here, unlike
    Permit: Authorization.on_revocation_embargo names an embargo ACTIVATED
    on revocation, a different relationship, not a holder grant — it does
    not establish who holds the embargo day-to-day.

    An Embargo whose holder cannot be resolved is omitted entirely, same
    convention as _extract_permit_structure().
    """
    embargoes: Dict[str, Any] = {
        t.name: t
        for t in _collect(model, "DeonticToken")
        if getattr(t, "kind", None) == "embargo"
    }
    holder_by_embargo: Dict[str, str] = {}
    for obj in _collect(model, "EnterpriseObject"):
        for tok in getattr(obj, "holds_tokens", []):
            tok_name = _obj_name(tok)
            if tok_name in embargoes and tok_name not in holder_by_embargo:
                holder_by_embargo[tok_name] = obj.name

    return holder_by_embargo


def _build_embargo_holder_index(model: Any) -> Dict[str, Tuple[Optional[str], Optional[str]]]:
    """
    Map embargo_token_name -> (state, holder) for every Embargo-kind
    DeonticToken.

    Pre-exec: structure + spec-static state read. Thin wrapper over
    _extract_embargo_holder() for backward compatibility with existing
    callers/tests (T5's pre-exec Embargo guard).
    """
    embargoes: Dict[str, Any] = {
        t.name: t
        for t in _collect(model, "DeonticToken")
        if getattr(t, "kind", None) == "embargo"
    }
    holder_by_embargo = _extract_embargo_holder(model)

    return {
        name: (getattr(tok, "state", None), holder_by_embargo.get(name))
        for name, tok in embargoes.items()
    }


# AM-99a part 3 — bounded response property: operator label and the two
# statuses that are never reported as satisfied.
RESPONSE_OPERATOR            = "AG(pending→AF)"
NOT_TRIGGERED_WITHIN_HORIZON = "not triggered within horizon"
NOT_RESOLVED_WITHIN_HORIZON  = "not resolved within horizon"


# ══════════════════════════════════════════════════════════════════════════════
# §C.2  —  The Kripke model
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class KripkeModel:
    """
    A finite Kripke model M = (W, R, V, w₀) where:
      W  — set of worlds (all reachable from w₀ within horizon H)
      R  — reachability relation  (dict: world → set of successor worlds)
      V  — valuation function     (world → set of true propositions)
      w₀ — initial world

    §C.2(b): "a reachability relation R on the members of W, which is a binary
    relation indicating whether one world can be reached from (i.e., evolve
    into) another."

    §C.2(c): "a satisfaction relation between the members of W and a formula
    expressing the intended behaviour."

    We also carry:
      obligation_descriptors — metadata indexed by obligation_id
      horizon                — maximum step depth used during construction,
                               counted from initial.step (0 in the static
                               builder; the runtime's tick in hybrid mode,
                               AM-99b)
      labels                 — transition labels (world, world) → action description
    """
    initial: World
    worlds: Set[World]
    edges: Dict[World, Set[World]]                  # R
    propositions: Dict[World, Set[str]]             # V (valuation)
    labels: Dict[Tuple[World, World], str]          # edge labels (for explanation)
    obligation_descriptors: Dict[str, ObligationDescriptor]
    horizon: int
    group_index: Dict[str, List[str]] = field(default_factory=dict)
    # group_index: {group_name: [obligation_id, ...]} built from TokenGroup
    # declarations.  Used by T1 (P6) to find siblings for SUPERSEDED
    # transitions, and by _build_propositions (P5) for objective_satisfied
    # propositions.  Empty dict is safe for all existing callers.
    satisfaction_conditions: Dict[str, Tuple[str, List[str]]] = field(default_factory=dict)
    # satisfaction_conditions: {community_name: (operator, [member_ids])}
    # built from Community/Federation Objective.satisfaction clauses (AM-27).
    # operator is 'all_discharged' or 'any_discharged'.
    # Used by _build_propositions to emit objective_satisfied:<community>.
    violation_activation: Dict[str, Tuple[str, ...]] = field(default_factory=dict)
    # AM-105: {created_burden: (violated_burden, ...)} from
    # _build_violation_activation_index(). A created burden starts WAITING
    # and T2's violation of any listed burden activates it; check_obligation()
    # then gives it the bounded response verdict, as for triggered_by.
    # Kept off ObligationDescriptor so descriptors stay unchanged.
    enforceable_deadlines: Optional[FrozenSet[str]] = None
    # AM-108: burdens whose deadline has an elapsed-time magnitude
    # (_build_enforceable_deadlines()); only these can be violated by T2's
    # clock. None (a hand-built model) means every obligation's deadline is
    # enforceable, the pre-AM-108 behaviour.
    deadline_scale: int = 1
    # AM-110: the deadline scale factor k this model was built with. Every
    # enforceable deadline_steps is ceil(d / k) of its unscaled d, so one
    # step stands for k unscaled steps (coarser tick granularity). 1 means
    # unscaled. Stated per build, never derived (suggest_deadline_scale()
    # only proposes a value).
    unscaled_deadlines: Dict[str, int] = field(default_factory=dict)
    # AM-110: {obligation_id: d} — the unscaled deadline_steps of every
    # enforceable deadline, for the T2 label and the summary.

    # ── Satisfaction relation ──────────────────────────────────────────────────

    def satisfies(self, world: World, proposition: str) -> bool:
        """
        §C.2(c): world ⊨ proposition iff proposition ∈ V(world).

        Named propositions we use:
          "discharged:<obligation_id>"  — obligation is DISCHARGED in this world
          "pending:<obligation_id>"     — obligation is PENDING
          "violated:<obligation_id>"    — obligation is VIOLATED
          "active:<actor_name>"         — actor is ACTIVE
          "all_discharged"              — all obligations are DISCHARGED
          "any_violated"                — at least one obligation is VIOLATED
        """
        return proposition in self.propositions.get(world, set())

    # ── Reachability ──────────────────────────────────────────────────────────

    def successors(self, world: World) -> Set[World]:
        """Direct successors of world under R."""
        return self.edges.get(world, set())

    def ordered_successors(self, world: World) -> List[World]:
        """AM-107: successors sorted by edge label, then World.sort_key().
        Anything that picks one successor among equals (ranking ties,
        shortest paths, counterexamples) iterates this, not the set, so the
        choice does not depend on hash order and replays identically."""
        return sorted(
            self.successors(world),
            key=lambda s: (self.labels.get((world, s), ""), s.sort_key()),
        )

    def reachable(self, world: World) -> Set[World]:
        """
        All worlds reachable from world under R* (reflexive-transitive closure).
        BFS over the finite graph.
        """
        visited: Set[World] = set()
        queue: deque[World] = deque([world])
        while queue:
            w = queue.popleft()
            if w in visited:
                continue
            visited.add(w)
            for succ in self.successors(w):
                if succ not in visited:
                    queue.append(succ)
        return visited

    # ── Modal operators ────────────────────────────────────────────────────────

    def AF(self, world: World, proposition: str) -> bool:
        """
        AF φ  — inevitably φ.

        §C.2: "behaviour obliged to occur: for all worlds reachable from the
        given world, the behaviour will be observed eventually."

        Implementation: DFS/BFS over the reachability graph. AF φ holds at w
        iff every maximal path from w eventually visits a world satisfying φ.

        We handle cycles (lasso paths) by detecting worlds already on the
        current DFS stack — if a cycle exists that never reaches φ, AF φ
        is FALSE (there is a path that never discharges the obligation).
        """
        return self._AF(world, proposition, visited=set(), on_stack=set())

    def _AF(
        self,
        w: World,
        prop: str,
        visited: Set[World],
        on_stack: Set[World],
    ) -> bool:
        # Base case: w satisfies φ
        if self.satisfies(w, prop):
            return True

        # Cycle detected on DFS stack and φ not satisfied → obligation can be
        # deferred forever on this path → AF φ is FALSE
        if w in on_stack:
            return False

        # No successors (maximal path ends here without satisfying φ) → FALSE
        succs = self.successors(w)
        if not succs:
            return False

        on_stack.add(w)

        # AF φ holds at w iff it holds at ALL successors
        result = all(
            self._AF(s, prop, visited, on_stack)
            for s in succs
        )

        on_stack.discard(w)
        return result

    def EF(self, world: World, proposition: str) -> bool:
        """
        EF φ  — possibly φ.

        §C.2: "behaviours observed in some reachable worlds are said to be
        permitted."

        Implementation: BFS — does any reachable world satisfy φ?
        """
        for w in self.reachable(world):
            if self.satisfies(w, proposition):
                return True
        return False

    def AG(self, world: World, proposition: str) -> bool:
        """
        AG φ  — always φ.

        φ must hold in every world reachable from world (including world itself).
        Used for invariant checking.
        """
        return all(
            self.satisfies(w, proposition)
            for w in self.reachable(world)
        )

    # ── Horizon-honest AF (AM-107) ────────────────────────────────────────────

    def _AF_bounded(
        self, start: World, prop: str, failed_prop: str, horizon_passes: bool,
        memo: Optional[Dict[World, bool]] = None,
    ) -> bool:
        """
        AM-107: AF prop from start over the bounded model, with the horizon
        made explicit. A world satisfying prop succeeds; one satisfying
        failed_prop (the obligation VIOLATED — it can never be discharged
        afterwards) fails, as do a dead end and a cycle that avoid prop. A
        world at the horizon step (initial.step + horizon) that satisfies
        neither is where the path was cut off: it counts as a pass when
        horizon_passes, else as a failure. Such a world is not expanded:
        whatever edges it has (e.g. a discharge with no tick left) would
        otherwise make discharge look forced only because time stopped.
        `memo` may be shared across start worlds for the same prop and
        reading (a result is a property of the world, including a False
        reached through a cycle: that cycle avoids prop from any root).
        """
        limit = self.initial.step + self.horizon
        if memo is None:
            memo = {}

        def go(w: World, on_stack: Set[World]) -> bool:
            if self.satisfies(w, prop):
                return True
            if self.satisfies(w, failed_prop):
                return False
            if w.step >= limit:
                return horizon_passes
            if w in on_stack:
                return False
            if w in memo:
                return memo[w]
            succs = self.successors(w)
            if not succs:
                return False
            on_stack.add(w)
            result = all(go(x, on_stack) for x in succs)
            on_stack.discard(w)
            memo[w] = result
            return result

        return go(start, set())

    def _AF3(
        self, start: World, obligation_id: str,
        memos: Optional[Tuple[Dict[World, bool], Dict[World, bool]]] = None,
    ) -> Tuple[bool, Optional[str]]:
        """
        AM-107: three-valued AF discharged:O from start, as (satisfied,
        status). Holds — AF holds even with horizon-cut paths counted as
        failures: (True, None). Fails — AF fails even with them counted as
        passes, so a genuine counterexample exists (O violated, a dead end
        below the horizon, or a cycle): (False, None). Otherwise the answer
        depends on what happens after the horizon: (False,
        NOT_RESOLVED_WITHIN_HORIZON).
        """
        prop, failed = f"discharged:{obligation_id}", f"violated:{obligation_id}"
        pessimistic, optimistic = memos if memos is not None else ({}, {})
        if self._AF_bounded(start, prop, failed, False, pessimistic):
            return True, None
        if not self._AF_bounded(start, prop, failed, True, optimistic):
            return False, None
        return False, NOT_RESOLVED_WITHIN_HORIZON

    # ── High-level obligation / permission checks ─────────────────────────────

    def check_obligation(self, obligation_id: str) -> "ObligationVerdict":
        """
        §C.2 OBLIGATION:
          An obligation O is satisfied iff for ALL paths from the initial world,
          obligation_id is eventually DISCHARGED.

        AM-99a part 3: for an obligation with triggered_by, AF from w0 is
        the wrong question: the trigger may never fire. The verdict is
        instead the bounded response property (see check_response()), in
        models from both builders — AM-99b removed the temporary flag that
        limited this to the static builder, once hybrid mode mirrored the
        engine's event model. AM-105: the same for a burden that a
        ViolationResponse creates (self.violation_activation) — it exists
        only after the violation.

        AM-107: AF is three-valued (_AF3()): holds, fails with a
        counterexample, or "not resolved within horizon" (status set,
        satisfied False, no counterexample) when AF holds only if paths cut
        off at the horizon are assumed to discharge later. Before AM-107 a
        horizon-step world was expanded like any other, so an eventual
        obligation whose deadline lies beyond the horizon could be reported
        AF true only because no tick was left.

        Returns an ObligationVerdict with full explanation.
        """
        desc = self.obligation_descriptors.get(obligation_id)
        if desc is not None and (desc.triggered_by
                                 or obligation_id in self.violation_activation):
            return self.check_response(obligation_id)

        prop = f"discharged:{obligation_id}"
        satisfied, status = self._AF3(self.initial, obligation_id)  # AM-107
        counterexample = None if (satisfied or status) else self._find_AF_counterexample(
            self.initial, prop
        )

        return ObligationVerdict(
            obligation_id=obligation_id,
            obligation_text=desc.obligation_text if desc else obligation_id,
            modal_operator="AF",
            satisfied=satisfied,
            worlds_checked=len(self.worlds),
            counterexample_path=counterexample,
            holder=desc.holder if desc else "unknown",
            chain=desc.chain if desc else [],
            status=status,
            deadline_scale=self.deadline_scale,
        )

    def check_response(self, obligation_id: str) -> "ObligationVerdict":
        """
        AM-99a part 3 — bounded response property ("within horizon"):
          AG(pending:O → AF discharged:O), evaluated from every world
          before the horizon step in which O is PENDING.

        Worlds at step == horizon are excluded from the antecedent: only
        tick enqueues them for expansion, so a world any other rule
        creates there is an artificial dead end (see the horizon-enqueue
        asymmetry open finding in docs/CONCEPTS_INDEX.md).

        Two outcomes are never reported as satisfied:
          - "not triggered within horizon": O is PENDING in no reachable
            world (it stays WAITING, or is superseded first);
          - "not resolved within horizon": O becomes PENDING only in
            horizon-step worlds, so no in-horizon world can check it; or
            (AM-107) AF from some pending world is itself not resolved
            within the horizon (_AF3()) and none fails outright.
        """
        desc = self.obligation_descriptors.get(obligation_id)
        pending_prop = f"pending:{obligation_id}"
        prop = f"discharged:{obligation_id}"

        pending = [w for w in self.worlds if self.satisfies(w, pending_prop)]
        horizon_step = self.initial.step + self.horizon  # AM-99b: hybrid w0.step = tick
        in_horizon = sorted(
            (w for w in pending if w.step < horizon_step),
            key=lambda w: w.sort_key(),  # AM-107: repr() is not a total order
        )

        status: Optional[str] = None
        counterexample = None
        if not pending:
            satisfied, status = False, NOT_TRIGGERED_WITHIN_HORIZON
        elif not in_horizon:
            satisfied, status = False, NOT_RESOLVED_WITHIN_HORIZON
        else:
            # AM-107: three-valued per pending world. A genuine failure from
            # any of them fails the property; otherwise, if some pending
            # world's answer depends on what happens after the horizon, it
            # is not resolved within the horizon.
            memos: Tuple[Dict[World, bool], Dict[World, bool]] = ({}, {})
            verdicts = [(w, self._AF3(w, obligation_id, memos)) for w in in_horizon]
            failing = next(
                (w for w, (ok, st) in verdicts if not ok and st is None), None
            )
            if failing is None and any(st is not None for _, (_, st) in verdicts):
                status = NOT_RESOLVED_WITHIN_HORIZON
            satisfied = failing is None and status is None
            if failing is not None:
                counterexample = (
                    (self._path_to(failing) or [])
                    + (self._find_AF_counterexample(failing, prop) or [])
                )

        return ObligationVerdict(
            obligation_id=obligation_id,
            obligation_text=desc.obligation_text if desc else obligation_id,
            modal_operator=RESPONSE_OPERATOR,
            satisfied=satisfied,
            worlds_checked=len(self.worlds),
            counterexample_path=counterexample,
            holder=desc.holder if desc else "unknown",
            chain=desc.chain if desc else [],
            status=status,
            deadline_scale=self.deadline_scale,
        )

    def _path_to(self, target: World) -> Optional[List[Tuple[World, str]]]:
        """Shortest (BFS) path from the initial world to target, as
        (world, label) pairs, excluding target itself. None if unreachable."""
        parent: Dict[World, Tuple[World, str]] = {}
        queue: deque[World] = deque([self.initial])
        visited: Set[World] = {self.initial}
        while queue:
            w = queue.popleft()
            if w == target:
                path: List[Tuple[World, str]] = []
                while w in parent:
                    prev, label = parent[w]
                    path.append((prev, label))
                    w = prev
                path.reverse()
                return path
            for s in self.ordered_successors(w):  # AM-107: deterministic
                if s not in visited:
                    visited.add(s)
                    parent[s] = (w, self.labels.get((w, s), "→"))
                    queue.append(s)
        return None

    def check_permission(self, obligation_id: str) -> "ObligationVerdict":
        """
        §C.2 PERMISSION:
          A permission P is satisfied iff SOME path from the initial world
          eventually discharges it.

        Equivalently: permitted ↔ not obliged-not-to-occur.
        """
        prop = f"discharged:{obligation_id}"
        satisfied = self.EF(self.initial, prop)
        witness = None
        if satisfied:
            witness = self._find_EF_witness(self.initial, prop)

        desc = self.obligation_descriptors.get(obligation_id)
        return ObligationVerdict(
            obligation_id=obligation_id,
            obligation_text=desc.obligation_text if desc else obligation_id,
            modal_operator="EF",
            satisfied=satisfied,
            worlds_checked=len(self.worlds),
            counterexample_path=None,
            witness_path=witness,
            holder=desc.holder if desc else "unknown",
            chain=desc.chain if desc else [],
            deadline_scale=self.deadline_scale,
        )

    # ── §C.3 / §C.4  —  Utility ───────────────────────────────────────────────

    def utility(self, world: World) -> float:
        """
        §C.3: utility function u: W → ℝ  (weighted by obligation priority, AM-15)

        Assigns a numeric preference value to a world based on the deontic
        states of its obligations, weighted by the modeller-specified priority
        of each obligation.

        The weighting is the key addition over a naive binary satisfaction
        relation. §C.3 motivates this by noting that when an objective cannot
        be fully satisfied, the utility function must guide the system toward
        the best partial approximation — which requires knowing which
        obligations matter most.

        Per-obligation outcome scores:
          DISCHARGED  → +1.0   (goal achieved)
          PENDING     → +0.3   (progress still possible)
          EXPIRED     →  0.0   (neutral — context removed)
          VIOLATED    → -1.0   (obligation breached — worst outcome)

        Priority weights (from AM-15 PriorityLevel, default normal=0.5):
          critical=1.0, high=0.75, normal=0.5, low=0.25

        Weighted utility = Σ(score_i × weight_i) / Σ(weight_i)

        Result is normalised to [-1, +1]. A world where all obligations are
        discharged scores +1.0 regardless of priority; priority only matters
        when obligations have mixed outcomes.

        Example — two obligations, one critical, one low:
          consent=DISCHARGED (w=1.0), reporting=VIOLATED (w=0.25):
            utility = (1.0×1.0 + -1.0×0.25) / (1.0+0.25) = 0.75/1.25 = +0.60
          consent=VIOLATED (w=1.0), reporting=DISCHARGED (w=0.25):
            utility = (-1.0×1.0 + 1.0×0.25) / (1.0+0.25) = -0.75/1.25 = -0.60
        """
        outcome_scores = {
            ObligationState.DISCHARGED: +1.0,
            ObligationState.PENDING:    +0.3,
            ObligationState.EXPIRED:     0.0,
            ObligationState.VIOLATED:   -1.0,
        }
        obl_dict = dict(world.obligation_states)
        # Exclude SUPERSEDED and WAITING obligations from both numerator and
        # denominator. SUPERSEDED: purpose fulfilled by a group sibling.
        # WAITING: trigger not yet fired; obligation not yet in play.
        # CLAIMABLE: offered to a pool, accept not yet made —
        # not yet in play, excluded like WAITING. LAPSED: a peer
        # claimed first — non-completion is not a failure, excluded like
        # SUPERSEDED. (Both AM-61 — see DN_003.)
        _excluded = (ObligationState.SUPERSEDED, ObligationState.WAITING,
                     ObligationState.CLAIMABLE, ObligationState.LAPSED)
        active_items = [
            (oid, desc)
            for oid, desc in self.obligation_descriptors.items()
            if obl_dict.get(oid) not in _excluded
        ]
        total_weight = sum(desc.priority_weight for _, desc in active_items)
        if total_weight == 0:
            return 0.0
        weighted_sum = sum(
            outcome_scores.get(obl_dict.get(oid, ObligationState.PENDING), 0.0)
            * desc.priority_weight
            for oid, desc in active_items
        )
        return weighted_sum / total_weight

    def utility_for_objective(self, community_name: str, world: World) -> float:
        """
        Level 2 — Kripke + scoped utility (coordination_design_note_v3.md §12.2).

        Scores a world using only the members of `community_name`'s satisfaction
        TokenGroup, rather than all tracked obligations globally. Differentiates
        within the space of "objective satisfied" worlds — a world where the
        high-priority burden is DISCHARGED and the low-priority one is PENDING
        scores differently than the reverse.

        SUPERSEDED members are excluded entirely (consistent with all_discharged
        treating SUPERSEDED as a pass — see §5.1 of the design note). WAITING
        members score 0.0 (neutral — trigger not yet fired, distinct from
        PENDING's +0.3).

        Returns 0.0 if community_name has no entry in satisfaction_conditions,
        or if the referenced group has no members (defensive — should not happen
        for a validly-built model). Returns +1.0 if every trackable member is
        SUPERSEDED (objective achieved via group sibling discharge — the
        maximally-good outcome for an any_discharged group).
        """
        outcome_scores = {
            ObligationState.DISCHARGED: +1.0,
            ObligationState.PENDING:    +0.3,
            ObligationState.WAITING:     0.0,
            ObligationState.CLAIMABLE:   0.0,   # AM-61: offered, accept not yet made — neutral like WAITING
            ObligationState.EXPIRED:     0.0,
            ObligationState.VIOLATED:   -1.0,
            # SUPERSEDED and LAPSED intentionally absent — handled by exclusion below
        }

        cond = self.satisfaction_conditions.get(community_name)
        if cond is None:
            return 0.0
        _operator, member_ids = cond  # (operator, [obligation_id, ...])
        if not member_ids:
            return 0.0

        obl_dict = world.obligation_dict()
        total_weight = 0.0
        weighted_sum = 0.0
        any_superseded = False

        for oid in member_ids:
            state = obl_dict.get(oid)
            if state is None:
                continue  # obligation not tracked in this world — skip
            if state == ObligationState.SUPERSEDED:
                any_superseded = True
                continue  # excluded from scoring and denominator
            if state == ObligationState.LAPSED:
                # AM-61: peer claimed first — non-completion
                # is not a failure. Excluded like SUPERSEDED, but does NOT
                # set any_superseded (a lapse is not an objective achievement;
                # the claiming peer's own burden carries that).
                continue
            desc = self.obligation_descriptors.get(oid)
            weight = desc.priority_weight if desc else 0.5
            weighted_sum += outcome_scores.get(state, 0.0) * weight
            total_weight += weight

        if total_weight == 0.0:
            # Every trackable member was SUPERSEDED (objective achieved via
            # group sibling discharge) — return +1.0. If no member was
            # trackable at all (data gap), return 0.0.
            return 1.0 if any_superseded else 0.0

        return weighted_sum / total_weight

    def ranked_reachable(
        self,
        world: World,
        descending: bool = True,
    ) -> List[Tuple[World, float]]:
        """
        §C.4: rank all worlds reachable from world by utility, highest first.

        Returns list of (World, utility_score) pairs, sorted by utility.
        This supports the 'use utility to prioritise possible behaviours'
        requirement from §C.4.
        """
        pairs = [(w, self.utility(w)) for w in self.reachable(world)]
        # AM-107: ties in world order (World.sort_key()), not hash order.
        pairs.sort(key=lambda x: x[0].sort_key())
        pairs.sort(key=lambda x: x[1], reverse=descending)
        return pairs

    # ── §C.4  —  Path utility and action recommendation ───────────────────────

    def expected_future_utility(self, world: World) -> float:
        """
        §C.4: Expected utility of the future accessible from world.

        Computed as the mean utility over ALL worlds reachable from world
        (including world itself via reflexive closure). This captures the
        long-run quality of being in world w — not just the immediate snapshot,
        but the average quality of all futures w makes accessible.

        §C.4 motivates this by noting that "judging a course of action on the
        basis of the desirability of its outcome" (a single terminal world) is
        insufficient. The expected future utility averages over the entire
        reachable subtree, which reflects the real decision-theoretic value of
        choosing an action that leads to world w.

        For terminal worlds (no successors), returns utility(world) — the
        immediate outcome is the only outcome.
        """
        reachable = self.reachable(world)
        if not reachable:
            return self.utility(world)
        return sum(self.utility(w) for w in reachable) / len(reachable)

    def recommend_action(self, world: World) -> List["ActionRecommendation"]:
        """
        §C.4: Recommend which available action to take from world.

        For each outgoing transition (w → w' via action a), computes:
          - immediate_utility      : utility(w')
          - expected_future_utility: mean utility over all worlds reachable from w'

        Actions are ranked by expected_future_utility (descending).
        Rank 1 is the recommended action — the one that opens up the
        highest-utility future.

        This is the BDI planner connection:
          Beliefs  = current world w  (what is known about the state)
          Desires  = utility function  (what outcomes are valued, with priorities)
          Intention = rank-1 action    (what to do next)

        Returns an empty list if world has no outgoing transitions (terminal).
        """
        recommendations = []
        for successor in self.ordered_successors(world):  # AM-107
            label = self.labels.get((world, successor), "→")
            recommendations.append(ActionRecommendation(
                rank=0,  # set after sorting
                action_label=label,
                successor_world=successor,
                immediate_utility=self.utility(successor),
                expected_future_utility=self.expected_future_utility(successor),
            ))

        # Primary sort: expected future utility (descending)
        # Secondary sort: immediate utility (descending) — tiebreaker
        # AM-107: remaining ties keep ordered_successors() order (label,
        # then World.sort_key()) — the sort is stable — not hash order.
        recommendations.sort(
            key=lambda r: (r.expected_future_utility, r.immediate_utility),
            reverse=True,
        )
        for i, r in enumerate(recommendations):
            r.rank = i + 1

        return recommendations

    def walk_recommended_path(
        self,
        world: Optional[World] = None,
        max_steps: int = 20,
    ) -> List[Tuple[World, str, "ActionRecommendation"]]:
        """
        §C.4: Follow the greedy best-action path from world.

        At each step, calls recommend_action() and follows the rank-1
        recommendation. Stops when:
          - a terminal world is reached (no successors), or
          - the recommended path cycles back to a visited world, or
          - max_steps is reached.

        Returns a list of (world, action_label, recommendation) triples
        describing the recommended sequence of actions.

        This is the complete §C.4 output: a step-by-step plan for an agent
        that wants to maximise expected future utility, given the current
        governance structure and obligation priorities.
        """
        if world is None:
            world = self.initial

        path: List[Tuple[World, str, ActionRecommendation]] = []
        visited: Set[World] = {world}
        current = world

        for _ in range(max_steps):
            recommendations = self.recommend_action(current)
            if not recommendations:
                break  # terminal world

            best = recommendations[0]
            path.append((current, best.action_label, best))

            next_world = best.successor_world
            if next_world in visited:
                break  # cycle detected — stop
            visited.add(next_world)
            current = next_world

        return path

    # ── §C.4 Level 3 — Bellman value iteration ────────────────────────────────

    def bellman_values(
        self,
        gamma: float = 0.9,
        epsilon: float = 1e-6,
        max_iterations: int = 1000,
    ) -> Dict[World, float]:
        """
        §C.4 Level 3: compute V*(w) for every world via value iteration.

        AM-80: the world-graph is not a DAG in general. Every transition
        rule before T7/T8 (AM-79) is monotone — deontic states only ever
        advance forward (PENDING→DISCHARGED/VIOLATED/etc) — so no cycles
        could arise. T7 (Authorization Revoke) / T8 (Authorization
        Reinstate) are the first genuinely reversible pair: revoke then
        reinstate, with nothing else changed in between, returns to a
        world identical to the starting one — including at a
        fully-discharged terminal world, since T7/T8 depend only on
        permit state and strict-burden status, not on obligation
        completion. The prior implementation used Kahn's topological
        sort for one-pass backward induction, which assumed acyclicity;
        under a cycle, worlds caught in it never reach in-degree zero,
        never enter the topological order, and are silently skipped —
        producing a `KeyError` when an already-processed world looks one
        up as a successor.

        γ is applied uniformly to all edges, including same-step transitions.
        The rationale: γ discounts per decision point, not per calendar time
        unit. Every edge — whether a same-step action discharge or a tick —
        represents one decision. A two-rate model (γ_action=1.0, γ_tick<1)
        would require annotating edges by type, which the current model does
        not support, and is deferred pending a concrete scenario that motivates
        it (design note §13.1f).

        Reward per transition:
          r(w → w') = utility(w')

        Applied per-transition (not only at terminal worlds) so intermediate
        bad states incur real cost — avoiding the perverse incentive of
        endpoint-only rewards (design note §12.2).

        Value equations:
          V*(terminal w)     = utility(w)
          V*(non-terminal w) = max over w' in successors(w) of
                                 [utility(w') + γ · V*(w')]

        Standard iterative value iteration (Bellman backup applied
        repeatedly until convergence) computes the same fixed point as
        backward induction on a DAG, but also handles cycles correctly:
        with γ < 1, the Bellman operator is a contraction mapping, so
        the iteration converges regardless of graph structure.

        Parameters
        ----------
        gamma : discount factor in (0, 1]. Default 0.9.
        epsilon : convergence threshold — iteration stops once the
            largest change in any world's value drops below this.
            Default 1e-6.
        max_iterations : safety cap on iteration count, in case epsilon
            is never reached. Default 1000.

        Returns
        -------
        Dict[World, float] — V* for every world in self.worlds.
        """
        # utility(w) is pure and worlds are immutable, but it is not cheap
        # (rebuilds a dict and sums over obligations each call) — computed
        # self.worlds × max_iterations times, it dominated wall-clock time
        # on the 1352-world referral graph (~2.6s uncached vs ~1s cached).
        # successors() is cheap (a dict lookup) but cached alongside it for
        # the same reason: neither depends on V, so both are loop-invariant.
        worlds = list(self.worlds)
        succs_by_world = {w: self.successors(w) for w in worlds}
        utility_by_world = {w: self.utility(w) for w in worlds}

        V: Dict[World, float] = {w: 0.0 for w in worlds}

        for _ in range(max_iterations):
            delta = 0.0
            new_V: Dict[World, float] = {}
            for w in worlds:
                succs = succs_by_world[w]
                if not succs:
                    new_V[w] = utility_by_world[w]
                else:
                    new_V[w] = max(
                        utility_by_world[w_prime] + gamma * V[w_prime]
                        for w_prime in succs
                    )
                delta = max(delta, abs(new_V[w] - V[w]))
            V = new_V
            if delta < epsilon:
                break

        return V

    def optimal_path(
        self,
        world: Optional[World] = None,
        gamma: float = 0.9,
        max_steps: int = 20,
    ) -> List["BellmanStep"]:
        """
        §C.4 Level 3: follow the Bellman-optimal path from world.

        Computes V* via bellman_values(), then greedily follows
        argmax_a Q(w, a) at each step:
          Q(w, a) = utility(w') + γ · V*(w')  where w' = successor via a

        Stops when a terminal world is reached, a cycle is detected,
        or max_steps is exhausted. Returns one BellmanStep per step
        taken (not including the starting world — mirrors
        walk_recommended_path convention).
        """
        if world is None:
            world = self.initial

        V = self.bellman_values(gamma=gamma)

        path: List[BellmanStep] = []
        visited: Set[World] = {world}
        current = world

        for _ in range(max_steps):
            succs = self.ordered_successors(current)  # AM-107: max() keeps the first of equals
            if not succs:
                break
            best = max(
                succs,
                key=lambda wp: self.utility(wp) + gamma * V.get(wp, 0.0),
            )
            imm = self.utility(best)
            v_b = V.get(best, 0.0)
            path.append(BellmanStep(
                action_label=self.labels.get((current, best), "→"),
                successor_world=best,
                immediate_reward=imm,
                v_star=v_b,
                q_value=imm + gamma * v_b,
            ))
            if best in visited:
                break
            visited.add(best)
            current = best

        return path

    def render_optimal_path(
        self,
        world: Optional[World] = None,
        gamma: float = 0.9,
    ) -> str:
        """§C.4 Level 3: human-readable Bellman-optimal path report."""
        if world is None:
            world = self.initial

        V = self.bellman_values(gamma=gamma)
        path = self.optimal_path(world=world, gamma=gamma)

        lines = [
            "─" * 60,
            f"§C.4 Level 3 — Bellman-Optimal Path  (γ={gamma})",
            "─" * 60,
            f"  Starting world : {world}",
            f"  V*(start)      : {V.get(world, 0.0):+.4f}",
            f"  utility(start) : {self.utility(world):+.4f}",
            "",
        ]
        if not path:
            lines.append("  (Terminal world — no actions available)")
            return "\n".join(lines)

        for i, step in enumerate(path, 1):
            lines += [
                f"  Step {i}:",
                f"    Action : {step.action_label}",
                f"    World  : {step.successor_world}",
                f"    r      : {step.immediate_reward:+.4f}",
                f"    V*(w') : {step.v_star:+.4f}",
                f"    Q      : {step.q_value:+.4f}",
                "",
            ]

        final = path[-1].successor_world
        lines += [
            f"  Final world   : {final}",
            f"  Final utility : {self.utility(final):+.4f}",
            f"  Final V*      : {V.get(final, 0.0):+.4f}",
        ]
        if not self.successors(final):
            lines.append("  (Terminal — no further actions)")
        return "\n".join(lines)

    def render_recommended_path(self, world: Optional[World] = None) -> str:
        """
        §C.4: Render the recommended action path as a human-readable report.

        Shows each step: the current world, the recommended action, its
        expected future utility, and why it was preferred over alternatives.
        """
        if world is None:
            world = self.initial

        path = self.walk_recommended_path(world)

        lines = [
            "─" * 60,
            "§C.4 — Recommended Action Path (BDI Planner)",
            "─" * 60,
            f"  Starting world : {world}",
            f"  Initial utility: {self.utility(world):+.3f}",
            f"  Initial EFU    : {self.expected_future_utility(world):+.3f}",
            "",
        ]

        if not path:
            lines.append("  (Terminal world — no actions available)")
            return "\n".join(lines)

        for step_num, (w, label, rec) in enumerate(path, 1):
            all_recs = self.recommend_action(w)
            lines.append(f"  Step {step_num}:")
            lines.append(f"    World  : {w}")
            lines.append(f"    Action : ★ {label}")
            lines.append(f"    EFU    : {rec.expected_future_utility:+.3f}")

            # Show alternatives if there were any
            alternatives = [r for r in all_recs if r.rank > 1]
            if alternatives:
                lines.append(f"    Alternatives considered ({len(alternatives)}):")
                for alt in alternatives[:3]:  # show up to 3
                    lines.append(
                        f"      [{alt.rank}] {alt.action_label}"
                        f"  (EFU={alt.expected_future_utility:+.3f})"
                    )
            lines.append("")

        # Final world
        final_world = path[-1][2].successor_world
        lines.append(f"  Final world    : {final_world}")
        lines.append(f"  Final utility  : {self.utility(final_world):+.3f}")
        final_recs = self.recommend_action(final_world)
        if not final_recs:
            lines.append("  (Terminal — no further actions)")
        else:
            lines.append(
                f"  (Further actions available — "
                f"best EFU: {final_recs[0].expected_future_utility:+.3f})"
            )

        return "\n".join(lines)

    # ── Explanation helpers ───────────────────────────────────────────────────

    def _find_AF_counterexample(
        self,
        start: World,
        prop: str,
    ) -> Optional[List[Tuple[World, str]]]:
        """
        Find a path from start that NEVER satisfies prop (AF counterexample).
        Returns list of (world, label) pairs tracing the path, or None.

        AM-107: the path ends at a genuine failure — the obligation
        VIOLATED, a dead end below the horizon, or a cycle avoiding prop —
        never at a path merely cut off at the horizon. It follows only
        successors from which AF fails even with horizon-cut paths counted
        as passes (_AF_bounded(..., horizon_passes=True)), so it never needs
        to backtrack. Callers ask for a counterexample only when that
        reading fails (_AF3() returned (False, None)).
        """
        failed = "violated:" + prop.split(":", 1)[1] if ":" in prop else ""
        genuine: Dict[World, bool] = {}   # optimistic-AF memo, shared

        def fails(w: World) -> bool:
            return not self._AF_bounded(w, prop, failed, True, genuine)

        if not fails(start):
            return None
        path: List[Tuple[World, str]] = []
        on_path: Set[World] = set()
        w = start
        while True:
            if failed and self.satisfies(w, failed):
                path.append((w, "✗ violated — obligation can no longer be discharged"))
                return path
            if w in on_path:
                path.append((w, "↺ cycle — obligation never discharged"))
                return path
            succs = self.successors(w)
            if not succs:
                path.append((w, "✗ dead-end — obligation not discharged"))
                return path
            on_path.add(w)
            nxt = next((x for x in self.ordered_successors(w) if fails(x)), None)
            if nxt is None:        # cannot happen when fails(w); defensive
                path.append((w, "✗ dead-end — obligation not discharged"))
                return path
            path.append((w, self.labels.get((w, nxt), "→")))
            w = nxt

    def _find_EF_witness(
        self,
        start: World,
        prop: str,
    ) -> Optional[List[Tuple[World, str]]]:
        """
        BFS to find the shortest path from start to a world satisfying prop.
        Returns list of (world, label) pairs.
        """
        parent: Dict[World, Tuple[World, str]] = {}
        queue: deque[World] = deque([start])
        visited: Set[World] = {start}

        while queue:
            w = queue.popleft()
            if self.satisfies(w, prop):
                # Reconstruct path
                path: List[Tuple[World, str]] = []
                cur = w
                while cur in parent:
                    prev, label = parent[cur]
                    path.append((prev, label))
                    cur = prev
                path.reverse()
                path.append((w, "✓ discharged"))
                return path
            for s in self.ordered_successors(w):  # AM-107: deterministic
                if s not in visited:
                    visited.add(s)
                    parent[s] = (w, self.labels.get((w, s), "→"))
                    queue.append(s)
        return None

    # ── Summary render ────────────────────────────────────────────────────────

    def render_summary(self) -> str:
        lines = [
            "═" * 60,
            "Kripke Model Summary",
            "═" * 60,
            f"  Worlds         : {len(self.worlds)}",
            f"  Edges (R)      : {sum(len(v) for v in self.edges.values())}",
            f"  Horizon (steps): {self.horizon}",
            *([f"  Deadline scale : k={self.deadline_scale} "
               f"(one step = {self.deadline_scale} unscaled steps)"]
              if self.deadline_scale != 1 else []),  # AM-110
            f"  Obligations    : {len(self.obligation_descriptors)}",
            "",
            "  Obligations tracked:",
        ]
        for oid, desc in sorted(self.obligation_descriptors.items()):
            chain_str = " → ".join(desc.chain) if desc.chain else desc.holder
            priority_label = {1.0: "critical", 0.75: "high",
                              0.5: "normal", 0.25: "low"}.get(
                desc.priority_weight, f"{desc.priority_weight:.2f}")
            # AM-108: "deadline=none" for a deadline with no elapsed-time magnitude
            enforceable = (self.enforceable_deadlines is None
                           or oid in self.enforceable_deadlines)
            deadline_str = f"{desc.deadline_steps} steps" if enforceable else "none"
            if enforceable and self.deadline_scale != 1:  # AM-110
                deadline_str += (f" ({self.unscaled_deadlines.get(oid, desc.deadline_steps)}"
                                 f" unscaled, k={self.deadline_scale})")
            lines.append(
                f"    [{oid}]  priority={priority_label}"
                f"  mode={desc.discharge_mode}"
                f"  deadline={deadline_str}"
                f"  chain: {chain_str}"
            )
        return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════════
# Witness-path extraction (Track B visualizer, first piece — 2026-08-19)
# ══════════════════════════════════════════════════════════════════════════════

def extract_witness_path(
    km: "KripkeModel",
    target_world: Optional[World] = None,
    target_proposition: Optional[str] = None,
) -> List[Dict]:
    """
    Reconstruct the sequence of (world, edge_label, world) steps from
    km.initial to a target. Exactly one of target_world / target_proposition
    must be given.

    target_proposition: delegates directly to KripkeModel._find_EF_witness(),
    the same single-BFS-pass, dequeue-time-satisfies() check already proven
    via check_permission() -- guarantees the SHORTEST path to a satisfying
    world. (A separate "find any world satisfying prop, then BFS to it"
    two-phase approach was considered and rejected: iterating km.worlds --
    a Set[World] with no ordering guarantee -- could select a satisfying
    world farther from km.initial than the nearest one, silently breaking
    the "shortest witness" guarantee. Delegating avoids that gap entirely.)

    target_world: no existing function does a plain shortest-path walk to a
    specific World (not a proposition), so this case keeps its own BFS --
    structurally the same traversal as _find_EF_witness, but stopping when
    target_world itself is dequeued instead of checking satisfies().

    Returns [] if the target is unreachable from km.initial (including when
    target_proposition never matches any reachable world).
    """
    if (target_world is None) == (target_proposition is None):
        raise ValueError("Exactly one of target_world / target_proposition must be given")

    if target_proposition is not None:
        raw = km._find_EF_witness(km.initial, target_proposition)
        if raw is None:
            return []
        # raw: [(w0, label(w0->w1)), (w1, label(w1->w2)), ..., (target, "✓ discharged")]
        # The last label is a terminal marker attached to the target world
        # itself, not a real incoming edge label -- drop it; it is not one
        # of the len(worlds)-1 real edges _format_witness_path expects.
        worlds = [w for w, _ in raw]
        edge_labels = [lbl for _, lbl in raw][:-1]
        return _format_witness_path(worlds, edge_labels)

    # target_world given directly: plain BFS shortest-path walk.
    if target_world == km.initial:
        return _format_witness_path([km.initial], [])

    parent: Dict[World, Tuple[World, str]] = {}
    visited = {km.initial}
    queue: deque = deque([km.initial])
    found = False
    while queue:
        w = queue.popleft()
        if w == target_world:
            found = True
            break
        for w_next in km.edges.get(w, ()):
            if w_next not in visited:
                visited.add(w_next)
                parent[w_next] = (w, km.labels.get((w, w_next), "?"))
                queue.append(w_next)
    if not found:
        return []

    path_worlds = [target_world]
    path_labels: List[str] = []
    cur = target_world
    while cur != km.initial:
        prev, label = parent[cur]
        path_labels.append(label)
        path_worlds.append(prev)
        cur = prev
    path_worlds.reverse()
    path_labels.reverse()
    return _format_witness_path(path_worlds, path_labels)


def _format_witness_path(worlds: List[World], edge_labels: List[str]) -> List[Dict]:
    """
    worlds: [w0, ..., wn] in path order. edge_labels: [label(w0->w1), ...,
    label(w(n-1)->wn)] -- exactly one fewer entry than worlds (empty for a
    single-world/trivial path where km.initial already satisfies the target).
    """
    return [
        {
            "world_id": f"w{i}",
            "obligations": {oid: s.name for oid, s in sorted(w.obligation_states)},
            "actors": {a: s.name for a, s in sorted(w.actor_states)},
            "occurred_actions": sorted(w.occurred_actions),
            "step": w.step,
            "edge_from_previous": edge_labels[i - 1] if i > 0 else None,
        }
        for i, w in enumerate(worlds)
    ]


# ══════════════════════════════════════════════════════════════════════════════
# §C.2  —  Reachability builder
# ══════════════════════════════════════════════════════════════════════════════

# Helpers mirroring el_reasoner._collect / _obj_name so this module is
# self-contained and does not create a circular import.

def _cls(obj: Any) -> str:
    return type(obj).__name__


def _collect(model: Any, cls_name: str) -> List[Any]:
    return [e for e in model.elements if _cls(e) == cls_name]


def _obj_name(ref: Any) -> Optional[str]:
    if ref is None:
        return None
    return getattr(ref, "name", None)


def _priority_weight(priority_str: Optional[str]) -> float:
    """
    §C.3: Convert a PriorityLevel string (AM-15) to a numeric weight.

    The weights establish an importance ordering across obligations so
    that the utility function reflects modeller intent — a world where
    a 'critical' obligation is DISCHARGED is worth more than one where
    only a 'low' obligation is DISCHARGED.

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


def _find_element_and_action_for_burden(
    model: Any, burden_name: str
) -> Optional[Tuple[Any, str]]:
    """
    Search community Role bodies for the Action that carries burden_name as a
    ConditionalAction.favoured_by entry, and the Community/Domain/Federation
    element it was found inside.

    Same traversal as _find_action_for_burden, but also returns the
    enclosing element — needed to resolve which element's normative_policies
    (AM-28/AM-41) govern a given burden. See find_normative_policies_for_token.

    Traversal path (post-dissolution attributes):
      model.elements
        → Community | Domain | Federation
          → el.roles (post-P3)
            → role.actions (post-P3, not role.items)
              → action.conditional_actions (post-P4, not action.items)
                → ca.favoured_by (post-P5, not ca.favoured_by_burden)
                  → if _obj_name(burden_ref) == burden_name → return (el, action.name)

    Returns (enclosing_element, action_name), or None if no match is found.
    """
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            for action in getattr(role, "actions", []):
                for burden_ref in getattr(action, "favoured_by", []):
                    if _obj_name(burden_ref) == burden_name:
                        return (el, action.name)
                for ca in getattr(action, "conditional_actions", []):
                    for burden_ref in getattr(ca, "favoured_by", []):
                        if _obj_name(burden_ref) == burden_name:
                            return (el, action.name)
    return None


def _find_action_for_burden(model: Any, burden_name: str) -> Optional[str]:
    """
    Search community Role bodies for the Action that carries burden_name as a
    ConditionalAction.favoured_by entry.

    Thin wrapper over _find_element_and_action_for_burden, which performs the
    same traversal and additionally captures the enclosing element.

    Returns the Action name, or None if no match is found.
    """
    found = _find_element_and_action_for_burden(model, burden_name)
    return found[1] if found else None


def find_governing_element_via_authorization(
    model: Any, token_name: str
) -> Tuple[Optional[Any], List[Any]]:
    """
    Second, fallback resolution path for find_normative_policies_for_token.

    Scope, precisely: resolves a token that is the grants_permit or
    on_revocation_embargo target of some Authorization declaration — NOT
    general permit/embargo resolution. A permit/embargo token can be
    referenced elsewhere (e.g. a role action's requires_permit or
    inhibited_by_embargo, grammar lines ~677-678) without ever appearing in
    any Authorization; such tokens are still unresolvable by either this
    function or the burden path, and correctly return (None, []) — e.g.
    patientRecordAccessPermitByRole (referral_scenario.el), referenced via
    requires_permit on aiExaminationRole but granted by no Authorization.

    Traversal:
      model.elements
        → Authorization
          → match if _obj_name(auth.permit) == token_name (grants_permit,
            a typed cross-reference to DeonticToken)
            or auth.on_revocation_embargo == token_name (AM-31: plain ID
            string, not a cross-reference — compare directly, not via
            _obj_name)
          → auth.domain_scope (plain STRING, unvalidated — AM-14's proposal
            to make this a [DomainDecl] cross-reference is still tentative
            and has not landed)
            → look up the model element whose .name matches that string
              (plain name lookup across model.elements — domain_scope
              carries no type information at the grammar level, so any
              element kind can match, not just Domain/Community/Federation)
          → return (element, element.normative_policies)

    Degrades gracefully to (None, []) at every failure point: no
    Authorization grants/revokes this token, the matching Authorization has
    no domain_scope, or domain_scope names no real element in the model.
    Never raises.

    If more than one Authorization grants/revokes the same token name, the
    first match in model.elements declaration order wins — same
    first-match convention as _find_element_and_action_for_burden. Not
    expected in practice (a token is normally granted/revoked by exactly
    one Authorization) but not validated against here.
    """
    for auth in _collect(model, "Authorization"):
        permit_match = _obj_name(getattr(auth, "permit", None)) == token_name
        embargo_match = getattr(auth, "on_revocation_embargo", None) == token_name
        if not (permit_match or embargo_match):
            continue
        domain_scope = getattr(auth, "domain_scope", None)
        if not domain_scope:
            return (None, [])
        for el in model.elements:
            if getattr(el, "name", None) == domain_scope:
                return (el, list(getattr(el, "normative_policies", [])))
        return (None, [])
    return (None, [])


def find_normative_policies_for_token(
    model: Any, token_name: str
) -> Tuple[Optional[Any], List[Any]]:
    """
    Resolve the Community/Domain/Federation that governs a given token, and
    return its normative_policies (AM-28/AM-41 — citation of externally-
    grounded instruments: legislation, regulation, standard, guideline,
    contractual).

    Two resolution paths, tried in order:

    1. Burden path (primary). Reuses _find_element_and_action_for_burden's
       role → action → favoured_by traversal — resolves burden-kind tokens
       that are referenced by some role action's favoured_by clause.

    2. Authorization path (fallback, only tried if 1 finds nothing). Reuses
       find_governing_element_via_authorization — resolves a token that is
       the grants_permit or on_revocation_embargo target of some
       Authorization declaration, via that Authorization's domain_scope.
       This is narrower than "permit/embargo resolution": a permit/embargo
       referenced only via a role action's requires_permit or
       inhibited_by_embargo — never via any Authorization — is NOT resolved
       by this path either, and correctly falls through to (None, []). What
       it does cover: patientRecordAccessPermitByAuthorization and
       patientRecordAccessEmbargo (referral_scenario.el), both
       granted/revoked by patientDataAuthorization, whose
       domain_scope: "PatientDataConsentDomain" resolves them to that
       Domain's ConsentRightsBasis citation.

    Even with both paths, most tokens will NOT resolve — a burden with no
    favoured_by reference anywhere, and a permit/embargo referenced by no
    Authorization, both fall through the same as an unresolvable one. That
    is a normal, expected outcome, not an error: callers get (None, []),
    never an exception. An enclosing element with no normative_policies of
    its own also yields an empty list, distinct from no enclosing element
    at all.

    KNOWN LIMITATION (updated 2026-07-28): the Authorization path only
    reaches tokens tied to an Authorization specifically — general
    permit/embargo resolution (e.g. via requires_permit/inhibited_by_embargo)
    is still out of scope, same as before. Within its narrower scope, the
    domain_scope lookup is also a plain string-name match against
    model.elements, not a typed/validated cross-reference (AM-14's proposal
    to make domain_scope a [DomainDecl] reference is still tentative, not
    landed) — a typo'd or stale domain_scope value silently degrades to
    (None, []) rather than surfacing as an error anywhere. It also only
    tries the first Authorization that grants or revokes a given token
    name; a token granted/revoked by more than one Authorization (not
    expected in practice, not validated against) would only ever resolve
    via the first one found.

    Returns (enclosing_element_or_None, normative_policies_list).
    """
    found = _find_element_and_action_for_burden(model, token_name)
    if found is not None:
        element, _action_name = found
        return (element, list(getattr(element, "normative_policies", [])))
    return find_governing_element_via_authorization(model, token_name)


def _build_group_index(model: Any) -> Dict[str, List[str]]:
    """
    Build a group membership index from all TokenGroup declarations in the spec.

    Returns {group_name: [obligation_id, ...]} where obligation_ids are the
    names of the DeonticToken members of each group.  Only groups whose
    token refs resolved (non-None name) are included.

    Used by:
      - T1 extension (P6): find sibling obligations to mark SUPERSEDED when
        one group member discharges.
      - _build_propositions (P5): derive objective_satisfied:<community>
        proposition from any_discharged / all_discharged over a named group.
    """
    index: Dict[str, List[str]] = {}
    for el in model.elements:
        if type(el).__name__ != "TokenGroup":
            continue
        member_ids = [
            _obj_name(tok)
            for tok in getattr(el, "tokens", [])
            if _obj_name(tok)
        ]
        if member_ids:
            index[el.name] = member_ids
    return index


def _resolve_sat_member_ids(
    sat: Any,
    group_index: Dict[str, List[str]],
) -> List[str]:
    """
    Resolve a SatisfactionCondition's raw_args to a flat list of DeonticToken
    names (AM-29).

    Resolution rule:
      - If raw_args contains exactly one name and that name is a key in
        group_index, the arg is a TokenGroup reference (AM-27 form): expand
        to the group's member token names.
      - Otherwise treat every arg name as a direct DeonticToken name (AM-29
        inline form).
    """
    raw_args = getattr(sat, "raw_args", [])
    arg_names = [a.name for a in raw_args if getattr(a, "name", None)]
    if not arg_names:
        return []
    if len(arg_names) == 1 and arg_names[0] in group_index:
        return group_index[arg_names[0]]
    return arg_names


def _build_any_discharged_groups(model: Any) -> Set[str]:
    """
    Return the set of logical group identifiers whose satisfaction operator is
    'any_discharged' in at least one Community/Federation objective.

    For AM-27 (TokenGroup ref): the identifier is the TokenGroup name.
    For AM-29 (inline tokens): the identifier is the community name, because
    there is no named group to index by; the sibling-suppression logic in P6b
    uses this set to decide whether SUPERSEDED propagation applies.

    P6b (SUPERSEDED sibling suppression) is semantically correct only for
    'any_discharged' conditions: when one member discharges, the group's
    purpose is fulfilled and siblings are no longer needed.  For
    'all_discharged' conditions every member must independently discharge;
    applying SUPERSEDED there would incorrectly prevent siblings from
    being evaluated.
    """
    group_index = _build_group_index(model)
    result: Set[str] = set()
    for el in model.elements:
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
            # AM-27 form: index by the TokenGroup name (P6b uses group name)
            result.add(arg_names[0])
        elif arg_names:
            # AM-29 inline form: no TokenGroup name; index by community name
            result.add(el.name)
    return result


def _build_event_firing_index(
    model: Any,
    descriptors: Dict[str, ObligationDescriptor],
    permit_requirement_index: Dict[str, List[str]],
) -> Dict[str, List[str]]:
    """
    AM-99a: map event_name -> [action_name, ...] for the actions Rule T11
    may fire. Walks every action in every Community/Domain/Federation, the
    same way _build_permit_requirement_index does, keeping an action only
    if it:
      - has `emits` (EmitsDecl, AM-22);
      - is not deontically gated (no `requires_permit`, i.e. absent from
        permit_requirement_index) — gated actions never fire through T11;
      - is not a discharging action: not the for_action of any descriptor
        without discharged_by (T1 models that action).
    AM-113: an action emitting a discharged_by event is kept — its firing
    is the discharge — and the for_action of a burden with discharged_by
    is an ordinary action (only the event discharges that burden). Before
    AM-113 both were excluded, and T1's P6a cascade raised the event.
    State-free, built once before the BFS like every other index.
    """
    discharging_actions = {
        d.for_action for d in descriptors.values() if d.for_action and not d.fires_event}
    index: Dict[str, List[str]] = {}
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            for action in getattr(role, "actions", []):
                emits = getattr(action, "emits", None)
                # P-processing leaves the EventDecl itself on .emits (the
                # engine reads grammar_action.emits.name); tolerate the
                # EmitsDecl wrapper too.
                event = _obj_name(getattr(emits, "event", None) or emits)
                if not event:
                    continue
                if action.name in permit_requirement_index:
                    continue
                if action.name in discharging_actions:
                    continue
                index.setdefault(event, []).append(action.name)
    return index


def _role_performer_check(
    model: Any, actor_roles: Optional[Dict[str, Set[str]]],
) -> Callable[[Optional[str], Optional[str]], bool]:
    """AM-114: may_perform(actor, action) — the engine's role rule
    (el_engine._role_refusal()): the actor fills a role declaring the
    action, or no role declares it. A fixed actor -> roles map: role
    membership never changes within the model, so World needs no role
    dimension. The engine may change it during a run (an action's
    `effect fill`, 2.4.0-3); the model does not follow: the static builder
    reads the specification's `fills`, the hybrid builder reads
    state.actors once, at its anchor. `actor_roles` None means membership is unknown (static
    builder over a spec with no `fills` statement, transitional): no
    restriction."""
    cache: Dict[str, Set[str]] = {}

    def may_perform(actor: Optional[str], action: Optional[str]) -> bool:
        if actor_roles is None or not action:
            return True
        if action not in cache:
            cache[action] = _declaring_roles(model, action)
        declaring = cache[action]
        return not declaring or bool(declaring & actor_roles.get(actor, set()))
    return may_perform


def _build_action_emits_index(model: Any) -> Dict[str, str]:
    """
    AM-99b: map action_name -> the event it emits, for every action with
    `emits` in every Community/Domain/Federation — no eligibility filter,
    unlike _build_event_firing_index. Rules T5 and T6 use it to fire the
    event of a gated action they perform, as the engine's Step 7c does
    after its Step 6 permit check. State-free, built once before the BFS.
    """
    index: Dict[str, str] = {}
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            for action in getattr(role, "actions", []):
                emits = getattr(action, "emits", None)
                event = _obj_name(getattr(emits, "event", None) or emits)
                if event:
                    index[action.name] = event
    return index


def _build_action_destroys_index(model: Any) -> Dict[str, Set[str]]:
    """
    AM-101: map action_name -> the token names its `destroy` DeonticEffects
    name — the engine's Step 3 `explicit_destroys`. First match per action
    name wins, as the engine's _find_action() does. State-free, built once
    before the BFS; read by _discharges_any() for Rule T5's strict guard.
    """
    index: Dict[str, Set[str]] = {}
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            for action in getattr(role, "actions", []):
                if action.name in index:
                    continue
                index[action.name] = {
                    eff.token.name
                    for eff in getattr(action, "deontic_effects", []) or []
                    if eff.operation == "destroy" and eff.token
                }
    return index


def _discharges_any(
    action: str,
    actor: str,
    pending_holders: Iterable[Tuple[str, str]],
    for_action_of: Dict[str, Optional[str]],
    descriptors: Dict[str, ObligationDescriptor],
    action_emits_index: Dict[str, str],
    action_destroys_index: Dict[str, Set[str]],
) -> bool:
    """
    AM-101: True iff `actor` performing `action` would discharge at least
    one burden — the verifier mirror of the engine's Step 3 `dischargeable`
    list, which exempts an action from Step 3.5's strict-mode guard.
    `pending_holders` is (oid, holder) for every PENDING obligation (the
    engine's state == 'active'); a burden counts if the action emits its
    discharged_by event, whoever holds it (AM-113), or if its holder is
    `actor` and the action destroys it or matches its for_action (not for
    a burden with discharged_by, AM-113).
    """
    emitted = action_emits_index.get(action)
    destroyed = action_destroys_index.get(action, set())
    return any(
        (emitted is not None and descriptors[oid].fires_event == emitted)  # AM-113: any holder
        or (holder == actor
            and (oid in destroyed
                 or (for_action_of.get(oid) == action and not descriptors[oid].fires_event)))
        for oid, holder in pending_holders
    )


def _discharge_by_event(
    descriptors: Dict[str, ObligationDescriptor],
    event: str,
    new_obligs: Dict[str, ObligationState],
) -> List[str]:
    """AM-113: every PENDING obligation whose discharged_by (fires_event)
    is `event` becomes DISCHARGED, whoever holds it (new_obligs updated in
    place). Returns their ids, sorted. The discharge half of an event
    firing — the engine's Step 3 `discharge_keys` — shared by both
    builders' T5/T6/T11."""
    fired = sorted(
        oid for oid, d in descriptors.items()
        if d.fires_event == event and new_obligs.get(oid) == ObligationState.PENDING
    )
    for oid in fired:
        new_obligs[oid] = ObligationState.DISCHARGED
    return fired


def _supersede_siblings(
    oid: str,
    new_obligs: Dict[str, ObligationState],
    group_index: Dict[str, List[str]],
    any_discharged_groups: Set[str],
) -> None:
    """P6b — SUPERSEDED sibling suppression (any_discharged groups only),
    for the discharged obligation `oid` (new_obligs updated in place).
    When a member of an any_discharged group discharges, the remaining
    siblings are superseded — their purpose is fulfilled by the discharged
    member. SUPERSEDED overrides any P6a activation. Skipped for
    all_discharged groups: every member must independently discharge;
    suppressing siblings would prevent the group condition from ever being
    fully satisfied."""
    for group_name, group_members in group_index.items():
        if group_name not in any_discharged_groups:
            continue
        if oid in group_members:
            for sibling_oid in group_members:
                if sibling_oid == oid:
                    continue
                if new_obligs.get(sibling_oid) in (ObligationState.PENDING,
                                                   ObligationState.WAITING):
                    new_obligs[sibling_oid] = ObligationState.SUPERSEDED


def _activate_waiting(
    descriptors: Dict[str, ObligationDescriptor],
    event: str,
    new_obligs: Dict[str, ObligationState],
    new_activation: Dict[str, int],
    step: int,
) -> None:
    """AM-99b: every WAITING obligation triggered_by `event` becomes
    PENDING, its activation step recorded (both dicts updated in place).
    The obligation half of an event firing, shared by both builders'
    T5/T6 and the hybrid builder's _fire_event()."""
    for oid, d in descriptors.items():
        if d.triggered_by == event and new_obligs.get(oid) == ObligationState.WAITING:
            new_obligs[oid] = ObligationState.PENDING
            new_activation[oid] = step


def _build_violation_activation_index(
    model: Any, descriptors: Dict[str, ObligationDescriptor]
) -> Dict[str, Tuple[str, ...]]:
    """
    AM-105: {created_burden: (violated_burden, ...)} for each burden that a
    ViolationResponse creates (creates_burden, §6.3.8, §7.8.6 NOTE 2) and
    that exists only through that response. Such a burden starts WAITING
    and becomes PENDING on the T2 edge that violates any listed burden
    (_activate_on_violation()), mirroring the engine, where
    fire_violation_responses() grants it only after the violation.

    Linked only when the created burden has a descriptor, has no
    triggered_by of its own (the engine would grant it and it would then
    still wait on its event; one WAITING state cannot model both — open
    finding), and has no other root: not created by a Commitment or an
    Authorization's auth_burden, and not in any object's or role's holds.
    A burden with another root exists independently of the violation and
    keeps its ordinary initial state. Several responses creating the same
    burden list every violated burden; the first violation activates it
    (the engine could grant a second instance — open finding).
    """
    other_roots: Set[str] = set()
    for el in model.elements:
        kind = type(el).__name__
        if kind == "Commitment":
            other_roots.add(_obj_name(getattr(el, "burden", None)))
        elif kind == "Authorization":
            other_roots.add(_obj_name(getattr(el, "auth_burden", None)))
        elif kind == "EnterpriseObject":
            other_roots.update(_obj_name(t) for t in getattr(el, "holds_tokens", []) or [])
        elif kind in ("Community", "Domain", "Federation"):
            for role in getattr(el, "roles", []) or []:
                other_roots.update(_obj_name(t) for t in getattr(role, "holds_tokens", []) or [])

    index: Dict[str, Set[str]] = {}
    for vr in model.elements:
        if type(vr).__name__ != "ViolationResponse":
            continue
        created = _obj_name(getattr(vr, "creates_burden", None))
        violated = _obj_name(getattr(vr, "violated_burden", None))
        desc = descriptors.get(created)
        if not created or not violated or desc is None:
            continue
        if desc.triggered_by or created in other_roots:
            continue
        index.setdefault(created, set()).add(violated)
    return {created: tuple(sorted(v)) for created, v in index.items()}


def _activate_on_violation(
    violation_activation: Dict[str, Tuple[str, ...]],
    violated: str,
    new_obligs: Dict[str, ObligationState],
    new_activation: Dict[str, int],
    step: int,
) -> bool:
    """AM-105: on the T2 edge violating `violated`, every WAITING burden a
    response creates from it becomes PENDING, its activation step
    recorded (both dicts updated in place). Returns True if any did.
    Shared by both builders' T2/T2b. (Until AM-109 the caller used the
    result to enqueue an otherwise terminal violated world; every violated
    world now continues.)"""
    activated = False
    for created, sources in violation_activation.items():
        if violated in sources and new_obligs.get(created) == ObligationState.WAITING:
            new_obligs[created] = ObligationState.PENDING
            new_activation[created] = step
            activated = True
    return activated


def _build_enforceable_deadlines(model: Any) -> FrozenSet[str]:
    """
    AM-108: names of burdens — top-level DeonticTokens and role-scoped
    InlineTokens — whose deadline has an elapsed-time magnitude
    (el_engine._has_deadline_magnitude(), the test check_live_violations()
    uses). Only these are violated by T2's clock. A prose deadline
    ("referral episode"), a bare number, or none at all falls back to
    _parse_deadline_steps()'s default of 5 in the descriptor, which the
    engine never enforces; before AM-108 both builders violated such a
    burden at 5 steps. A live burden with no spec token has no deadline and
    is not in the set, as in the engine.

    2.2.0-8: the deadline is read through el_engine.deadline_text(), so a
    policy-fed deadline (`deadline: <Policy>`) is the policy's declared
    duration, as in the engine; WorldState.policy_values is not read.
    """
    from el_engine import _has_deadline_magnitude

    tokens = [t for t in model.elements if type(t).__name__ == "DeonticToken"]
    for el in model.elements:
        if type(el).__name__ in ("Community", "Domain", "Federation"):
            for role in getattr(el, "roles", []) or []:
                tokens.extend(t for t in getattr(role, "holds_tokens", []) or []
                              if type(t).__name__ == "InlineToken")
    return frozenset(
        t.name for t in tokens
        if getattr(t, "kind", None) == "burden"
        and _has_deadline_magnitude(deadline_text(t) or None)   # 2.2.0-8
    )


def _check_deadline_scale(deadline_scale: int) -> None:
    """AM-110: k must be a positive integer."""
    if not isinstance(deadline_scale, int) or isinstance(deadline_scale, bool) \
            or deadline_scale < 1:
        raise ValueError(f"deadline_scale must be an integer >= 1, got {deadline_scale!r}")


def _scale_deadlines(
    descriptors: Dict[str, ObligationDescriptor],
    enforceable_deadlines: FrozenSet[str],
    deadline_scale: int,
) -> Tuple[Dict[str, ObligationDescriptor], Dict[str, int]]:
    """
    AM-110: (descriptors with every enforceable deadline_steps d replaced
    by ceil(d / k), {obligation_id: d}). Deadlines without an elapsed-time
    magnitude are left as they are: T2 never reads them (AM-108). At k = 1
    the descriptors are returned unchanged.

    Sound as coarser tick granularity: T1 has no deadline guard and T2 is
    an option, not forced, so a deadline only fixes the earliest step at
    which the violation is available, and ceil(d / k) is exactly the first
    scaled step j with j * k >= d — never earlier than unscaled. ceil is
    monotone: deadlines can merge, never swap order. See the AM-110 entry
    in docs/el_grammar_amendments.md.
    """
    unscaled = {oid: d.deadline_steps for oid, d in descriptors.items()
                if oid in enforceable_deadlines}
    if deadline_scale == 1:
        return descriptors, unscaled
    return {
        oid: (replace(d, deadline_steps=math.ceil(d.deadline_steps / deadline_scale))
              if oid in enforceable_deadlines else d)
        for oid, d in descriptors.items()
    }, unscaled


def suggest_deadline_scale(model: Any, horizon: int) -> int:
    """
    AM-110: the smallest k at which every enforceable deadline in `model`
    (a parsed spec) fits below the horizon: ceil(max_d / (horizon - 1)),
    or 1 if there is none or all already fit. horizon - 1, because a world
    at the horizon step is not expanded: a violation there counts for
    nothing (see the horizon-enqueue asymmetry finding).

    A suggestion only — builders never apply it. It ignores activation
    offsets: a burden activated at step s needs s + ceil(d / k) below the
    horizon, so a chain of deadlines may need a larger k.
    """
    enforceable = _build_enforceable_deadlines(model)
    deadlines = [d.deadline_steps
                 for oid, d in _build_obligation_descriptors(model).items()
                 if oid in enforceable]
    if not deadlines or horizon < 2:
        return 1
    return max(1, math.ceil(max(deadlines) / (horizon - 1)))


def _build_conclusion_index(model: Any) -> Dict[str, List[Tuple[str, Tuple[str, ...]]]]:
    """
    AM-108: {burden: [(operator, other members), ...]} for every satisfaction
    group (_build_satisfaction_conditions()) of a Community/Federation/Domain
    that opts in with lifecycle { terminating { on_objective_achieved: true } }
    (el_engine._concludes_on_objective_achieved()). The burden itself is
    excluded from its group's members, as in el_engine._owning_group_concluded();
    a group with no other member is skipped. Read by T2b.
    """
    from el_engine import _concludes_on_objective_achieved

    concludes = {
        el.name: _concludes_on_objective_achieved(el)
        for el in model.elements
        if type(el).__name__ in ("Community", "Federation", "Domain")
    }
    index: Dict[str, List[Tuple[str, Tuple[str, ...]]]] = {}
    for el_name, (operator, members) in _build_satisfaction_conditions(model).items():
        if not concludes.get(el_name):
            continue
        for member in members:
            others = tuple(m for m in members if m != member)
            if others:
                index.setdefault(member, []).append((operator, others))
    return index


def _episode_concluded(
    conclusion_index: Dict[str, List[Tuple[str, Tuple[str, ...]]]],
    oid: str,
    obligs: Dict[str, ObligationState],
) -> bool:
    """
    AM-108: T2b's condition — the world-state mirror of
    el_engine._owning_group_concluded(). True if some opted-in group of
    `oid` has concluded around it: every other member DISCHARGED or
    SUPERSEDED (all_discharged), or at least one (any_discharged). A member
    absent from the world counts as unresolved, as a member with no live
    token does in the engine.
    """
    resolved = (ObligationState.DISCHARGED, ObligationState.SUPERSEDED)
    for operator, others in conclusion_index.get(oid, []):
        if operator == "all_discharged":
            if all(obligs.get(m) in resolved for m in others):
                return True
        elif any(obligs.get(m) in resolved for m in others):
            return True
    return False


def _build_claim_evaluations(model: Any) -> Dict[str, List[Any]]:
    """
    AM-61 (see DN_003): map each DeonticToken name to the
    list of structured Evaluation objects targeting it (target_token set,
    result_code set to 'accept' or 'reject' — the pre-existing free-text
    form, target_text/result_text, is never included here and remains
    fully inert, exactly as before this extension).

    Used by world construction to decide which any_discharged-group
    members start CLAIMABLE rather than PENDING/WAITING, and by C1
    (successors()) to determine whether a given holder has an accept
    Evaluation unlocking the CLAIMABLE → PENDING transition.
    """
    result: Dict[str, List[Any]] = {}
    for el in model.elements:
        if type(el).__name__ != "Evaluation":
            continue
        if getattr(el, "target_token", None) is None:
            continue
        if not getattr(el, "result_code", None):
            continue
        token_name = getattr(el.target_token, "name", None)
        if not token_name:
            continue
        result.setdefault(token_name, []).append(el)
    return result


def _build_satisfaction_conditions(
    model: Any,
) -> Dict[str, Tuple[str, List[str]]]:
    """
    Extract objective satisfaction conditions from Community/Federation/Domain
    declarations that carry a SatisfactionCondition on their objective.

    Returns {community_name: (operator, [member_ids])} where:
      operator   — 'all_discharged' or 'any_discharged'
      member_ids — names of the DeonticToken members

    Supports both forms (AM-27 / AM-29):
      AM-27: single TokenGroup name → expands via group_index
      AM-29: comma-separated DeonticToken names → used directly

    Used by _build_propositions() to emit objective_satisfied:<community_name>
    when the condition holds in a given world.
    """
    group_index = _build_group_index(model)
    conditions: Dict[str, Tuple[str, List[str]]] = {}
    for el in model.elements:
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


def _build_propositions(
    world: World,
    satisfaction_conditions: Optional[Dict[str, Tuple[str, List[str]]]] = None,
) -> Set[str]:
    """
    Compute the set of true propositions V(world) — the valuation function.

    Named propositions:
      "discharged:<id>"             ↔  obligation_states[id] == DISCHARGED
      "pending:<id>"                ↔  obligation_states[id] == PENDING
      "violated:<id>"               ↔  obligation_states[id] == VIOLATED
      "expired:<id>"                ↔  obligation_states[id] == EXPIRED
      "superseded:<id>"             ↔  obligation_states[id] == SUPERSEDED
      "active:<actor>"              ↔  actor_states[actor]   == ACTIVE
      "inactive:<actor>"            ↔  actor_states[actor]   == INACTIVE
      "all_discharged"              ↔  every obligation is DISCHARGED/SUPERSEDED
      "any_violated"                ↔  at least one obligation is VIOLATED
      "any_pending"                 ↔  at least one obligation is PENDING
      "objective_satisfied:<name>"  ↔  community <name> satisfaction condition holds (AM-27)
      "occurred:<action>"           ↔  action_name ∈ occurred_actions (T5 — Exercise)
    """
    props: Set[str] = set()

    state_tags = {
        ObligationState.DISCHARGED: "discharged",
        ObligationState.PENDING:    "pending",
        ObligationState.VIOLATED:   "violated",
        ObligationState.EXPIRED:    "expired",
        ObligationState.SUPERSEDED: "superseded",
        ObligationState.WAITING:    "waiting",
        ObligationState.CLAIMABLE:  "claimable",   # AM-61 — see DN_003
        ObligationState.LAPSED:     "lapsed",       # AM-61 — see DN_003
    }
    obl_dict: Dict[str, ObligationState] = {}
    for oid, state in world.obligation_states:
        props.add(f"{state_tags[state]}:{oid}")
        obl_dict[oid] = state

    actor_tags = {
        ActorStatus.ACTIVE:   "active",
        ActorStatus.INACTIVE: "inactive",
    }
    for aname, status in world.actor_states:
        props.add(f"{actor_tags[status]}:{aname}")

    for action_name in world.occurred_actions:
        props.add(f"occurred:{action_name}")

    if world.all_discharged():
        props.add("all_discharged")
    if world.any_violated():
        props.add("any_violated")
    if any(s == ObligationState.PENDING for _, s in world.obligation_states):
        props.add("any_pending")
    if any(s == ObligationState.WAITING for _, s in world.obligation_states):
        props.add("any_waiting")

    # AM-27: objective_satisfied:<community_name> propositions
    if satisfaction_conditions:
        discharged_or_superseded = {ObligationState.DISCHARGED, ObligationState.SUPERSEDED}
        for community_name, (operator, member_ids) in satisfaction_conditions.items():
            if operator == "all_discharged":
                satisfied = all(
                    obl_dict.get(mid) in discharged_or_superseded
                    for mid in member_ids
                )
            else:  # any_discharged
                satisfied = any(
                    obl_dict.get(mid) == ObligationState.DISCHARGED
                    for mid in member_ids
                )
            if satisfied:
                props.add(f"objective_satisfied:{community_name}")

    return props


def build_kripke_model(model: Any, horizon: int = 10,
                       deadline_scale: int = 1) -> KripkeModel:
    """
    Build a finite Kripke model M = (W, R, V, w₀) from a parsed DSL-EL spec.

    §C.2: The model is constructed by:
      1. Extracting obligation descriptors from burdens + commitment/delegation
         structure.
      2. Creating the initial world w₀: all obligations PENDING, all actors
         ACTIVE.
      3. Expanding the reachability relation R by BFS up to horizon steps,
         applying the following transition rules at each world w:

         Rule T1 — DISCHARGE:
           For each PENDING obligation O held by an ACTIVE actor A,
           add an edge w → w' where w' is identical to w except
           obligation O is DISCHARGED. This models the actor performing
           the obligated action. AM-102: suppressed if an active embargo
           held by A covers O's for_action (el_engine._embargo_coverage(),
           the engine's Step 5 rule). AM-113: not for an obligation with
           discharged_by — only its event discharges it, whoever emits
           it (T5 for a gated emitting action, T11 otherwise); T1 raises
           no event (the P6a cascade, which raised the discharged_by
           event on discharge, is retired).

         Rule T2 — DEADLINE EXPIRY:
           If w.step - activated_at >= desc.deadline_steps and O is
           still PENDING, add an edge w → w'' where O is VIOLATED. This
           models the obligation breaching its deadline. activated_at is
           the step O became PENDING (w.activation_steps; 0 for an
           obligation PENDING at w0) — AM-99a, previously counted from
           step 0 even for obligations P6a activated later.
           AM-105: the same edge activates (WAITING → PENDING) every
           burden a ViolationResponse creates from O
           (violation_activation). AM-109: the violated world continues
           (it is expanded below the horizon like any other); O stays
           VIOLATED. Before AM-109 it was terminal unless it activated a
           response-created burden.
           AM-108: only for an obligation whose deadline has an
           elapsed-time magnitude (enforceable_deadlines); the engine never
           clock-violates any other.
           AM-110: with deadline_scale k, desc.deadline_steps is
           ceil(d / k) for those deadlines, and the label names both the
           scaled and the unscaled deadline.

         Rule T2b — EPISODE CONCLUSION (AM-108):
           If O is PENDING, eventual, has no enforceable deadline, and an
           opted-in satisfaction group (on_objective_achieved) has
           concluded around it — every other member DISCHARGED or
           SUPERSEDED (all_discharged), or one (any_discharged) — add an
           edge to the same step where O is VIOLATED, labelled
           "violate:O (episode concluded)". Mirrors the engine's
           check_live_violations() / _owning_group_concluded() (DN_010
           option b). Same AM-105 activation as T2; the violated world
           continues (AM-109).

         Rule T3 — TICK (time passes):
           Add an edge w → w_tick where step increments by 1 and all
           PENDING obligations remain PENDING. This allows the model to
           represent legitimate delay before discharge.

         Rule T4 — REVOCATION (delegation):
           For each revocable Delegation transferring a direct burden,
           add an edge flipping that delegation's state from "active" to
           "revoked" — mirroring revoke_delegation() (el_engine.py):
           the burden's effective holder resolves back to the delegator
           wherever it is read (T1's discharge check, its discharge
           label, and strict_burden_blocks()), rather than flipping the
           delegate's ActorStatus globally (that would incorrectly
           affect every other obligation the delegate separately holds
           — see docs/kripke_transition_rules_reference.md's 2026-09-12 T4 investigation
           finding). AM-81 (2026-09-14) — implemented in hybrid mode
           only (build_kripke_from_runtime()); NOT implemented in this
           static/pre-exec builder, same hybrid-only gap T5's Embargo
           guard and T7/T8 also have here. Scoped to `transfers_burden`
           Delegations only; `transfers_token_group` is out of scope.

         Rule T10 — REINSTATEMENT (delegation):
           The reverse of T4: for each revocable Delegation transferring
           a direct burden whose delegation state is currently "revoked"
           in w, add an edge flipping that delegation's state back to
           "active" — mirroring reinstate_delegation() (el_engine.py):
           the burden's effective holder resolves back to the delegate
           (desc.holder) wherever it is read. Closes the one-way gap T4
           deliberately left open. AM-84 (2026-09-14) — implemented in
           hybrid mode only (build_kripke_from_runtime()); NOT
           implemented in this static/pre-exec builder, same hybrid-only
           gap T4/T5/T7/T8/T9 also have here. Same scope as T4:
           `transfers_burden` Delegations only.

         Rule T5 — EXERCISE (§7.8.8.2/§7.8.8.3 permit-occurrence):
           For each ACTIVE Permit P with a for_action held by an ACTIVE
           actor A, add an edge w → w' where w' is identical to w except
           P's for_action is added to occurred_actions. Unlike T1, the
           Permit token's own state does NOT transition — a Permit is a
           standing grant (§6.4.5), not consumed by being exercised.
           AM-99b: if the exercised action emits an event, WAITING
           obligations triggered_by it become PENDING on the same edge —
           gated actions fire their events here, not through T11, as the
           engine fires Step 7c after its Step 6 permit check. AM-113:
           the event also discharges every PENDING obligation whose
           discharged_by it is, whoever holds it (with P6b); a
           discharged_by event that discharges nothing is not fired (as
           T11). Rule T6 (gated discharge, obligations without
           discharged_by) likewise fires its action's emitted event.
           AM-101: suppressed while a strict obligation is PENDING with an
           ACTIVE holder (the T3 condition), unless the exercised action
           discharges a PENDING burden (a destroy effect or matching
           for_action for one the permit holder holds, or emitting its
           discharged_by event, whoever holds it — AM-113) — the engine's
           Step 3.5 guard and its Step 3 `dischargeable` exemption. Embargo guard: an active embargo
           held by the permit holder that covers the action, per
           el_engine._embargo_coverage() (AM-102).

         Rule T9 — TRANSFER (§6.4.7/§7.8.7 DeonticEffect(transfer)):
           For each Burden-kind `transfer` DeonticEffect whose `from_role`
           and `to_role` each resolve to exactly one live actor, if the
           token's current effective holder is that from-actor and the
           from-actor is ACTIVE and the carrying Action hasn't already
           occurred in w, add an edge w → w' where w' is identical to w
           except the obligation's holder is reassigned (via
           `holder_overrides`, not obligation_states) to the to-actor and
           the Action is added to occurred_actions. Formal-verification
           counterpart to the already-live engine effect (el_engine.py,
           `elif op == "transfer":`) — Layer 3 is unaffected. AM-82
           (2026-09-14) — implemented in hybrid mode only
           (`build_kripke_from_runtime()`); NOT implemented in this
           static/pre-exec builder, same hybrid-only gap T4/T7/T8 also
           have here.

         Rule T11 — EVENT FIRING (action-emitted triggers, AM-99a):
           For each event that some WAITING obligation is triggered_by and
           that an eligible action emits (see _build_event_firing_index:
           has `emits`, no `requires_permit`, not a discharging action),
           if that action has not already occurred in w, add an edge
           w → w' where every WAITING obligation triggered_by the event
           becomes PENDING (activation step recorded) and the action is
           added to occurred_actions. No step advance. AM-113: the same
           edge discharges every PENDING obligation whose discharged_by
           is the event, whoever holds it (with P6b), labelled
           "discharge:O via action (event)"; a discharged_by event
           fires only when it discharges something. Suppressed while a
           strict obligation is PENDING with an ACTIVE holder — the same
           condition as T3, mirroring the engine's Step 3.5 guard —
           unless the firing discharges something (AM-113). AM-102:
           suppressed when every ACTIVE actor holds an active embargo
           covering the action (any actor may perform an ungated action
           in the engine; Step 5 refuses only the embargoed one). Verifier
           counterpart of the engine's Step 7c (_activate_triggered_tokens(),
           el_engine.py). The hybrid builder has its own T11 (AM-99b),
           which also activates pending Permits/Embargoes.

    Parameters
    ----------
    model   : parsed EnterpriseSpec (output of el_parser.parse)
    horizon : maximum number of steps to expand (default 10)
    deadline_scale : AM-110 — deadline scale factor k (default 1, unscaled).
              Every enforceable deadline d becomes ceil(d / k): one step
              stands for k unscaled steps. Stated per build and reported on
              the model and every verdict; see suggest_deadline_scale().

    Returns
    -------
    KripkeModel with all worlds, edges, propositions, and descriptors populated.
    """
    _check_deadline_scale(deadline_scale)  # AM-110
    descriptors = _build_obligation_descriptors(model)
    violation_activation = _build_violation_activation_index(model, descriptors)  # AM-105
    enforceable_deadlines = _build_enforceable_deadlines(model)  # AM-108
    descriptors, unscaled_deadlines = _scale_deadlines(  # AM-110
        descriptors, enforceable_deadlines, deadline_scale)
    conclusion_index = _build_conclusion_index(model)  # AM-108 — T2b
    permit_descriptors = _build_permit_descriptors(model)
    embargo_inhibition_index = _build_embargo_inhibition_index(model)
    general_embargoes = _build_general_embargoes(model)  # AM-102
    permit_requirement_index = _build_permit_requirement_index(model)
    embargo_holder_index = _build_embargo_holder_index(model)
    group_index = _build_group_index(model)
    any_discharged_groups = _build_any_discharged_groups(model)
    claim_evaluations = _build_claim_evaluations(model)  # AM-61 — see DN_003
    event_firing_index = _build_event_firing_index(  # AM-99a — Rule T11
        model, descriptors, permit_requirement_index)
    action_emits_index = _build_action_emits_index(model)  # AM-99b — T5/T6
    action_destroys_index = _build_action_destroys_index(model)  # AM-101 — T5
    for_action_of = {oid: d.for_action for oid, d in descriptors.items()}  # AM-101
    discharge_events = {d.fires_event for d in descriptors.values() if d.fires_event}
    satisfaction_conditions = _build_satisfaction_conditions(model)
    # AM-114: performers restricted to role fillers, from the spec's `fills`
    # statements. Transitional: a spec with none stays unrestricted.
    static_actor_roles: Optional[Dict[str, Set[str]]] = None
    for actor, role in role_fillers(model):
        static_actor_roles = static_actor_roles or {}
        static_actor_roles.setdefault(actor, set()).add(role)
    may_perform = _role_performer_check(model, static_actor_roles)
    # AM-115: a declaration Action (declares_violation_of) is made through
    # el_engine.declare_violation(), outside the model; T5 never exercises it.
    declaration_actions = _declaration_action_names(model)

    # A permit/embargo-only spec (no burdens) must not hit the trivial-model
    # path below — T5 (Exercise) still needs to generate occurrence edges for
    # it. The trivial branch itself does not yet wire permit_descriptors in
    # (that lands with T5 in the main BFS path); this guard only ensures such
    # a spec falls through to that path instead of short-circuiting here.
    if not descriptors and not permit_descriptors:
        # No obligations found — return trivial model
        w0_obligs = frozenset()
        w0_actors = frozenset()
        w0 = World(
            obligation_states=w0_obligs,
            actor_states=w0_actors,
            occurred_actions=frozenset(),
            step=0,
        )
        props = {w0: _build_propositions(w0, satisfaction_conditions)}
        props[w0].add("all_discharged")  # vacuously true
        return KripkeModel(
            initial=w0,
            worlds={w0},
            edges={},
            propositions=props,
            labels={},
            obligation_descriptors={},
            horizon=horizon,
            group_index=group_index,
            satisfaction_conditions=satisfaction_conditions,
            deadline_scale=deadline_scale,
        )

    # Collect all actors appearing in any chain, plus every Permit holder
    # (T5 needs holders present in current_actors from w0 onward, the same
    # way T1 needs burden holders present).
    all_actors: Set[str] = set()
    for desc in descriptors.values():
        all_actors.update(desc.chain)
    for pdesc in permit_descriptors.values():
        all_actors.add(pdesc.holder)
    # AM-114: every stated role filler is an actor (a T11 performer), even
    # one that holds nothing.
    all_actors.update(static_actor_roles or {})

    # Build initial world: obligations with triggered_by start WAITING (trigger
    # not yet fired), as do burdens a ViolationResponse creates (AM-105,
    # violation_activation — waiting on the violation); obligations that are any_discharged-group members with an
    # associated structured Evaluation (accept/reject) start CLAIMABLE
    # (AM-61 — see DN_003); all others start PENDING.
    # All actors start ACTIVE.
    # A pool member is CLAIMABLE if it belongs to an any_discharged group
    # in which at least one member has an associated structured Evaluation
    # (AM-61 — see DN_003). The offer is to the whole pool,
    # not gated per-member: all siblings start CLAIMABLE together, and C1
    # resolves exactly one to PENDING (the accepting holder) while lapsing
    # the rest. Requiring the group to have >=1 claim Evaluation keeps
    # ordinary any_discharged groups (no Evaluations, e.g.
    # specialist_pool_scenario.el) on the existing PENDING/active path with
    # no behaviour change — confirmed by the unchanged full test suite.
    claimable_group_members: Set[str] = set()
    for group_name, group_members in group_index.items():
        if group_name not in any_discharged_groups:
            continue
        if any(m in claim_evaluations for m in group_members):
            claimable_group_members.update(group_members)

    def _initial_obligation_state(oid: str, desc: Any) -> "ObligationState":
        if oid in claimable_group_members:
            return ObligationState.CLAIMABLE
        if desc.triggered_by or oid in violation_activation:  # AM-105
            return ObligationState.WAITING
        return ObligationState.PENDING

    init_obligs = {
        oid: _initial_obligation_state(oid, desc)
        for oid, desc in descriptors.items()
    }
    init_actors = {actor: ActorStatus.ACTIVE for actor in all_actors}
    w0 = _make_world(init_obligs, init_actors, occurred_actions=frozenset(), step=0)

    def embargo_blocks(actor: Optional[str], action: Optional[str]) -> bool:
        """AM-102: True iff an active embargo held by `actor` covers
        `action` (el_engine._embargo_coverage(), as the engine's Step 5).
        Static builder: spec-declared state, holder from `holds` only."""
        for embargo_name in embargo_inhibition_index.get(action, []) + general_embargoes:
            e_state, e_holder = embargo_holder_index.get(embargo_name, (None, None))
            if e_state == "active" and e_holder == actor:
                return True
        return False

    # BFS expansion
    worlds: Set[World]                       = {w0}
    edges: Dict[World, Set[World]]           = {}
    labels: Dict[Tuple[World, World], str]   = {}
    queue: deque[World]                      = deque([w0])

    _iter_count = 0
    while queue:
        w = queue.popleft()
        _iter_count += 1
        current_obligs = w.obligation_dict()
        current_actors = w.actor_dict()
        current_occurred = w.occurred_actions

        successors_for_w: Set[World] = set()

        # ── Rule T1: DISCHARGE (one obligation per transition) ────────────────
        for oid, desc in descriptors.items():
            if desc.fires_event:
                continue  # AM-113: discharged only by its event (T5/T11)
            if desc.for_action and desc.for_action in permit_requirement_index:
                continue  # gated — T6 handles this obligation's discharge, not T1
            if current_obligs.get(oid) != ObligationState.PENDING:
                continue
            if current_actors.get(desc.holder) != ActorStatus.ACTIVE:
                continue
            if not may_perform(desc.holder, desc.for_action):  # AM-114
                continue
            # AM-102: the holder performs for_action, and the engine's Step 5
            # refuses it if an active embargo the holder holds covers it.
            if embargo_blocks(desc.holder, desc.for_action):
                continue

            # Holder discharges this obligation
            new_obligs = dict(current_obligs)
            new_obligs[oid] = ObligationState.DISCHARGED

            # AM-113: no P6a here — a burden with discharged_by is not
            # discharged by T1, so this discharge raises no event.
            new_activation = dict(w.activation_steps)
            _supersede_siblings(oid, new_obligs, group_index, any_discharged_groups)

            w_prime = _make_world(new_obligs, current_actors, current_occurred,
                                  activation_steps=new_activation, step=w.step)
            label   = f"discharge:{oid} by {desc.holder}"

            if w_prime not in worlds:
                worlds.add(w_prime)
                if w_prime.step < horizon:
                    queue.append(w_prime)

            edges.setdefault(w, set()).add(w_prime)
            labels[(w, w_prime)] = label
            successors_for_w.add(w_prime)

        # ── Rule C1: CLAIM (AM-61 — see DN_003) ─────────────────
        # For each CLAIMABLE obligation O held by an ACTIVE actor A, if a
        # structured Evaluation exists with by=A, target_token=O's token,
        # result_code='accept', add an edge w -> w' where O transitions
        # CLAIMABLE -> PENDING (now genuinely live — existing T1/P6b then
        # apply exactly as for any other PENDING obligation) and every
        # sibling in the same any_discharged group still CLAIMABLE
        # transitions to LAPSED (claim-time exclusivity — distinct from
        # P6b's SUPERSEDED, which fires on a peer's DISCHARGE, not claim;
        # see DN_003 §5.3's rejected-vs-lapsed distinction). A reject
        # Evaluation is deliberately a no-op here — the obligation remains
        # CLAIMABLE, still available to the rest of the pool.
        for oid, desc in descriptors.items():
            if current_obligs.get(oid) != ObligationState.CLAIMABLE:
                continue
            if current_actors.get(desc.holder) != ActorStatus.ACTIVE:
                continue
            # AM-114: a claimant must be able to perform for_action, as in
            # el_engine.claim(); the claim itself does not perform it.
            if not may_perform(desc.holder, desc.for_action):
                continue

            evals = claim_evaluations.get(oid, [])
            accepted = any(
                getattr(ev, "result_code", None) == "accept"
                and _obj_name(getattr(ev, "evaluator", None)) == desc.holder
                for ev in evals
            )
            if not accepted:
                continue

            new_obligs = dict(current_obligs)
            new_obligs[oid] = ObligationState.PENDING

            for group_name, group_members in group_index.items():
                if group_name not in any_discharged_groups:
                    continue
                if oid not in group_members:
                    continue
                for sibling_oid in group_members:
                    if sibling_oid == oid:
                        continue
                    if new_obligs.get(sibling_oid) == ObligationState.CLAIMABLE:
                        new_obligs[sibling_oid] = ObligationState.LAPSED

            w_prime = _make_world(new_obligs, current_actors, current_occurred,
                                  activation_steps=w.activation_steps, step=w.step)
            label = f"claim:{oid} by {desc.holder}"

            if w_prime not in worlds:
                worlds.add(w_prime)
                if w_prime.step < horizon:
                    queue.append(w_prime)

            edges.setdefault(w, set()).add(w_prime)
            labels[(w, w_prime)] = label
            successors_for_w.add(w_prime)

        # ── Rule T2: DEADLINE VIOLATION, and T2b: EPISODE CONCLUSION ───────────
        for oid, desc in descriptors.items():
            if current_obligs.get(oid) != ObligationState.PENDING:
                continue
            if oid in enforceable_deadlines:
                # T2. AM-99a: deadline counted from the step this obligation
                # became PENDING (0 unless activated later by P6a), not from 0.
                activated_at = dict(w.activation_steps).get(oid, 0)
                if w.step - activated_at < desc.deadline_steps:
                    continue
                violation_label = f"violate:{oid} (deadline={desc.deadline_steps} steps)"
                if deadline_scale != 1:  # AM-110
                    violation_label = (
                        f"violate:{oid} (deadline={desc.deadline_steps} steps "
                        f"at k={deadline_scale}; {unscaled_deadlines[oid]} unscaled)")
            else:
                # T2b (AM-108): no enforceable deadline — the engine violates
                # an eventual one only when its opted-in episode concludes
                # around it (check_live_violations(), DN_010 option b).
                if (desc.discharge_mode != "eventual"
                        or not _episode_concluded(conclusion_index, oid, current_obligs)):
                    continue
                violation_label = f"violate:{oid} (episode concluded)"

            new_obligs = dict(current_obligs)
            new_obligs[oid] = ObligationState.VIOLATED
            # AM-105: the violation activates the burdens its responses create.
            new_activation = dict(w.activation_steps)
            _activate_on_violation(
                violation_activation, oid, new_obligs, new_activation, w.step)

            w_viol  = _make_world(new_obligs, current_actors, current_occurred,
                                  activation_steps=new_activation, step=w.step)
            label   = violation_label

            if w_viol not in worlds:
                worlds.add(w_viol)
                # AM-109: a violated world continues, as in the engine (a
                # violation stops nothing else). Before AM-109 it was
                # terminal — a dead end that made every other still-PENDING
                # obligation's AF fail — unless (AM-105) the edge activated
                # a response-created burden.
                if w_viol.step < horizon:
                    queue.append(w_viol)
            edges.setdefault(w, set()).add(w_viol)
            labels[(w, w_viol)] = label
            successors_for_w.add(w_viol)

        # ── Rule T3: TICK (time passes, nothing yet discharged) ───────────────
        # TICK is available only when:
        #   (a) at least one PENDING obligation has discharge_mode == 'eventual'
        #       (there is something that legitimately may be delayed), AND
        #   (b) NO PENDING strict obligation has an ACTIVE holder
        #       (a strict obligation that CAN be discharged right now MUST be —
        #        time may not pass while the holder is able to act).
        #
        # This ensures strict obligations are always discharged before any tick
        # can occur, even when other eventual obligations are also pending.
        # Consequence: once all strict obligations are discharged (or their
        # holder is inactive), time can tick freely for the eventual ones.
        if w.step < horizon:
            has_eventual_pending = any(
                current_obligs.get(oid) == ObligationState.PENDING
                and descriptors[oid].discharge_mode == "eventual"
                for oid in descriptors
            )
            has_strict_pending_dischargeable = any(
                current_obligs.get(oid) == ObligationState.PENDING
                and descriptors[oid].discharge_mode == "strict"
                and current_actors.get(descriptors[oid].holder) == ActorStatus.ACTIVE
                for oid in descriptors
            )
            if has_eventual_pending and not has_strict_pending_dischargeable:
                w_tick = _make_world(current_obligs, current_actors, current_occurred,
                                     activation_steps=w.activation_steps, step=w.step + 1)
                label  = "tick (time passes)"

                if w_tick not in worlds:
                    worlds.add(w_tick)
                    queue.append(w_tick)

                edges.setdefault(w, set()).add(w_tick)
                labels[(w, w_tick)] = label
                successors_for_w.add(w_tick)

        # Same condition as T3's has_strict_pending_dischargeable; shared by
        # T5 and T11 (AM-101).
        strict_blocks = any(
            current_obligs.get(oid) == ObligationState.PENDING
            and d.discharge_mode == "strict"
            and current_actors.get(d.holder) == ActorStatus.ACTIVE
            for oid, d in descriptors.items()
        )
        pending_holders = [
            (oid, d.holder) for oid, d in descriptors.items()
            if current_obligs.get(oid) == ObligationState.PENDING
        ]

        # ── Rule T5: EXERCISE (Permit occurrence) ──────────────────────────────
        for permit_id, pdesc in permit_descriptors.items():
            if pdesc.for_action is None:
                continue
            if pdesc.for_action in declaration_actions:  # AM-115
                continue
            if current_actors.get(pdesc.holder) != ActorStatus.ACTIVE:
                continue
            if not may_perform(pdesc.holder, pdesc.for_action):  # AM-114
                continue
            # AM-101 strict guard, mirroring the engine's Step 3.5: while a
            # strict burden is actionable, an exercise is refused unless its
            # action discharges some burden the permit holder holds (the
            # engine's Step 3 `dischargeable`); T1/T6 draw that discharge.
            if strict_blocks and not _discharges_any(
                pdesc.for_action, pdesc.holder, pending_holders, for_action_of,
                descriptors, action_emits_index, action_destroys_index,
            ):
                continue
            # Every permit the action requires, held by this holder: the
            # engine's Step 6, read as T6 reads it (permit_descriptors is
            # already filtered to active permits).
            if not all(
                permit_descriptors.get(p) is not None
                and permit_descriptors[p].holder == pdesc.holder
                for p in permit_requirement_index.get(pdesc.for_action, [])
            ):
                continue
            if pdesc.for_action in current_occurred:
                # Already occurred in this world — mirrors T1's implicit
                # "not PENDING → skip" guard: nothing left for this rule to
                # establish, so don't add a self-loop edge.
                continue

            # Embargo guard (§6.4.6): suppress this edge if the Permit's
            # for_action is inhibited by an Embargo that is ACTIVE and held
            # by the SAME holder as the Permit — mirrors el_reasoner.
            # can_perform()'s actor-scoped held_token_names check
            # (el_reasoner.py:367-371, 404-406; verified verbatim, not
            # inferred), not a token-to-token Permit↔Embargo relationship
            # (no such construct exists in the grammar; see
            # _build_embargo_inhibition_index's docstring).
            #
            # Single-domain-scope limitation: this guard cannot reason about
            # Permit/Embargo pairs that span domains in a federation, because
            # domain_scope does not exist on bare DeonticToken today — see
            # "Permit/Embargo missing domain scope (§7.8.8.2/§7.8.8.3 gap)"
            # in docs/CONCEPTS_INDEX.md. Correct only within a single domain;
            # do not assume it generalises to federated Permit/Embargo pairs.
            if embargo_blocks(pdesc.holder, pdesc.for_action):  # AM-102
                continue

            new_occurred = current_occurred | {pdesc.for_action}
            # AM-99b — fire the exercised action's emitted event (see the
            # T5 docstring above). AM-113: the event also discharges every
            # PENDING burden whose discharged_by it is, whoever holds it.
            new_obligs = dict(current_obligs)
            new_activation = dict(w.activation_steps)
            event = action_emits_index.get(pdesc.for_action)
            if event:
                fired = _discharge_by_event(descriptors, event, new_obligs)
                for d_oid in fired:
                    _supersede_siblings(d_oid, new_obligs, group_index, any_discharged_groups)
                # A discharged_by event that discharges nothing is not fired
                # (see the T11 comment below).
                if fired or event not in discharge_events:
                    _activate_waiting(descriptors, event, new_obligs, new_activation, w.step)
            w_prime = _make_world(new_obligs, current_actors, new_occurred,
                                  activation_steps=new_activation, step=w.step)
            label   = f"exercise:{permit_id} → {pdesc.for_action}"

            if w_prime not in worlds:
                worlds.add(w_prime)
                if w_prime.step < horizon:
                    queue.append(w_prime)

            edges.setdefault(w, set()).add(w_prime)
            labels[(w, w_prime)] = label
            successors_for_w.add(w_prime)

        # ── Rule T6: EXAMINE (Burden discharge gated on requires_permit) ───────
        # AM-99b: the gated action's own emitted event fires (engine Step
        # 7c after Step 6); AM-113: it also discharges the PENDING burdens
        # whose discharged_by it is, and a burden with discharged_by is not
        # discharged here (only its event discharges it). Known limitation, matching current data
        # exactly (verified 2026-08-18): no P6b (any_discharged sibling
        # suppression) here, unlike T1. Safe today because no gated Burden
        # is an any_discharged group member. Would need extending if one is.
        for oid, desc in descriptors.items():
            if current_obligs.get(oid) != ObligationState.PENDING:
                continue
            if not desc.for_action or desc.for_action not in permit_requirement_index:
                continue  # not gated — T1 already handled this case
            if desc.fires_event:
                continue  # AM-113: discharged only by its event (T5/T11)
            if current_actors.get(desc.holder) != ActorStatus.ACTIVE:
                continue
            if not may_perform(desc.holder, desc.for_action):  # AM-114
                continue

            required = permit_requirement_index[desc.for_action]
            all_active = all(
                permit_descriptors.get(p) is not None
                and permit_descriptors[p].holder == desc.holder
                # active-state already filtered into permit_descriptors at build time
                for p in required
            )
            if not all_active:
                continue

            # Embargo guard (§6.4.6), mirroring T5's Exercise guard above:
            # suppress discharge if the gated action is inhibited by an
            # Embargo that is ACTIVE and held by the SAME holder as the
            # Burden — actor-scoped, same rationale/limitations as T5's
            # guard (single-domain-scoped; see that block's comment).
            if embargo_blocks(desc.holder, desc.for_action):  # AM-102
                continue

            new_obligs = dict(current_obligs)
            new_obligs[oid] = ObligationState.DISCHARGED
            new_occurred = current_occurred | {desc.for_action}
            new_activation = dict(w.activation_steps)
            event = action_emits_index.get(desc.for_action)
            if event:  # AM-113: the action's event discharges as it activates
                fired = _discharge_by_event(descriptors, event, new_obligs)
                if fired or event not in discharge_events:
                    _activate_waiting(descriptors, event, new_obligs, new_activation, w.step)
            w_prime = _make_world(new_obligs, current_actors, new_occurred,
                                  activation_steps=new_activation, step=w.step)
            label   = f"examine:{oid} → {desc.for_action}"

            if w_prime not in worlds:
                worlds.add(w_prime)
                if w_prime.step < horizon:
                    queue.append(w_prime)

            edges.setdefault(w, set()).add(w_prime)
            labels[(w, w_prime)] = label
            successors_for_w.add(w_prime)

        # ── Rule T11: EVENT FIRING (action-emitted triggers, AM-99a) ─────────
        # Hybrid counterpart in build_kripke_from_runtime() (AM-99b).
        # AM-113: the firing discharges every PENDING burden whose
        # discharged_by is the event, whoever holds it. Same strict guard as
        # T3 (strict_blocks, computed above T5) for a firing that discharges
        # nothing: a no-progress action the engine's Step 3.5 blocks while a
        # strict burden is actionable. A firing that discharges is progress.
        for event, actions in event_firing_index.items():
            targets = [
                oid for oid, d in descriptors.items()
                if d.triggered_by == event
                and current_obligs.get(oid) == ObligationState.WAITING
            ]
            discharges = [
                oid for oid, d in descriptors.items()
                if d.fires_event == event
                and current_obligs.get(oid) == ObligationState.PENDING
            ]
            if not targets and not discharges:
                continue
            if strict_blocks and not discharges:
                continue
            # A discharged_by event fires only when it discharges something.
            # The engine also lets it activate its dependents with nothing
            # to discharge (e.g. recordRefusal before any refusal); that is
            # not modelled — see CONCEPTS_INDEX, "Emitting a discharged_by
            # event with nothing to discharge is unmodelled".
            if not discharges and event in discharge_events:
                continue
            for action_name in actions:
                if action_name in current_occurred:
                    continue  # already occurred on this path — as T5
                # AM-102: an ungated action may be performed by any actor in
                # the engine; Step 5 refuses it only for an actor holding a
                # covering embargo, so the edge goes only if every actor does.
                # AM-114: performers are the ACTIVE actors filling a role
                # that declares the action.
                if all(embargo_blocks(a, action_name)
                       for a, st in current_actors.items()
                       if st == ActorStatus.ACTIVE and may_perform(a, action_name)):
                    continue

                new_obligs = dict(current_obligs)
                new_activation = dict(w.activation_steps)
                for oid in _discharge_by_event(descriptors, event, new_obligs):
                    _supersede_siblings(oid, new_obligs, group_index, any_discharged_groups)
                _activate_waiting(descriptors, event, new_obligs, new_activation, w.step)
                new_occurred = current_occurred | {action_name}
                w_prime = _make_world(new_obligs, current_actors, new_occurred,
                                      activation_steps=new_activation, step=w.step)
                label   = (f"discharge:{'+'.join(discharges)} via {action_name} ({event})"
                           if discharges else f"fire:{event} via {action_name}")

                if w_prime not in worlds:
                    worlds.add(w_prime)
                    if w_prime.step < horizon:
                        queue.append(w_prime)

                edges.setdefault(w, set()).add(w_prime)
                labels[(w, w_prime)] = label
                successors_for_w.add(w_prime)

    print(f"[Kripke] Converged in {_iter_count} iterations")

    # Build proposition sets for every world
    propositions = {w: _build_propositions(w, satisfaction_conditions) for w in worlds}

    return KripkeModel(
        initial=w0,
        worlds=worlds,
        edges=edges,
        propositions=propositions,
        labels=labels,
        obligation_descriptors=descriptors,
        horizon=horizon,
        group_index=group_index,
        satisfaction_conditions=satisfaction_conditions,
        violation_activation=violation_activation,
        enforceable_deadlines=enforceable_deadlines,
        deadline_scale=deadline_scale,  # AM-110
        unscaled_deadlines=unscaled_deadlines,
    )


# ══════════════════════════════════════════════════════════════════════════════
# §C.4  —  Action recommendation dataclass
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class ActionRecommendation:
    """
    §C.4: The result of evaluating one available action from a given world.

    An action corresponds to a single transition w → w' in the Kripke model.
    The recommendation scores it by expected future utility — the mean utility
    over all worlds reachable from the successor state w'. This captures the
    quality of the entire future opened up by taking the action, not just the
    immediate outcome.

    Attributes
    ----------
    rank                   : 1 = best available action from the current world
    action_label           : transition label (e.g. "discharge:seekConsentObligation
                             by AIDiagnosticAgent")
    successor_world        : world reached by taking this action
    immediate_utility      : utility(successor_world) — the one-step outcome
    expected_future_utility: mean utility over all worlds reachable from
                             successor_world — the long-run quality of this choice
    """
    rank: int
    action_label: str
    successor_world: World
    immediate_utility: float
    expected_future_utility: float

    def render(self) -> str:
        marker = "★" if self.rank == 1 else f" {self.rank}"
        obl_str = ", ".join(
            f"{k}={v.name}" for k, v in sorted(self.successor_world.obligation_states)
        )
        return (
            f"  [{marker}] {self.action_label}\n"
            f"       → {self.successor_world}\n"
            f"       immediate utility    : {self.immediate_utility:+.3f}\n"
            f"       expected future util : {self.expected_future_utility:+.3f}"
        )


@dataclass
class BellmanStep:
    """
    One step along the Bellman-optimal path (Level 3, §C.4).

    Attributes
    ----------
    action_label     : transition label ("discharge:X by Y")
    successor_world  : world reached by this action
    immediate_reward : r(w → successor_world) = utility(successor_world)
    v_star           : V*(successor_world) — Bellman-optimal value of successor
    q_value          : Q(w, action) = immediate_reward + γ · V*(successor_world)
    """
    action_label: str
    successor_world: World
    immediate_reward: float
    v_star: float
    q_value: float


# ══════════════════════════════════════════════════════════════════════════════
# Verdict dataclass — structured output from modal checks
# ══════════════════════════════════════════════════════════════════════════════

@dataclass
class ObligationVerdict:
    """
    The result of a modal operator check on a single obligation.

    Attributes
    ----------
    obligation_id      : burden name from DSL
    obligation_text    : natural-language obligation text
    modal_operator     : "AF" (obligation), "EF" (permission), or
                         RESPONSE_OPERATOR (bounded response property,
                         triggered obligations in static models, AM-99a)
    satisfied          : True iff the modal property holds from the initial world
                         (for RESPONSE_OPERATOR: from every in-horizon PENDING world)
    status             : None, or NOT_TRIGGERED_WITHIN_HORIZON /
                         NOT_RESOLVED_WITHIN_HORIZON — never with satisfied=True
    worlds_checked     : total worlds in the model (gives a sense of model size)
    counterexample_path: for AF, the path that never discharges (if not satisfied)
    witness_path       : for EF, the shortest path that discharges (if satisfied)
    holder             : actor currently holding the obligation
    chain              : full delegation chain [root → holder]
    deadline_scale     : AM-110 — the model's deadline scale factor k; path
                         steps are scaled steps, each k unscaled steps
    """
    obligation_id: str
    obligation_text: str
    modal_operator: str          # "AF" or "EF"
    satisfied: bool
    worlds_checked: int
    holder: str
    chain: List[str]
    counterexample_path: Optional[List[Tuple[World, str]]] = None
    witness_path: Optional[List[Tuple[World, str]]] = None
    status: Optional[str] = None
    deadline_scale: int = 1  # AM-110

    def __post_init__(self) -> None:
        if self.status is not None and self.satisfied:
            raise ValueError(
                f"'{self.status}' must never be reported as satisfied "
                f"({self.obligation_id})"
            )

    def render(self) -> str:
        verdict_sym = "✓" if self.satisfied else "✗"
        verdict_str = "SATISFIED" if self.satisfied else "NOT SATISFIED"

        lines = [
            "─" * 60,
            f"{verdict_sym} {self.modal_operator} — {verdict_str}",
            "─" * 60,
            f"  Obligation : '{self.obligation_text}'",
            f"  Burden ID  : {self.obligation_id}",
            f"  Holder     : {self.holder}",
        ]
        if self.chain:
            lines.append(f"  Chain      : {' → '.join(self.chain)}")
        lines.append(f"  Worlds     : {self.worlds_checked} explored")
        if self.deadline_scale != 1:  # AM-110
            lines.append(f"  Deadlines  : scaled, k={self.deadline_scale} "
                         f"(one step = {self.deadline_scale} unscaled steps)")

        if self.modal_operator == RESPONSE_OPERATOR:
            if self.status is not None:
                lines.append(
                    f"  Verdict    : {self.status} — the bounded response "
                    "property cannot be established (NOT satisfied)."
                )
            elif self.satisfied:
                lines.append(
                    "  Verdict    : Whenever the obligation becomes pending "
                    "within the horizon, it WILL be discharged on every path "
                    "(bounded response property satisfied)."
                )
            else:
                lines.append(
                    "  Verdict    : Once pending, the obligation CANNOT be "
                    "guaranteed to discharge — at least one path avoids it "
                    "(bounded response property violated)."
                )
                if self.counterexample_path:
                    lines.append("  Counterexample path:")
                    for world, label in self.counterexample_path:
                        lines.append(f"    {world}  [{label}]")

        elif self.modal_operator == "AF":
            if self.satisfied:
                lines.append(
                    "  Verdict    : Obligation WILL be discharged on every "
                    "possible future path (§C.2 AF satisfied)."
                )
            else:
                lines.append(
                    "  Verdict    : Obligation CANNOT be guaranteed to discharge — "
                    "at least one path avoids it (§C.2 AF violated)."
                )
                if self.counterexample_path:
                    lines.append("  Counterexample path:")
                    for world, label in self.counterexample_path:
                        lines.append(f"    {world}  [{label}]")

        else:  # EF
            if self.satisfied:
                lines.append(
                    "  Verdict    : Obligation CAN be discharged on at least one "
                    "path — permission verified (§C.2 EF satisfied)."
                )
                if self.witness_path:
                    lines.append("  Witness path:")
                    for world, label in self.witness_path:
                        lines.append(f"    {world}  [{label}]")
            else:
                lines.append(
                    "  Verdict    : No path exists on which this obligation is "
                    "discharged — effectively prohibited."
                )

        return "\n".join(lines)


# ══════════════════════════════════════════════════════════════════════════════
# Hybrid mode bridge: Layer 3 (Runtime/WorldState) → Layer 4 (Kripke)
# ══════════════════════════════════════════════════════════════════════════════

def _is_standing_affiliation(principal_name: str, agent: Any) -> bool:
    """Mirrors el_reasoner.py's helper of the same name (duplicated, not
    imported — same Layer 3/4 no-cross-import convention
    _find_action_for_burden already follows). See that copy's docstring
    for the full rationale (AM-50)."""
    return not any(
        _obj_name(entry.delegator) == principal_name
        for entry in getattr(agent, "delegated_from", None) or ()
    )


def _delegation_chain_for_token(spec: Any, token_name: str, holder: str) -> List[str]:
    """Walk Delegation back-links to build [root, …, holder] for a token,
    then extend further back through any one-sided principal_of standing
    affiliation (AM-50) — e.g. GPPractice → GPClinician in
    referral_scenario.el, a structural relationship with no matching
    Delegation.burden, otherwise invisible to this walk. Paired
    principal_of+delegated_from relationships are NOT added here (see
    _is_standing_affiliation) — parent.setdefault() below means a
    Delegation-derived entry always wins if one already exists for that
    node.

    A Delegation matches a token via EITHER of its two mutually-exclusive
    transfer fields (V-NEW-10): a direct `burden` reference, or the token's
    membership in `token_group`'s member list (§6.4.2/§7.8.7 NOTE).

    The `token_group` match is guarded (AM-52): group co-membership alone
    does not mean *this* Delegation is the genuine transfer path for *this*
    token — a member can have its own, independently-declared Commitment
    root that this Delegation has nothing to do with (confirmed happening
    for `assessmentSchedulingBurden` in both referral_scenario.el and
    gp_referral_scenario.el — see docs/CONCEPTS_INDEX.md, AM-52). Where the
    token has its own Commitment, the group match is only trusted if BOTH:
    (a) the Delegation's delegator is reachable from the Commitment's actor
    via the same one-sided principal_of structural edges used below
    (reachability), and (b) the Commitment's own obligation text is
    consistent with the Delegation's obligation text, mirroring
    el_reasoner.py's `_walk_chain()` matching (text relevance). A token with
    no Commitment at all (fully delegation-sourced) is unaffected — the
    group match is trusted unconditionally, as before. The direct `.burden`
    match is unconditional and unaffected either way — an explicit
    single-token reference is unambiguous, unlike group membership.

    AM-88b: the reachability check (a) above is a search over ALL of an
    agent's principal_of parents, not a single pointer. Pre-fix, the
    (a)/(b) guard chased one pointer through a single-valued
    `structural_parent` map built with `setdefault` — when an agent had
    TWO principal_of parents, only the first-declared one was ever
    considered, so the guard's verdict (and therefore whether the whole
    token_group transfer was trusted at all) silently depended on which
    party happened to be declared first in the file. Confirmed live
    (GuardProbe, docs/CONCEPTS_INDEX.md, AM-88): two parties each
    principal_of the same agent, one of them the real Commitment root for
    the token in question — the guard passed or failed purely based on
    declaration order. `structural_parents_multi`/`_reachable()` below fix
    this with a proper BFS over every parent; the single-valued
    `structural_parent` map is kept, unchanged, for this function's own
    *final chain-extension* loop below (out of scope for AM-88b — a
    separate, narrower, first-declared-wins limitation on which principal
    the *exported chain* itself continues through, not on whether a
    token_group transfer is *trusted* in the first place)."""
    # Structural principal_of edges (AM-50). Two maps, built in the same
    # pass: `structural_parent` (single-valued, first-declared-wins, kept
    # exactly as before AM-88b) drives the final chain-extension loop at
    # the bottom of this function; `structural_parents_multi` (every
    # parent) drives the AM-52 guard's reachability search below.
    structural_parent: Dict[str, str] = {}
    structural_parents_multi: Dict[str, Set[str]] = {}
    for principal in _collect(spec, "EnterpriseObject"):
        principal_name = _obj_name(principal)
        if not principal_name:
            continue
        for agent in getattr(principal, "principal_of", []):
            agent_name = _obj_name(agent)
            if agent_name and _is_standing_affiliation(principal_name, agent):
                structural_parent.setdefault(agent_name, principal_name)
                structural_parents_multi.setdefault(agent_name, set()).add(principal_name)

    def _reachable(descendant: str, ancestor: str) -> bool:
        """True if ancestor == descendant, or ancestor is found by a BFS
        over ALL of structural_parents_multi's parent edges from
        descendant (AM-88b) — not just the first-declared one."""
        if descendant == ancestor:
            return True
        seen = {descendant}
        queue = deque([descendant])
        while queue:
            cur = queue.popleft()
            for parent_name in structural_parents_multi.get(cur, ()):
                if parent_name == ancestor:
                    return True
                if parent_name not in seen:
                    seen.add(parent_name)
                    queue.append(parent_name)
        return False

    commitment_root = _commitment_root_for_token(spec, token_name)

    parent: Dict[str, str] = {}
    for d in _collect(spec, "Delegation"):  # AM-18: DelegationDecl → Delegation
        b = getattr(d, "burden", None)
        matches = bool(b) and _obj_name(b) == token_name
        if not matches:
            group = getattr(d, "token_group", None)
            if group is not None and any(
                _obj_name(t) == token_name for t in getattr(group, "tokens", [])
            ):
                if commitment_root is None:
                    matches = True
                else:
                    actor_name, commitment_obligation = commitment_root
                    delegator_name = _obj_name(getattr(d, "delegator", None))
                    reachable = bool(delegator_name) and _reachable(delegator_name, actor_name)
                    text_relevant = commitment_obligation.lower() in d.obligation.lower()
                    matches = reachable and text_relevant
        if matches:
            frm, to = _obj_name(d.delegator), _obj_name(d.delegate)
            if frm and to:
                parent[to] = frm

    # AM-88c: when an agent has more than one principal_of parent, the
    # exported chain should continue through the one that's actually this
    # token's own accountability root — not whichever happened to be
    # declared first (structural_parent, kept below only as the ultimate
    # fallback). Prefer an exact match against the Commitment's own actor;
    # else the first (sorted, for determinism) candidate from which that
    # actor is reachable via the same BFS the AM-52 guard above uses.
    # AM-91: a token with no Commitment of its own (so no actor to prefer
    # against at all) no longer falls back to first-declared either — it
    # falls back to sorted(candidates)[0], a deterministic-but-arbitrary
    # choice, paired with el_validator.py's [W-16e] warning naming all of
    # the agent's standing parents so the arbitrariness is visible rather
    # than silent (docs/CONCEPTS_INDEX.md's former residual, now closed).
    # Single-parent agents (len(candidates) <= 1) are unaffected either
    # way — structural_parent[agent_name] already names that one parent.
    for agent_name in structural_parent:
        candidates = structural_parents_multi.get(agent_name, set())
        chosen = None
        if len(candidates) > 1:
            if commitment_root is not None:
                actor_name, _ = commitment_root
                if actor_name in candidates:
                    chosen = actor_name
                else:
                    for candidate in sorted(candidates):
                        if _reachable(candidate, actor_name):
                            chosen = candidate
                            break
            if chosen is None:
                chosen = sorted(candidates)[0]
        parent.setdefault(agent_name, chosen if chosen is not None else structural_parent[agent_name])

    chain, cur = [holder], holder
    while cur in parent:
        cur = parent[cur]
        if cur in chain:
            break
        chain.insert(0, cur)
    return chain


@dataclass
class DelegationLink:
    """AM-81: metadata about one revocable, direct-burden Delegation,
    keyed by the burden's token name (obligation_id) in
    _build_delegation_transfer_index()'s returned index. Scoped to
    `transfers_burden` Delegations only — a `transfers_token_group`
    Delegation never produces an entry here."""
    delegation_name: str
    delegator: str
    delegate: str
    revocable: bool


def _build_delegation_transfer_index(spec: Any) -> Dict[str, DelegationLink]:
    """AM-81: index revocable, direct-burden Delegations by obligation_id
    (the burden's token name), for T4 (delegation revocation) and the
    _effective_holder() lookups T1/strict_burden_blocks() need.

    Mirrors the unconditional direct-match branch of
    _delegation_chain_for_token() (the `b = getattr(d, "burden", None)`
    check above) — deliberately does NOT include the token_group branch,
    which is out of scope for AM-81."""
    index: Dict[str, DelegationLink] = {}
    for d in _collect(spec, "Delegation"):
        b = getattr(d, "burden", None)
        if b is None:
            continue
        token_name = _obj_name(b)
        delegator_name = _obj_name(getattr(d, "delegator", None))
        delegate_name = _obj_name(getattr(d, "delegate", None))
        if not token_name or not delegator_name or not delegate_name:
            continue
        index[token_name] = DelegationLink(
            delegation_name=d.name,
            delegator=delegator_name,
            delegate=delegate_name,
            revocable=bool(getattr(d, "revocable", False)),
        )
    return index


@dataclass
class TransferLink:
    """AM-82: metadata about one Burden-kind `transfer` DeonticEffect
    (§6.4.7/§7.8.7) resolved against live role membership, keyed by
    action_name in `_build_transfer_index()`'s returned index."""
    action_name: str
    token_name: str
    from_actor: str
    to_actor: str


def _build_transfer_index(spec: Any, actors: Any) -> Dict[str, List[TransferLink]]:
    """AM-82: index Burden-kind `transfer` DeonticEffects by action_name,
    for Rule T9 (Transfer). Walks Community/Domain/Federation -> role ->
    action exactly like `_build_permit_requirement_index()` does, checking
    each action's `deontic_effects` for `operation == "transfer"` with
    `token.kind == "burden"`.

    Unlike `delegation_index` (spec-static, mode-agnostic), this index
    needs LIVE runtime actor state to resolve `from_role`/`to_role` into
    actor names — `actors` is `state.actors` (the live WorldState's actor
    tuple), passed in by the caller. Built inside
    `build_kripke_from_runtime()` only, not shared with the static
    builder, which has no live role membership to resolve against.

    Scoped narrowly (AM-82): Burden-kind tokens only (Permit/Embargo
    transfers are out of scope — their per-world state tracks activity,
    not holder identity). Single-source, single-target only: a
    `transfer` DeonticEffect is included only when BOTH `from_role` and
    `to_role` resolve to exactly one actor via current role membership
    (`a.role_name == role_name` over `actors`) — the live engine's
    fan-out-to-multiple-holders case is not modelled here. A `transfer`
    with no `from_role` at all is skipped entirely: there is no live
    acting-actor parameter to fall back on the way el_engine.py's own
    `eff.from_role or actor_name` does — the Kripke model has no
    per-transition acting actor.

    NOTE — known, unfixed asymmetry, deliberately NOT reproduced here:
    el_engine.py's own `transfer` DeonticEffect handler resolves
    `to_role` via role membership but matches `from_role` directly
    against `TokenInstance.holder`, with NO role resolution at all. That
    is a latent asymmetry in the live engine (out of scope for AM-82 to
    fix) — this function resolves BOTH `from_role` and `to_role` through
    the same role->actor lookup, which is the semantically correct
    behavior for new formal-verification code, not a mirror of the live
    engine's current (asymmetric) matching. Fixed in the live engine by
    AM-85 (el_engine.py) — this function's own dual role->actor
    resolution was already correct and needed no change.
    """
    index: Dict[str, List[TransferLink]] = {}

    def _resolve_one(role_name: Optional[str]) -> Optional[str]:
        if not role_name:
            return None
        matches = [a.actor_name for a in actors if a.role_name == role_name]
        return matches[0] if len(matches) == 1 else None

    for el in spec.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []):
            for action in getattr(role, "actions", []):
                for eff in getattr(action, "deontic_effects", []):
                    if getattr(eff, "operation", None) != "transfer":
                        continue
                    tok_ref = getattr(eff, "token", None)
                    if tok_ref is None or getattr(tok_ref, "kind", None) != "burden":
                        continue
                    from_actor = _resolve_one(getattr(eff, "from_role", None))
                    to_actor = _resolve_one(getattr(eff, "to_role", None))
                    if from_actor is None or to_actor is None:
                        continue
                    index.setdefault(action.name, []).append(TransferLink(
                        action_name=action.name,
                        token_name=tok_ref.name,
                        from_actor=from_actor,
                        to_actor=to_actor,
                    ))
    return index


def build_kripke_from_runtime(runtime: Any, horizon: int,
                              deadline_scale: int = 1) -> KripkeModel:
    """
    Hybrid mode (ISO 15414 Annex C): KripkeModel anchored to runtime.current_state().

    burden/active→PENDING, /discharged or in ledger→DISCHARGED, /violated→VIOLATED.
    AM-99b: burden/pending with triggered_by→WAITING (waiting on its event);
    burden/pending without triggered_by (masked while delegated, §7.8.7)
    stays PENDING, as before. burden/claimable still maps to PENDING —
    hybrid mode has no C1 yet (deferred, see docs/CONCEPTS_INDEX.md).
    Every burden PENDING at w0 has its activation tick seeded into
    w0.activation_steps (_activation_tick(): activated_at_tick, else
    granted_at_tick), so Rule T2 counts its deadline from activation,
    matching the engine's check_live_violations().
    Actors from WorldState→ACTIVE. BFS expansion uses the same T1/T2/T3 rules.
    `horizon` is relative: worlds are expanded up to step
    state.tick + horizon (AM-99b); KripkeModel.horizon keeps the relative
    value, counted from initial.step.
    AM-110: `deadline_scale` k as in build_kripke_model(). Steps after w0
    are scaled; w0.step and the seeded activation ticks are raw runtime
    ticks, so a burden already PENDING at w0 with e raw ticks elapsed has
    its activation re-anchored so that T2 becomes available exactly
    ceil((d - e) / k) scaled steps after w0 (at w0 if d <= e). At k = 1
    nothing is re-anchored.
    """
    _check_deadline_scale(deadline_scale)  # AM-110
    state, spec, ledger = runtime.current_state(), runtime._spec, runtime._ledger
    # AM-99b: horizon counts from the anchored world, not from tick 0.
    # w0.step is the runtime's tick, so an absolute bound left a runtime
    # at tick >= horizon with only w0 expanded.
    horizon_step = state.tick + horizon
    group_index = _build_group_index(spec)
    satisfaction_conditions = _build_satisfaction_conditions(spec)
    delegation_index = _build_delegation_transfer_index(spec)  # AM-81
    transfer_index = _build_transfer_index(spec, state.actors)  # AM-82
    discharged_in_ledger: Set[str] = {n for r in ledger for n in r.discharged}
    init_obligs: Dict[str, ObligationState] = {}
    init_activation: Dict[str, int] = {}  # AM-99b — seeds w0.activation_steps
    descriptors: Dict[str, ObligationDescriptor] = {}

    # Spec-derived structure, shared with pre-exec mode. Only covers burdens
    # that appear in a Commitment, ViolationResponse.creates_burden,
    # Authorization.auth_burden (AM-86), or Delegation.token_group (see that
    # function's docstring) — some scenario builders enrol tokens directly
    # in Python without a matching root construct at all (documented gap,
    # see el_api._build_gp_referral_runtime's docstring), so a live token may
    # have no entry here; fall back to the original inline computation for
    # those. holder/chain are deliberately NOT taken from this: unlike
    # pre-exec mode, hybrid mode has a live runtime holder that may have
    # moved via real delegation/transfer since the spec was parsed, so
    # holder/chain must always come from state.tokens, not from the static
    # Commitment/Delegation walk.
    spec_descriptors = _build_obligation_descriptors(spec)
    enforceable_deadlines = _build_enforceable_deadlines(spec)  # AM-108
    conclusion_index = _build_conclusion_index(spec)  # AM-108 — T2b

    # Spec-derived structure for Permit for_action resolution, shared with
    # pre-exec mode. Only covers permits whose holder can be resolved
    # statically (HoldsToken or Authorization.to_agent — see that
    # function's docstring); a live token may have no entry here (e.g.
    # granted via Authorization.to_role, or enrolled directly without a
    # matching HoldsToken/Authorization), so fall back to the live token's
    # own for_action field for those — same fallback pattern as Burden
    # above. holder is NEVER taken from this: TokenInstance.holder is
    # always live and authoritative for Permit, same as Burden.
    #
    # Embargo holder is sourced from tok.holder directly, with no
    # structural fallback needed at all: revoke_authorization()
    # (el_engine.py:543-544) bakes the correct holder into the embargo
    # TokenInstance at creation time, and no embargo token exists in
    # state.tokens before a revocation happens — so a live embargo
    # instance's holder is always reliable by construction.
    permit_structure = _extract_permit_structure(spec)
    embargo_inhibition_index = _build_embargo_inhibition_index(spec)  # state-free, reused as-is
    general_embargoes = _build_general_embargoes(spec)  # AM-102
    permit_requirement_index = _build_permit_requirement_index(spec)  # state-free, reused as-is

    permit_descriptors: Dict[str, PermitDescriptor] = {}
    embargo_holder_index: Dict[str, Tuple[Optional[str], Optional[str]]] = {}
    # DN_014 §4 — per-world Permit/Embargo state for w0, recorded unfiltered
    # (active AND superseded/lifted): unlike permit_descriptors below (which
    # still only tracks structurally-usable, currently-active permits, per
    # existing T5/T6 behavior), these seed World.permit_states/embargo_states
    # so a revoked permit's state is visible to the model at all, not
    # silently dropped.
    init_permit_states: Dict[str, str] = {}
    init_embargo_states: Dict[str, str] = {}

    for tok in state.tokens:
        if tok.kind == "burden":
            chain = _delegation_chain_for_token(spec, tok.token_name, tok.holder)

            spec_desc = spec_descriptors.get(tok.token_name)
            if spec_desc is not None:
                steps = spec_desc.deadline_steps
                discharge_mode = spec_desc.discharge_mode
                priority_weight = spec_desc.priority_weight
                revocable = spec_desc.revocable
                sub_delegation_allowed = spec_desc.sub_delegation_allowed
                triggered_by = spec_desc.triggered_by
                fires_event = spec_desc.fires_event
                for_action = spec_desc.for_action
            else:
                spec_tok = next(
                    (e for e in spec.elements
                     if type(e).__name__ == "DeonticToken" and e.name == tok.token_name), None
                )
                # AM-106: parsed exactly as _build_obligation_descriptors()
                # does for the static builder. Previously int(dl) first, so a
                # bare number "10" gave 10 steps here but 5 (the default) in
                # static.
                steps = _parse_deadline_steps(deadline_text(spec_tok))   # 2.2.0-8
                discharge_mode = tok.discharge_mode or "eventual"
                priority_weight = _priority_weight(tok.priority)
                revocable = False
                sub_delegation_allowed = False
                # AM-99b: read the token's own trigger fields, as
                # _build_obligation_descriptors() does for Commitment roots,
                # so a directly enrolled triggered burden still maps to
                # WAITING below.
                triggered_by = getattr(getattr(spec_tok, "triggered_by", None), "name", None)
                fires_event = getattr(getattr(spec_tok, "discharged_by", None), "name", None)
                # AM-106: the live token's own for_action, which the engine's
                # Step 3 reads — previously None, so neither T1's permit gate
                # nor its embargo check could apply to this burden.
                for_action = tok.for_action

            if tok.state in ("discharged", "terminated") or tok.token_name in discharged_in_ledger:
                obl_st = ObligationState.DISCHARGED
            elif tok.state == "violated":
                obl_st = ObligationState.VIOLATED
            elif tok.state == "pending" and triggered_by:
                obl_st = ObligationState.WAITING  # AM-99b — waiting on its event
            else:
                obl_st = ObligationState.PENDING
                init_activation[tok.token_name] = _activation_tick(tok)  # AM-99b
            init_obligs[tok.token_name] = obl_st

            descriptors[tok.token_name] = ObligationDescriptor(
                obligation_id=tok.token_name, obligation_text=tok.token_name,
                deadline_steps=steps, holder=tok.holder, chain=chain,
                revocable=revocable, sub_delegation_allowed=sub_delegation_allowed,
                discharge_mode=discharge_mode,
                priority_weight=priority_weight,
                triggered_by=triggered_by,
                fires_event=fires_event,
                for_action=for_action,
            )
        elif tok.kind == "permit":
            init_permit_states[tok.token_name] = tok.state
            # DN_014 §4 — populated for EVERY permit regardless of current
            # state (no longer filtered to active-only): structure (holder,
            # for_action) is static and mode-agnostic, active-ness is judged
            # separately, per-world, via init_permit_states/w.permit_dict().
            # Without this, a permit already superseded at build time would
            # have no entry here at all, and T6's holder-match check would
            # fail forever even after a T8 reinstate edge sets it back to
            # "active" per-world — confirmed empirically live-testing T7/T8
            # against the exact DN_014 §1 scenario before this fix.
            struct = permit_structure.get(tok.token_name)
            for_action = struct.for_action if struct is not None else tok.for_action
            permit_descriptors[tok.token_name] = PermitDescriptor(
                permit_id=tok.token_name,
                holder=tok.holder,
                for_action=for_action,
            )
        elif tok.kind == "embargo":
            embargo_holder_index[tok.token_name] = (tok.state, tok.holder)
            init_embargo_states[tok.token_name] = tok.state

    # AM-105: a burden a ViolationResponse creates, not yet granted (the
    # response has not fired), is seeded from its spec descriptor when a
    # burden it waits on is live: WAITING, activated by hybrid T2 below; or
    # PENDING at w0 if that burden is already violated (detected, response
    # not yet fired — the model treats firing as taken, as T2 does). Once
    # granted it is an ordinary live token, handled above, and not indexed.
    violation_activation: Dict[str, Tuple[str, ...]] = {}
    for created, sources in _build_violation_activation_index(spec, spec_descriptors).items():
        live_sources = [src for src in sources if src in init_obligs]
        if created in descriptors or not live_sources:
            continue
        if any(init_obligs[src] == ObligationState.VIOLATED for src in live_sources):
            init_obligs[created] = ObligationState.PENDING
            init_activation[created] = state.tick
        else:
            init_obligs[created] = ObligationState.WAITING
        descriptors[created] = spec_descriptors[created]
        violation_activation[created] = sources

    # AM-110: scale enforceable deadlines, then re-anchor each seeded
    # activation to the exact remainder: with a' = tick - (ceil(d/k) -
    # ceil(max(d - e, 0)/k)), T2's w.step - a' >= ceil(d/k) holds iff
    # w.step - tick >= ceil(max(d - e, 0)/k), e = tick - a raw ticks elapsed.
    descriptors, unscaled_deadlines = _scale_deadlines(
        descriptors, enforceable_deadlines, deadline_scale)
    if deadline_scale != 1:
        for oid, activated_at in list(init_activation.items()):
            if oid not in unscaled_deadlines:
                continue
            d = unscaled_deadlines[oid]
            remaining = math.ceil(max(d - (state.tick - activated_at), 0) / deadline_scale)
            init_activation[oid] = state.tick - (descriptors[oid].deadline_steps - remaining)

    init_actors: Dict[str, ActorStatus] = {a.actor_name: ActorStatus.ACTIVE for a in state.actors}
    enrolled_actors = sorted(a.actor_name for a in state.actors)  # AM-102 — T11/T9 performers
    hybrid_actor_roles: Dict[str, Set[str]] = {}  # AM-114: fixed map, from state.actors
    for a in state.actors:
        if a.role_name:
            hybrid_actor_roles.setdefault(a.actor_name, set()).add(a.role_name)
    may_perform = _role_performer_check(spec, hybrid_actor_roles)
    declaration_actions = _declaration_action_names(spec)  # AM-115, as static T5
    for desc in descriptors.values():
        for m in desc.chain:
            if m not in init_actors:
                init_actors[m] = ActorStatus.ACTIVE
    for pdesc in permit_descriptors.values():
        if pdesc.holder not in init_actors:
            init_actors[pdesc.holder] = ActorStatus.ACTIVE
    w0 = _make_world(
        init_obligs, init_actors, occurred_actions=frozenset(),
        permit_states=init_permit_states, embargo_states=init_embargo_states,
        activation_steps=init_activation,
        step=state.tick,
    )
    worlds, edges, labels, queue = {w0}, {}, {}, deque([w0])

    # DN_014 §6 — Authorization elements, structure only (permit/embargo
    # names), state-free like embargo_inhibition_index/permit_requirement_index
    # above, so reused as-is across every world. Sourced via _collect(), the
    # same helper _extract_permit_structure() already uses (above) to walk
    # Authorization elements — resolves DN_014 §6's open question: no new
    # lookup pattern invented here.
    authorizations = _collect(spec, "Authorization")

    # AM-99b — Rule T11, same eligibility as the static builder (see
    # _build_event_firing_index), over the live-sourced descriptors.
    event_firing_index = _build_event_firing_index(
        spec, descriptors, permit_requirement_index)
    action_emits_index = _build_action_emits_index(spec)  # AM-99b — T5/T6
    action_destroys_index = _build_action_destroys_index(spec)  # AM-101 — T5
    # AM-101: the live token's for_action, which the engine's Step 3 reads
    # (a descriptor built without a spec descriptor has for_action None).
    for_action_of = {
        tok.token_name: tok.for_action for tok in state.tokens if tok.kind == "burden"
    }
    discharge_events = {d.fires_event for d in descriptors.values() if d.fires_event}
    event_token_cache: Dict[str, Set[str]] = {}

    def _fire_event(
        w: World, events: Iterable[str],
        new_obligs: Dict[str, ObligationState], new_activation: Dict[str, int],
    ) -> Tuple[_PermitStates, _EmbargoStates]:
        """AM-99b — hybrid counterpart of the engine's
        _activate_triggered_tokens() (Step 7c, fire_event()), for each of
        `events`. Every WAITING obligation triggered_by an event becomes
        PENDING in new_obligs, with its activation step recorded in
        new_activation (both updated in place). Every Permit/Embargo named
        by the engine's own lookup (_find_spec_tokens_for_event) whose
        per-world state is 'pending' becomes 'active' — the engine
        activates pending tokens of every kind. Returns w's permit/embargo
        states with those activations."""
        permits, embargoes = w.permit_dict(), w.embargo_dict()
        for event in events:
            # AM-113: the event discharges every PENDING burden whose
            # discharged_by it is, whoever holds it (no P6b, as hybrid T1).
            # A discharged_by event fires only when it discharges something
            # (see static T11).
            if not _discharge_by_event(descriptors, event, new_obligs) and event in discharge_events:
                continue
            _activate_waiting(descriptors, event, new_obligs, new_activation, w.step)
            if event not in event_token_cache:
                event_token_cache[event] = _find_spec_tokens_for_event(
                    spec, event, "triggered_by")
            for name in event_token_cache[event]:
                if permits.get(name) == "pending":
                    permits[name] = "active"
                if embargoes.get(name) == "pending":
                    embargoes[name] = "active"
        return frozenset(permits.items()), frozenset(embargoes.items())

    def _effective_holder(w: World, oid: str, desc: ObligationDescriptor) -> str:
        """AM-81/AM-82: resolve oid's genuine current holder, accounting
        for a revoked delegation or a Rule T9 (Transfer) holder override.
        Checks the delegation-revocation branch first (AM-81, unchanged);
        if that doesn't apply, checks w.holder_override_dict() (AM-82,
        additive) and returns it if present; otherwise falls through to
        desc.holder unchanged (the common case — including every burden
        with no revocable direct-burden Delegation and no live transfer
        at all)."""
        link = delegation_index.get(oid)
        if link is not None and w.delegation_dict().get(link.delegation_name) == "revoked":
            return link.delegator
        override = w.holder_override_dict().get(oid)
        if override is not None:
            return override
        return desc.holder

    def strict_burden_blocks(w: World) -> bool:
        """DN_014 §6 — the identical boolean T3 already gates tick on
        (AM-49/AM-76/AM-78): True iff some PENDING strict-discharge
        obligation is held by an ACTIVE actor, i.e. actionable right now.
        Reused for T7/T8 because revoke_authorization()/
        reinstate_authorization() never discharge anything, so AM-78 left
        their live guard unconditional — they stay correctly blocked
        whenever this holds, exactly like tick. AM-101: also gates T5,
        together with _discharges_any() (the engine's `dischargeable`).

        AM-81: reads the effective holder (post-revocation delegator, if
        applicable), not the static desc.holder — a revoked delegation's
        still-strict obligation must be judged actionable against the
        actor who now actually holds it.
        """
        obligs, actors = w.obligation_dict(), w.actor_dict()
        return any(
            obligs.get(o) == ObligationState.PENDING
            and descriptors[o].discharge_mode == "strict"
            and actors.get(_effective_holder(w, o, descriptors[o])) == ActorStatus.ACTIVE
            for o in descriptors
        )

    def _permit_active(w: World, p: str) -> bool:
        """DN_014 §5 — two-tier: read per-world truth when this permit is
        actually tracked (only true for w0, per §4, or a world reached via
        T7/T8); otherwise fall back to the old existence-only check. This
        makes the fallback branch fire for every world in every scenario
        that never touches T7/T8 — identical behavior to before DN_014.
        Shared by T5 and T6 — both need "is this permit usable right now,"
        not just "does it structurally exist."
        """
        permit_state = w.permit_dict().get(p)
        if permit_state is not None:
            return permit_state == "active"
        return p in permit_descriptors

    def _embargo_active(w: World, e: str) -> bool:
        """AM-99b — the Embargo analogue of _permit_active(): read the
        per-world state (set at w0 from the live token, then changed by
        T7/T8 or an event), falling back to the w0 state in
        embargo_holder_index for an embargo the world does not track.
        Before AM-99b the T5/T6 guards read only the w0 state, so an
        embargo activated inside the model never blocked anything."""
        embargo_state = w.embargo_dict().get(e)
        if embargo_state is not None:
            return embargo_state == "active"
        return embargo_holder_index.get(e, (None, None))[0] == "active"

    def embargo_blocks(w: World, actor: Optional[str], action: Optional[str]) -> bool:
        """AM-102: True iff an active embargo held by `actor` covers
        `action` (el_engine._embargo_coverage(), as the engine's Step 5).
        Per-world state via _embargo_active(); holder from the live token
        at w0 (embargo_holder_index)."""
        for embargo_name in embargo_inhibition_index.get(action, []) + general_embargoes:
            _, e_holder = embargo_holder_index.get(embargo_name, (None, None))
            if _embargo_active(w, embargo_name) and e_holder == actor:
                return True
        return False

    while queue:
        w = queue.popleft()
        obligs, actors = w.obligation_dict(), w.actor_dict()
        occurred = w.occurred_actions
        for oid, desc in descriptors.items():
            if desc.fires_event:
                continue  # AM-113: discharged only by its event (T5/T11)
            if desc.for_action and desc.for_action in permit_requirement_index:
                continue  # gated — T6 handles this obligation's discharge, not T1
                          # (T2 is its own loop below, gated or not — AM-106)
            if obligs.get(oid) == ObligationState.PENDING:
                effective_holder = _effective_holder(w, oid, desc)  # AM-81
                # AM-102: the engine's Step 5 refuses the discharging action
                # if an active embargo the holder holds covers it.
                if (actors.get(effective_holder) == ActorStatus.ACTIVE
                        and may_perform(effective_holder, desc.for_action)  # AM-114
                        and not embargo_blocks(w, effective_holder, desc.for_action)):
                    new_obligs = {**obligs, oid: ObligationState.DISCHARGED}
                    new_activation = dict(w.activation_steps)
                    permit_states, embargo_states = w.permit_states, w.embargo_states
                    # AM-113: no P6a — a burden with discharged_by is not
                    # discharged by T1. No P6b here yet (hybrid gap).
                    wd = _make_world(
                        new_obligs, actors, occurred,
                        permit_states=permit_states, embargo_states=embargo_states,
                        delegation_states=w.delegation_states,
                        holder_overrides=w.holder_overrides,
                        activation_steps=new_activation,
                        step=w.step,
                    )
                    if wd not in worlds:
                        worlds.add(wd)
                        if wd.step < horizon_step:
                            queue.append(wd)
                    edges.setdefault(w, set()).add(wd)
                    labels[(w, wd)] = f"discharge:{oid} by {effective_holder}"
        # T2: Deadline violation — its own loop, mirroring static T2 (AM-106).
        # Every PENDING obligation, gated or not: before AM-106 this sat
        # inside the T1 loop, after the permit gate, so a gated burden was
        # never violated. Deadline counted from activation (AM-99b), as
        # static T2 and the engine's check_live_violations() count it.
        # AM-105: the violation activates the burdens its responses create.
        # AM-109: the violated world continues, as in static T2.
        # AM-108: T2 only for an enforceable deadline; otherwise T2b, as in
        # the static builder.
        for oid, desc in descriptors.items():
            if obligs.get(oid) != ObligationState.PENDING:
                continue
            if oid in enforceable_deadlines:
                activated_at = dict(w.activation_steps).get(oid, 0)
                if w.step - activated_at < desc.deadline_steps:
                    continue
                violation_label = f"violate:{oid}"
                if deadline_scale != 1:  # AM-110
                    violation_label = (
                        f"violate:{oid} (deadline={desc.deadline_steps} steps "
                        f"at k={deadline_scale}; {unscaled_deadlines[oid]} unscaled)")
            else:
                if (desc.discharge_mode != "eventual"
                        or not _episode_concluded(conclusion_index, oid, obligs)):
                    continue
                violation_label = f"violate:{oid} (episode concluded)"
            v_obligs = {**obligs, oid: ObligationState.VIOLATED}
            v_activation = dict(w.activation_steps)
            _activate_on_violation(
                violation_activation, oid, v_obligs, v_activation, w.step)
            wv = _make_world(
                v_obligs, actors, occurred,
                permit_states=w.permit_states, embargo_states=w.embargo_states,
                delegation_states=w.delegation_states,
                holder_overrides=w.holder_overrides,
                activation_steps=v_activation,
                step=w.step,
            )
            if wv not in worlds:
                worlds.add(wv)
                if wv.step < horizon_step:  # AM-109: not terminal
                    queue.append(wv)
            edges.setdefault(w, set()).add(wv)
            labels[(w, wv)] = violation_label
        if w.step < horizon_step and any(
            obligs.get(o) == ObligationState.PENDING
            and descriptors[o].discharge_mode == "eventual"
            for o in descriptors
        ) and not strict_burden_blocks(w):
            wt = _make_world(
                obligs, actors, occurred,
                permit_states=w.permit_states, embargo_states=w.embargo_states,
                delegation_states=w.delegation_states,
                holder_overrides=w.holder_overrides,
                activation_steps=w.activation_steps,
                step=w.step + 1,
            )
            if wt not in worlds:
                worlds.add(wt)
                queue.append(wt)
            edges.setdefault(w, set()).add(wt)
            labels[(w, wt)] = "tick"

        # ── Rule T5: EXERCISE (Permit occurrence) ───────────────────────────
        # Ported from build_kripke_model()'s T5 (see that block's comments
        # for full rationale on the Embargo guard: actor-scoped, same-holder
        # check via embargo_inhibition_index/embargo_holder_index, single-
        # domain-scope limitation). Operates on the live-sourced
        # permit_descriptors/embargo_holder_index built above instead of
        # pre-exec's spec-static ones.
        strict_blocks = strict_burden_blocks(w)  # AM-101
        pending_holders = [
            (o, _effective_holder(w, o, d)) for o, d in descriptors.items()
            if obligs.get(o) == ObligationState.PENDING
        ]
        for permit_id, pdesc in permit_descriptors.items():
            if pdesc.for_action is None:
                continue
            if pdesc.for_action in declaration_actions:  # AM-115
                continue
            if actors.get(pdesc.holder) != ActorStatus.ACTIVE:
                continue
            if not may_perform(pdesc.holder, pdesc.for_action):  # AM-114
                continue
            # AM-101 strict guard, as static T5: refused while a strict
            # burden blocks unless the action discharges some burden the
            # permit holder holds (effective holder, as strict_burden_blocks
            # reads it) — the engine's Step 3.5 and Step 3 `dischargeable`.
            if strict_blocks and not _discharges_any(
                pdesc.for_action, pdesc.holder, pending_holders, for_action_of,
                descriptors, action_emits_index, action_destroys_index,
            ):
                continue
            if pdesc.for_action in occurred:
                continue
            # DN_014 follow-on (found live-testing T7/T8, not in the design
            # note's own text): permit_descriptors is no longer active-only
            # filtered at build time (§4), so this guard — absent before —
            # is now needed to stop T5 from exercising a permit that is
            # genuinely superseded per-world (e.g. mid-revoke, before any
            # T8 reinstate). Same helper T6 uses, same two-tier fallback.
            if not _permit_active(w, permit_id):
                continue
            # Every permit the action requires, active and held by this
            # holder: the engine's Step 6, read as T6 reads it.
            if not all(
                _permit_active(w, p)
                and permit_descriptors.get(p) is not None
                and permit_descriptors[p].holder == pdesc.holder
                for p in permit_requirement_index.get(pdesc.for_action, [])
            ):
                continue

            if embargo_blocks(w, pdesc.holder, pdesc.for_action):  # AM-99b, AM-102
                continue

            new_occurred = occurred | {pdesc.for_action}
            # AM-99b — fire the exercised action's emitted event, as static
            # T5 does; AM-113: _fire_event() also discharges.
            new_obligs = dict(obligs)
            new_activation = dict(w.activation_steps)
            event = action_emits_index.get(pdesc.for_action)
            permit_states, embargo_states = _fire_event(  # AM-113: discharges too
                w, [event] if event else [], new_obligs, new_activation)
            w_prime = _make_world(
                new_obligs, actors, new_occurred,
                permit_states=permit_states, embargo_states=embargo_states,
                delegation_states=w.delegation_states,
                holder_overrides=w.holder_overrides,
                activation_steps=new_activation,
                step=w.step,
            )
            label   = f"exercise:{permit_id} → {pdesc.for_action}"

            if w_prime not in worlds:
                worlds.add(w_prime)
                if w_prime.step < horizon_step:
                    queue.append(w_prime)

            edges.setdefault(w, set()).add(w_prime)
            labels[(w, w_prime)] = label

        # ── Rule T6: EXAMINE (Burden discharge gated on requires_permit) ────
        # Ported from build_kripke_model()'s T6 — see that block's comment:
        # the action's emitted event fires here (AM-99b), through
        # _fire_event(), and discharges too (AM-113); a burden with
        # discharged_by is not discharged here. No P6b (safe today: no gated
        # Burden is an any_discharged group member).
        for oid, desc in descriptors.items():
            if obligs.get(oid) != ObligationState.PENDING:
                continue
            if not desc.for_action or desc.for_action not in permit_requirement_index:
                continue  # not gated — T1 already handled this case
            if desc.fires_event:
                continue  # AM-113: discharged only by its event (T5/T11)
            effective_holder = _effective_holder(w, oid, desc)  # AM-81
            if actors.get(effective_holder) != ActorStatus.ACTIVE:
                continue
            if not may_perform(effective_holder, desc.for_action):  # AM-114
                continue

            required = permit_requirement_index[desc.for_action]
            all_active = all(
                _permit_active(w, p)
                and permit_descriptors.get(p) is not None
                and permit_descriptors[p].holder == effective_holder
                for p in required
            )
            if not all_active:
                continue

            # Embargo guard, ported from build_kripke_model()'s T6 (see that
            # block's comment for full rationale) -- same actor-scoped check
            # T5's guard above uses, operating on the live-sourced
            # embargo_inhibition_index/embargo_holder_index.
            if embargo_blocks(w, effective_holder, desc.for_action):  # AM-99b, AM-102
                continue

            new_obligs = dict(obligs)
            new_obligs[oid] = ObligationState.DISCHARGED
            new_occurred = occurred | {desc.for_action}
            new_activation = dict(w.activation_steps)
            event = action_emits_index.get(desc.for_action)
            permit_states, embargo_states = _fire_event(
                w, [event] if event else [], new_obligs, new_activation)
            w_prime = _make_world(
                new_obligs, actors, new_occurred,
                permit_states=permit_states, embargo_states=embargo_states,
                delegation_states=w.delegation_states,
                holder_overrides=w.holder_overrides,
                activation_steps=new_activation,
                step=w.step,
            )
            label   = f"examine:{oid} → {desc.for_action}"

            if w_prime not in worlds:
                worlds.add(w_prime)
                if w_prime.step < horizon_step:
                    queue.append(w_prime)

            edges.setdefault(w, set()).add(w_prime)
            labels[(w, w_prime)] = label

        # ── Rule T11: EVENT FIRING (action-emitted triggers, AM-99b) ────────
        # Hybrid counterpart of the static builder's T11: an eligible
        # emitting action (ungated, non-discharging — see
        # _build_event_firing_index) fires its event through _fire_event(),
        # which also activates pending Permits/Embargoes, as the engine's
        # Step 7c does. Taken only if the event activates or (AM-113)
        # discharges something in w. Same strict guard as tick/T4/T7/T8/T9
        # (strict_burden_blocks) for a firing that discharges nothing: the
        # engine's Step 3.5 blocks it while a strict burden is actionable;
        # a firing that discharges is progress (AM-113). No step advance.
        t11_strict = strict_burden_blocks(w)
        for event, actions in event_firing_index.items():
            new_obligs = dict(obligs)
            new_activation = dict(w.activation_steps)
            permit_states, embargo_states = _fire_event(
                w, [event], new_obligs, new_activation)
            if (new_obligs == obligs and permit_states == w.permit_states
                    and embargo_states == w.embargo_states):
                continue  # nothing waiting on this event in w
            discharges = sorted(
                o for o, st in new_obligs.items()
                if st == ObligationState.DISCHARGED and obligs.get(o) != st)
            if t11_strict and not discharges:
                continue
            for action_name in actions:
                if action_name in occurred:
                    continue  # already occurred on this path — as T5
                # AM-102: any enrolled actor may perform an ungated
                # action; the engine's Step 5 refuses it only for one
                # holding a covering embargo — edge only if not all do.
                if all(embargo_blocks(w, a, action_name) for a in enrolled_actors
                       if may_perform(a, action_name)):  # AM-114
                    continue
                w_fired = _make_world(
                    new_obligs, actors, occurred | {action_name},
                    permit_states=permit_states, embargo_states=embargo_states,
                    delegation_states=w.delegation_states,
                    holder_overrides=w.holder_overrides,
                    activation_steps=new_activation,
                    step=w.step,
                )
                if w_fired not in worlds:
                    worlds.add(w_fired)
                    if w_fired.step < horizon_step:
                        queue.append(w_fired)
                edges.setdefault(w, set()).add(w_fired)
                labels[(w, w_fired)] = (
                    f"discharge:{'+'.join(discharges)} via {action_name} ({event})"
                    if discharges else f"fire:{event} via {action_name}")

        # ── Rule T7/T8: AUTHORIZATION REVOKE / REINSTATE ─────────────────────
        # DN_014 §6. Mirrors revoke_authorization()/reinstate_authorization()
        # (el_engine.py) as closely as the Kripke model's shape allows: same
        # field access (auth.permit.name, on_revocation_embargo), same
        # defensive skip when an Authorization declares no on_revocation
        # embargo, same strict-burden guard (both revoke/reinstate never
        # discharge anything, so AM-78 left the live engine's guard on them
        # unconditional whenever strict_burden_blocks holds — see that
        # helper's docstring). Unlike the live engine, this does not advance
        # step: T7/T8 are instantaneous actions on a world, exactly like T1/
        # T5/T6 — only T3 (tick) advances step.
        if not strict_burden_blocks(w):
            for auth in authorizations:
                permit_name = _obj_name(getattr(auth, "permit", None))
                embargo_name = getattr(auth, "on_revocation_embargo", "") or ""
                if not permit_name or not embargo_name:
                    continue  # same defensive skip as the live engine's KeyError case

                permit_state = w.permit_dict().get(permit_name)

                if permit_state == "active":
                    # T7 — Revoke: supersede the permit, activate the embargo.
                    new_permits = {**w.permit_dict(), permit_name: "superseded"}
                    new_embargoes = {**w.embargo_dict(), embargo_name: "active"}
                    w_revoked = _make_world(
                        obligs, actors, occurred,
                        permit_states=frozenset(new_permits.items()),
                        embargo_states=frozenset(new_embargoes.items()),
                        delegation_states=w.delegation_states,
                        holder_overrides=w.holder_overrides,
                        activation_steps=w.activation_steps,
                        step=w.step,
                    )
                    if w_revoked not in worlds:
                        worlds.add(w_revoked)
                        if w_revoked.step < horizon_step:
                            queue.append(w_revoked)
                    edges.setdefault(w, set()).add(w_revoked)
                    labels[(w, w_revoked)] = f"revoke:{auth.name}"

                if permit_state in ("superseded", None):
                    # T8 — Reinstate: (re-)activate the permit, lift the
                    # embargo if it was active. `None` covers the never-yet-
                    # granted case (no permit token exists in this world at
                    # all) — mirrors reinstate_authorization()'s single
                    # branch handling both "first grant" and "re-grant".
                    new_permits = {**w.permit_dict(), permit_name: "active"}
                    new_embargoes = dict(w.embargo_dict())
                    if new_embargoes.get(embargo_name) == "active":
                        new_embargoes[embargo_name] = "lifted"
                    w_reinstated = _make_world(
                        obligs, actors, occurred,
                        permit_states=frozenset(new_permits.items()),
                        embargo_states=frozenset(new_embargoes.items()),
                        delegation_states=w.delegation_states,
                        holder_overrides=w.holder_overrides,
                        activation_steps=w.activation_steps,
                        step=w.step,
                    )
                    if w_reinstated not in worlds:
                        worlds.add(w_reinstated)
                        if w_reinstated.step < horizon_step:
                            queue.append(w_reinstated)
                    edges.setdefault(w, set()).add(w_reinstated)
                    labels[(w, w_reinstated)] = f"reinstate:{auth.name}"

        # ── Rule T4/T10: DELEGATION REVOKE / REINSTATE ──────────────────────
        # T4 (AM-81) / T10 (AM-84). Mirrors revoke_delegation()/
        # reinstate_delegation() (el_engine.py) as closely as the Kripke
        # model's shape allows: same defensive skip for a non-revocable or
        # absent-burden Delegation (never enters delegation_index at all —
        # see _build_delegation_transfer_index()), same strict-burden
        # guard as T7/T8 (neither direction discharges anything, so both
        # stay correctly blocked whenever a strict burden is outstanding
        # and actionable, exactly like tick/T7/T8). Unlike the live
        # engine, this does not advance step — T4/T10 are instantaneous on
        # a world, like T1/T5/T6/T7/T8/T9. Two-way: T10 closes the one-way
        # gap T4 deliberately left open at AM-81.
        if not strict_burden_blocks(w):
            for link in delegation_index.values():
                deleg_name = link.delegation_name
                if not link.revocable:
                    continue

                if w.delegation_dict().get(deleg_name, "active") == "active":
                    # T4 — Revoke: flip the delegation to "revoked" — the
                    # burden's effective holder becomes the delegator
                    # (_effective_holder()).
                    new_delegations = {**w.delegation_dict(), deleg_name: "revoked"}
                    w_revoked_deleg = _make_world(
                        obligs, actors, occurred,
                        permit_states=w.permit_states, embargo_states=w.embargo_states,
                        delegation_states=frozenset(new_delegations.items()),
                        holder_overrides=w.holder_overrides,
                        activation_steps=w.activation_steps,
                        step=w.step,
                    )
                    if w_revoked_deleg not in worlds:
                        worlds.add(w_revoked_deleg)
                        if w_revoked_deleg.step < horizon_step:
                            queue.append(w_revoked_deleg)
                    edges.setdefault(w, set()).add(w_revoked_deleg)
                    labels[(w, w_revoked_deleg)] = f"revoke_delegation:{deleg_name}"

                if w.delegation_dict().get(deleg_name, "active") == "revoked":
                    # T10 — Reinstate: flip the delegation back to
                    # "active" — the burden's effective holder reverts to
                    # desc.holder (the delegate), via _effective_holder().
                    new_delegations = {**w.delegation_dict(), deleg_name: "active"}
                    w_reinstated_deleg = _make_world(
                        obligs, actors, occurred,
                        permit_states=w.permit_states, embargo_states=w.embargo_states,
                        delegation_states=frozenset(new_delegations.items()),
                        holder_overrides=w.holder_overrides,
                        activation_steps=w.activation_steps,
                        step=w.step,
                    )
                    if w_reinstated_deleg not in worlds:
                        worlds.add(w_reinstated_deleg)
                        if w_reinstated_deleg.step < horizon_step:
                            queue.append(w_reinstated_deleg)
                    edges.setdefault(w, set()).add(w_reinstated_deleg)
                    labels[(w, w_reinstated_deleg)] = f"reinstate_delegation:{deleg_name}"

        # ── Rule T9: TRANSFER (Burden holder transfer via Action effect) ────
        # AM-82. Formal-verification counterpart to the live `transfer`
        # DeonticEffect (el_engine.py, `elif op == "transfer":`) — Layer 3
        # is untouched by this amendment; this is purely additive here,
        # same spirit as T7/T8's port of already-live engine behavior.
        # Same strict-burden guard as T4/T7/T8 (a transfer doesn't
        # discharge anything either). Unlike the live engine, this does
        # not advance step — T9 is instantaneous on a world, like every
        # other rule here except T3 (tick).
        if not strict_burden_blocks(w):
            for action_name, links in transfer_index.items():
                if w.has_occurred(action_name):
                    continue  # avoid a redundant self-loop, same idiom T5 uses
                for link in links:
                    oid = link.token_name
                    if oid not in descriptors:
                        continue  # token not tracked as a live obligation here
                    current_holder = _effective_holder(w, oid, descriptors[oid])
                    if current_holder != link.from_actor:
                        continue
                    if actors.get(link.from_actor) != ActorStatus.ACTIVE:
                        continue
                    # AM-102: the carrying action may be performed by any
                    # enrolled actor (from_role resolves the source holder,
                    # not the performer); Step 5 refuses it only for one
                    # holding a covering embargo — edge only if not all do.
                    if all(embargo_blocks(w, a, action_name) for a in enrolled_actors
                           if may_perform(a, action_name)):  # AM-114
                        continue

                    new_overrides = {**w.holder_override_dict(), oid: link.to_actor}
                    new_occurred = occurred | {action_name}
                    w_transferred = _make_world(
                        obligs, actors, new_occurred,
                        permit_states=w.permit_states, embargo_states=w.embargo_states,
                        delegation_states=w.delegation_states,
                        holder_overrides=frozenset(new_overrides.items()),
                        activation_steps=w.activation_steps,
                        step=w.step,
                    )
                    if w_transferred not in worlds:
                        worlds.add(w_transferred)
                        if w_transferred.step < horizon_step:
                            queue.append(w_transferred)
                    edges.setdefault(w, set()).add(w_transferred)
                    labels[(w, w_transferred)] = (
                        f"transfer:{link.token_name} via {action_name} "
                        f"({link.from_actor}→{link.to_actor})"
                    )

    props = {w: _build_propositions(w, satisfaction_conditions) for w in worlds}
    return KripkeModel(
        initial=w0, worlds=worlds, edges=edges, propositions=props,
        labels=labels, obligation_descriptors=descriptors, horizon=horizon,
        group_index=group_index,
        satisfaction_conditions=satisfaction_conditions,
        violation_activation=violation_activation,
        enforceable_deadlines=enforceable_deadlines,
        deadline_scale=deadline_scale,  # AM-110
        unscaled_deadlines=unscaled_deadlines,
    )


def _run_hybrid_smoke_test() -> None:
    """Hybrid mode smoke test: Runtime → KripkeModel with AF/EF checks."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).parent))
    from el_parser import parse
    from el_runtime import Runtime
    from el_engine import grant_token, token_from_spec

    scenario = Path(__file__).parent.parent / "scenarios" / "consent" / "consent_scenario.el"
    result = parse(scenario, validate=False)
    if not result.ok:
        print(f"[hybrid] Parse failed: {result.errors}"); return

    rt = Runtime.build_from_spec(result.model)
    if not rt.current_state().tokens:        # fallback: grant tokens manually
        for name, holder in [("seekConsentObligation", "AIDiagnosticAgent"),
                              ("aiAnalysisPermit",      "AIDiagnosticAgent")]:
            rt._state = grant_token(rt._state, token_from_spec(result.model, name, holder, rt._state.tick))

    rt.advance("seek_patient_consent", "AIDiagnosticAgent")   # one step forward

    km = build_kripke_from_runtime(rt, horizon=5)
    print(f"\n{'═' * 60}")
    print("Consent Scenario — Hybrid Kripke Model (anchored to Runtime state)")
    print(f"{'═' * 60}")
    print(f"  Worlds: {len(km.worlds)}  Tick: {km.initial.step}  Initial: {km.initial}")
    for oid in km.obligation_descriptors:
        vaf, vef = km.check_obligation(oid), km.check_permission(oid)
        print(f"  {oid}:")
        print(f"    AF (obligation) : {'✓ SATISFIED' if vaf.satisfied else '✗ NOT SATISFIED'}")
        print(f"    EF (permission) : {'✓ SATISFIED' if vef.satisfied else '✗ NOT SATISFIED'}")


# ══════════════════════════════════════════════════════════════════════════════
# Standalone: consent scenario synthetic test
# (runs without a parsed spec; validates the module independently)
# ══════════════════════════════════════════════════════════════════════════════

def _run_consent_scenario() -> None:
    """
    Synthetic Kripke model for the digital health consent scenario.

    Delegation chain: GPPracticeParty → SpecialistAgent → AIDiagnosticAgent
    Obligation: seekConsentObligation
    Deadline: 3 steps (representing a clinical session window)

    Question: Does AF(discharged:seekConsentObligation) hold?

    Expected answer: YES — because:
      1. AIDiagnosticAgent (the leaf holder) is ACTIVE.
      2. The obligation is PENDING.
      3. Rule T1 adds a DISCHARGE edge before the deadline.
      4. Every path either discharges or hits VIOLATED — but the
         DISCHARGE edge is always available before deadline.
    """
    print("\n" + "═" * 60)
    print("Consent Scenario — Synthetic Kripke Model")
    print("(Validation case from position paper §6.4)")
    print("═" * 60)

    DESC = ObligationDescriptor(
        obligation_id="seekConsentObligation",
        obligation_text="Seek informed consent before AI diagnostic analysis",
        deadline_steps=3,
        holder="AIDiagnosticAgent",
        chain=["GPPracticeParty", "SpecialistAgent", "AIDiagnosticAgent"],
        revocable=True,
        sub_delegation_allowed=False,
    )

    # Build the model manually (no DSL parser available in this test)
    actors     = {"GPPracticeParty", "SpecialistAgent", "AIDiagnosticAgent"}
    descriptors = {DESC.obligation_id: DESC}

    init_obligs = {"seekConsentObligation": ObligationState.PENDING}
    init_actors = {a: ActorStatus.ACTIVE for a in actors}
    w0 = _make_world(init_obligs, init_actors, occurred_actions=frozenset(), step=0)

    worlds: Set[World]                     = {w0}
    edges: Dict[World, Set[World]]         = {}
    labels: Dict[Tuple[World, World], str] = {}
    queue: deque[World]                    = deque([w0])
    horizon = 5

    _iter_count = 0
    while queue:
        w = queue.popleft()
        _iter_count += 1
        obligs = w.obligation_dict()
        act    = w.actor_dict()
        occurred = w.occurred_actions

        # T1: Discharge
        if obligs.get("seekConsentObligation") == ObligationState.PENDING \
                and act.get("AIDiagnosticAgent") == ActorStatus.ACTIVE:
            new_o = {**obligs, "seekConsentObligation": ObligationState.DISCHARGED}
            wd = _make_world(new_o, act, occurred, step=w.step)
            if wd not in worlds:
                worlds.add(wd)
            edges.setdefault(w, set()).add(wd)
            labels[(w, wd)] = "discharge:seekConsentObligation by AIDiagnosticAgent"

        # T2: Violation
        if obligs.get("seekConsentObligation") == ObligationState.PENDING \
                and w.step >= DESC.deadline_steps:
            new_o = {**obligs, "seekConsentObligation": ObligationState.VIOLATED}
            wv = _make_world(new_o, act, occurred, step=w.step)
            if wv not in worlds:
                worlds.add(wv)
            edges.setdefault(w, set()).add(wv)
            labels[(w, wv)] = f"violate:seekConsentObligation (deadline={DESC.deadline_steps})"

        # T3: Tick
        if w.step < horizon \
                and obligs.get("seekConsentObligation") == ObligationState.PENDING:
            wt = _make_world(obligs, act, occurred, step=w.step + 1)
            if wt not in worlds:
                worlds.add(wt)
                queue.append(wt)
            edges.setdefault(w, set()).add(wt)
            labels[(w, wt)] = "tick (time passes)"

    print(f"[Kripke] Converged in {_iter_count} iterations")

    props = {w: _build_propositions(w) for w in worlds}

    km = KripkeModel(
        initial=w0,
        worlds=worlds,
        edges=edges,
        propositions=props,
        labels=labels,
        obligation_descriptors=descriptors,
        horizon=horizon,
        group_index={},
        satisfaction_conditions={},
    )

    print(km.render_summary())
    print()

    # AF check — obligation
    verdict_af = km.check_obligation("seekConsentObligation")
    print(verdict_af.render())
    print()

    # EF check — permission
    verdict_ef = km.check_permission("seekConsentObligation")
    print(verdict_ef.render())
    print()

    # Utility ranking
    print("[Diagnostic] Actual outcome score mapping in utility() (§C.3):")
    print("  DISCHARGED → +1.0  |  PENDING → +0.3  |  EXPIRED →  0.0  |  VIOLATED → -1.0")
    print("  (paper claims PENDING=0; implementation uses +0.3 — explains utility=+0.30 for PENDING worlds)")
    print()
    print("§C.3/C.4 — Utility-ranked reachable worlds from w₀:")
    for w, u in km.ranked_reachable(km.initial):
        obl_str = ", ".join(
            f"{k}={v.name}" for k, v in sorted(w.obligation_states)
        )
        print(f"  step={w.step:2d}  utility={u:+.2f}  [{obl_str}]")

    # Explain why AF does/does not hold
    print()
    if not verdict_af.satisfied:
        print("AF counterexample path:")
        if verdict_af.counterexample_path:
            for ww, lbl in verdict_af.counterexample_path:
                print(f"  {ww}  [{lbl}]")
        else:
            print("  (no counterexample path recorded)")
    else:
        print("AF holds — verifying with EF witness path:")
        if verdict_ef.witness_path:
            for ww, lbl in verdict_ef.witness_path:
                print(f"  {ww}  [{lbl}]")


if __name__ == "__main__":
    _run_consent_scenario()
    _run_hybrid_smoke_test()
