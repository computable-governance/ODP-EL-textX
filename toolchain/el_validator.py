"""
el_validator.py
===============
Semantic validation of a parsed DSL-EL model.

Each rule is numbered and traced to a specific clause of
ISO/IEC 15414:2015 so that violations are actionable.

Rules implemented
-----------------
  V-01  Every community has exactly one objective.               §7.7
  V-02  Every process has at least one step.                     §7.8.5
  V-03  Every step has at least one actor.                       §7.8.5
  V-04  Every process declares initiation and termination.       §7.8.5
  V-05  A role referenced in an assignment policy must exist
        in the same community.                                    §7.8.2
  V-06  A sub-objective's assigned_to_name must match a role
        or process declared in the same community.               §7.7
  V-07  Every DelegationDecl references a valid delegator and
        delegate (must be ObjectDecl of kind party or agent).    §7.10.1
  V-08  Sub-delegation is only possible when the parent
        delegation has sub_delegation_allowed=True. Token-aware,
        order-independent (AM-92).                                §7.10.1
  V-09  A DeonticTokenDecl held by more than one ObjectDecl
        at the top level violates the "exactly one holder" rule. §6.4.1
  V-10  A CommitmentDecl's actor must be of kind 'party'
        or 'agent'.                                              §6.6.2
  V-11  A PrescriptionDecl actor must be party/agent, or the
        spec must include a permit enabling prescription.        §7.10.5
  V-12  Every Federation member must reference a declared
        Community or Domain (both are community types).         §7.5.2
  V-13  Policed-pessimistic policies must declare a mechanism.  §7.9.4
  V-14  A PolicyRef target must resolve to a declared role,
        community, process, action, or object in scope.         §7.9.1
  V-15  DelegationDecl's referenced token (transfers_burden /
        transfers_token_group) must have a resolvable origin — a
        Commitment naming it, or a Role 'holds' naming it (AM-55,
        structural-first). Falls back to free-text obligation
        matching only for a delegation with no structural
        reference at all (chain continuity check).                §7.10.1
  V-NEW-10  transfers_burden and transfers_token_group on a
        DelegationDecl are mutually exclusive — a delegation
        transfers a single burden or a token group, not both.   §6.6.6, §7.10.1
  V-NEW-19  CommunityObject.abstracts must reference a declared
        Community or Domain.                                     §6.2.2, §7.8.3
  V-NEW-21  Every Domain must have at least one controlling and
        one controlled filler, via either the object-reference
        syntax (controlling_object/controlled_object) or the
        role-based syntax (controlling_role/controlled_role,
        filled by 'fills' — AM-40, proposed).                    §7.5.1
  V-NEW-22  A Community or Federation 'fills' statement must name a
        role declared in that same element.              AM-114, §7.8.2
  V-16a  Every TokenGroup member must have a backing Commitment or
        Delegation — static check for missing obligation descriptor. §6.4.2
  V-16b  SatisfactionCondition with a single member has no
        collective semantics — warn (not error).                 AM-29
  W-16c  An agent/party that is the delegate of Delegations from
        >=2 distinct delegators — multi-parent notice, warn (not
        error): principals are collectively responsible, but the
        toolchain does not compose overlapping authorities.      AM-90, §7.10.1
  W-16d  One token (transfers_burden, or a transfers_token_group
        member) transferred by >=2 distinct Delegations to the
        same delegate, or by the same delegator to >=2 different
        delegates — same-token conflict, warn (not error).       AM-90, §6.4.1
  W-16e  An agent with >=2 DISTINCT standing principal_of parents
        (one-sided structural affiliations, not paired with
        delegated_from) — separate from W-16c, which only counts
        genuine Delegation-based parents. Warn (not error).      AM-91, §7.10.1
  W-16f  An Action requires >=1 permit of a set co-granted to one
        target (to_agent or to_role) in one non-empty domain_scope
        by >=2 distinct authorities, but an authority of the set has
        none of its permits required — that authority is never
        consulted. Advisory, never an error; role Action bodies
        only (ConditionalAction is not read by anything).  AM-94, §6.6.4, §6.4.6
  W-16g  An agent with >=2 DISTINCT declared parents across the
        UNION of all three channels (Delegation, standing
        principal_of, delegated_from), where neither W-16c nor
        W-16e alone already names that exact union — closes the
        blind spot where each channel has only 1 parent on its own.
        Advisory, never an error.                          AM-95, §7.10.1
  W-16h  An Action's requires_permit names a permit that no
        Authorization, holds clause (object or role), or action
        effect create grants anywhere in the specification — the
        requirement can never be satisfied. Advisory, never an
        error; role Action bodies only (ConditionalAction is not
        read by anything).                         AM-96, §6.4.6, §7.10.1
  W-18  An Embargo named by >=1 Action via inhibited_by_embargo
        has a for_action outside that set — blocking follows the
        naming Actions, so the for_action is ignored. Advisory,
        never an error; role Action bodies only.        AM-102, §6.4.4, §6.4.6
  W-19  A discharge_mode: strict Burden has no deadline with an
        elapsed-time magnitude (a number with a unit, e.g. "15
        minutes") — none at all, or prose only. Advisory.  AM-103, §6.4.3, §7.8.7
  W-20  A discharge_mode: strict Burden that no ViolationResponse
        names in on_violation_of. Advisory; not needed if the
        enforcement point discharges it atomically.        AM-103, §6.3.8, §7.8.6
  W-21  A terminate ViolationResponse whose violator chain holds
        no revocable Authorization (with an on_revocation
        embargo) granted by its obligates, and that has no revokes,
        suspends or expires line — it would fire and revoke nothing.
        Advisory.                                 AM-104, §6.3.8, §7.8.6, §6.6.4
  W-22  An escalate ViolationResponse with no creates_burden —
        fires as a ledger entry only; nobody becomes obligated.
        Advisory.                                AM-104, §6.3.8, §7.8.6 NOTE 2
  W-23  An escalate ViolationResponse whose escalate_to is
        missing or not a party. The dormant V-NEW-16, as a
        warning. Advisory.                            AM-104, §6.3.8, §7.4
  W-24  An eventual Burden whose deadline has no elapsed-time
        magnitude and that is in no opted-in satisfaction group
        (on_objective_achieved) with another member — never
        violated at runtime or in the verifier. Advisory.
                                                  AM-108, §6.4.3, §7.8.7
  W-25  A Burden whose deadline contains a number but no
        recognised time unit (e.g. "2 hrs", "10", "by
        2026-05-20") — the number is ignored, so the deadline is
        never measured. Advisory. 2.1.0-8: a deadline containing a
        calendar date is left to the date-deadline warnings.
                                                  AM-111, §6.4.3, §7.8.7
  W-deadline-date-not-measured  2.1.0-8: a Burden whose deadline
        contains a calendar date that is never judged: a date with other
        numbers, a second date, or a date not in the 2.1.0 notation (a
        date alone, or a date and time with a UTC offset). Advisory.
                                                         §6.4.3, §7.8.7
  W-deadline-date-invalid  2.1.0-8: a Burden whose deadline contains a
        date in the 2.1.0 notation that is not a calendar date, or whose
        time or UTC offset is out of range. Advisory.    §6.4.3, §7.8.7
  W-deadline-several-durations  2.1.0-8: a Burden whose deadline
        contains more than one duration ("2 weeks and 3 days"): only the
        first is measured, so it is violated early. Advisory.
                                                         §6.4.3, §7.8.7
  W-27  A Burden that can never be discharged because nobody who may
        perform its discharging action does: its holder fills no role
        declaring its for_action, or (discharged_by) nobody fills a role
        declaring an action that emits the event. Only where every
        declaring element states its fillers ('fills'). Advisory.
                                                  AM-114, §7.8.2, §6.4.3
  W-28  A Permit whose holder (Authorization to_agent, or object
        'holds') fills no role declaring its for_action — it can never
        be exercised. Same scope as W-27. Advisory.  AM-114, §7.8.2, §6.4.5
  V-17  An ACTIVE Burden's for_action must not match an ACTIVE
        Embargo's for_action — direct normative conflict
        (obligated to do the one thing that is prohibited).
        Single-domain-scoped: see docs/CONCEPTS_INDEX.md,
        "Permit/Embargo missing domain scope".               §6.4.3, §6.4.4
  policy-value-type  2.1.0-2: a policy value (initial_value, list
        envelope value, range end) matches its policy's keyword type.
        An integer is accepted for decimal/number, an interval for
        integer/decimal. An ID type is not checked. 2.2.0-11: an ID type
        that names a declared options set is checked: each value is one
        of its options; an ID type naming none stays unchecked.
                                                     clause to be confirmed
  option-duplicate  2.2.0-11: an options set lists each option once.
                                                     clause to be confirmed
  option-set-name  2.2.0-11: an options set is not named like a policy type
        keyword (a policy of that type takes the keyword's values, never
        the options).                                clause to be confirmed
  calendar-date  2.1.0-2: a Date, or an Instant's date part, is a real
        calendar date (ISO 8601); 2.2.0-6: in a comparison's limit too.
                                                     clause to be confirmed
  instant-valid  2.1.0-2: an Instant's time of day and UTC offset are
        in range: hour <= 23, minute <= 59, seconds only 00, offset
        hours <= 23 and minutes <= 59, no -00:00; 2.2.0-6: in a
        comparison's limit too.                       clause to be confirmed
  range-ends  2.1.0-2: a 'range of [a to b]' has ends of one kind
        (number, percentage, amount in one currency, duration, date,
        instant) and its low end is not above its high end.
                                                     clause to be confirmed
  currency-code  2.1.0-2: an Amount's code has the ISO 4217
        alphabetic form, three upper-case letters A-Z (list membership
        not checked).                                 clause to be confirmed
  comparison-type  2.1.0-13: a comparison's limit is a number,
        percentage or amount literal (an amount's code in the ISO 4217
        form), or a Policy of type integer, decimal, number, percentage or
        amount with such a value; 2.2.0-6: or a date, instant or duration
        literal or Policy; 2.2.0-12: or a Policy of an options type, with
        == and != only.                              clause to be confirmed
  fact-key-clash  2.1.0-13: one fact key is read two ways: by a plain
        precondition (truthy) and by a comparison (a typed value), or by
        comparisons of different kinds or currencies. clause to be confirmed
  comparison-in-step  2.1.0-13: a comparison in a Step precondition: no
        engine path enforces Step preconditions, so it would check nothing.
                                                     clause to be confirmed
  envelope-currency  2.1.0-13: an amount initial_value and envelope
        amounts in another currency.                 clause to be confirmed
  envelope-membership  2.1.0-13: the initial_value lies inside every
        envelope rule (a listed value, or within a range, ends included).
                                                     clause to be confirmed
  W-strict-precondition  2.1.0-14: a strict Burden whose discharging
        action has a precondition (plain or a comparison): the verifier
        assumes it holds, so `compelled` may be reported while the engine
        refuses the discharge. Advisory.            clause to be confirmed
  standing-fields  2.1.0-19: a standing duty is an eventual burden, state
        active or pending, with no deadline, discharged_by or for_action,
        and an ended_by other than its triggered_by.  clause to be confirmed
  standing-in-group  2.1.0-19: a standing duty is no TokenGroup member.
                                                     clause to be confirmed
  term-end-type  2.1.0-19: ends_at is a valid date or instant, or a Policy
        of type date or instant.                     clause to be confirmed
  W-standing-no-end  2.1.0-19: a standing duty with neither ends_at nor
        ended_by is never met. Advisory.             clause to be confirmed
  W-standing-shared-fact  2.1.0-19: standing duties held by different
        parties read the same keeps fact key. Advisory.
                                                     clause to be confirmed
  W-standing-not-modelled  2.1.0-20: every standing duty: the verifier
        does not model its term end or breach; the status route gives no
        verdict for it. Advisory.                    clause to be confirmed
  deadline-policy-type  2.2.0-9: a Policy in a deadline slot is of type
        duration, with a usable value (a whole number of a unit, not
        negative).                                   clause to be confirmed
  W-breach-response-duty  2.3.0-5: a ViolationResponse to a permit or
        embargo that obliges no action (no creates_burden, revokes,
        suspends or expires line; 2.5.0-2), unless it is a terminate
        response. Advisory.                         §6.3.8, §7.8.6 NOTE 2
  W-refused-attempts-burden  2.3.0-5: also_on_refused_attempts on a
        response to a burden has no effect. Advisory.    §6.3.8, §7.8.6
  W-breach-undeclarable  2.3.0-5: a declaration Action names a permit or
        embargo that applies to no declared action, so every declaration
        of it is refused. Advisory.               §6.3.8, §6.6.5, §7.8.6
  W-burden-not-modelled  2.4.0-1: a burden with no root: nothing
        creates it for a holder, so the pre-execution model has no
        obligation for it. Advisory.              §7.8.7, §6.4.1, §7.10.3
  fill-one-filler  2.4.0-4: one action fills the same role more than
        once.                                                     §7.8.2
  W-fill-role-filled  2.4.0-4: an action fills a role that a `fills`
        statement already fills, so it is always refused.
        Advisory.                                         §7.8.2, §7.6.3
  W-fill-excluded-role  2.4.0-4: an action fills a role with an object
        that, by a `fills` statement, fills a role excluded by the
        assignment policy of either role, so it is always refused.
        Advisory.                                §7.8.2 NOTE 5, §7.6.2
  W-fill-not-modelled  2.4.0-4: once per role an action fills: the
        verifier does not model the fill. Advisory.
                                                 §7.6.2 NOTE 2, §7.8.2
  W-authorization-duration  2.5.0-1: an Authorization with a duration:
        the duration is recorded and not enforced. Advisory.
                                                     clause to be confirmed
  W-strict-timed-permit  2.5.0-1: a strict Burden whose discharging action
        requires a permit with a time limit: once the permit's time is up
        the discharge can be refused and the burden stuck. Advisory.
                                                     clause to be confirmed
  response-permit-authority  2.5.0-2: each Authorization a ViolationResponse
        suspends or expires is granted by its obligates.
                                                     clause to be confirmed
  W-embargo-deadline  An Embargo with a deadline (top-level or role-scoped,
        a string or a Policy's name): the deadline is recorded and not
        enforced. Advisory.                          clause to be confirmed
  instances-repeated-line  A role has more than one `instances:` line.
                                                     clause to be confirmed
  instances-min-above-max  A role's `instances:` minimum is above its
        maximum.                                     clause to be confirmed
  instances-zero-maximum  `instances: 0` or `0..0`: the role allows no
        occurrences.                                 clause to be confirmed
  instances-too-many-fillers  A role has more distinct fillers than its
        maximum (1 with no `instances:` line; none for a domain's
        controlled role). Fills are `fills` statements and a federation's
        `member: C fills R` (the filler is the represented_by object,
        else C). A Community or Federation fill that names a role not
        declared there is reported as such and not counted.
                                                     clause to be confirmed
  instances-duplicate-filler  One filler named more than once for one
        role; it counts once towards the maximum.    clause to be confirmed
  role-name-duplicate  Two roles with one name in one Community, Federation
        or Domain.                                   clause to be confirmed
  W-isa-not-read  `isa` on a community or a role: nothing is inherited.
        Advisory.                                    clause to be confirmed
  W-instances-not-modelled  A Community or Federation role whose maximum is
        above 1: the run time and verifier treat it as one role. Advisory.
                                                     clause to be confirmed
  W-role-label-shared  A role label that two or more Communities,
        Federations or Domains declare and nothing names outside its own
        declarations: the run time does not tell the roles apart. Advisory.
                                                     clause to be confirmed
  role-label-shared-used  A role label that two or more Communities,
        Federations or Domains declare and something names (a fills
        statement of any kind, a role cross-reference, a plain-name role
        field; qualified or not). One error per label.
                                                     clause to be confirmed
  role-label-ambiguous  A bare label on a plain-name role field (effect
        from / to, Authorization to_role) that two or more communities
        declare, written outside all of them: write Community.role.
                                                     clause to be confirmed
  role-qualifier-unknown  A written Community.role on a plain-name role
        field whose community does not exist or does not declare the role.
                                                     clause to be confirmed
  effect-role-needs-each-one  `effect create|transfer ... to R` or
        `transfer ... from R` with no `each` / `one`, where R allows other
        than one occurrence. clone and activate are not checked.
                                                     clause to be confirmed
  AM-31-V1  Authorization authority must be a party.               §6.6.4
  AM-31-V2  Revocable authorization must name an on_revocation
        embargo.                                                   AM-31
  AM-31-V3  Authorization must specify exactly one of to_agent
        or to_role.                                                AM-31 §4.0
  AM-31-V4  Authorization grants_permit must reference a
        permit-kind token.                                         §6.4.5
  AM-31-V5  Authorization on_revocation must reference a
        declared embargo-kind token.                                §6.4.4

Usage
-----
    from el_validator import validate_spec
    errors = validate_spec(model)   # returns list[str]
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set, Tuple

# 2.1.0-7: the date and instant helpers moved to el_engine (shared with date
# deadlines); the 2.1.0-2 rules use them from there.
from el_engine import _calendar_date, _embargo_coverage, _instant_moment, _instant_problem


# ── Helpers ───────────────────────────────────────────────────────────────────

def _cls(obj) -> str:
    return type(obj).__name__


def _obj_name(obj) -> str:
    return getattr(obj, "name", None) or ""


def _collect(model, cls_name: str) -> List[Any]:
    return [e for e in model.elements if _cls(e) == cls_name]


def _name_set(model, cls_name: str) -> Set[str]:
    return {e.name for e in _collect(model, cls_name)}


def _find(model, cls_name: str, name: str) -> Optional[Any]:
    for e in _collect(model, cls_name):
        if getattr(e, "name", None) == name:
            return e
    return None


_AGENT_KINDS = {"party", "agent"}


# ── Main entry-point ──────────────────────────────────────────────────────────

def validate_spec(model) -> List[str]:
    """
    Run all semantic rules against a parsed EnterpriseSpec model.
    Returns a (possibly empty) list of human-readable error strings.
    """
    errors: List[str] = []

    # Pre-index objects and communities for cross-reference checks
    all_objects: Dict[str, Any] = {
        e.name: e for e in _collect(model, "EnterpriseObject")
    }
    all_tokens: Dict[str, Any] = {
        e.name: e for e in _collect(model, "DeonticToken")
    }
    # Domain inherits Community in Python (AM-25) and is a valid MemberRef target,
    # so it must be included here for V-12 not to falsely flag Domain members.
    all_communities: Dict[str, Any] = {
        e.name: e
        for e in model.elements
        if _cls(e) in ("Community", "Domain")
    }
    all_policies: Dict[str, Any] = {
        e.name: e for e in _collect(model, "Policy")
    }
    commitments: List[Any] = _collect(model, "Commitment")
    delegations: List[Any] = _collect(model, "Delegation")

    # V-01 through V-06, V-14 — per Community
    for community in _collect(model, "Community"):
        errors.extend(_validate_community(community))

    # V-01 for Federation — AM-25 made objective mandatory on federation (§7.7)
    for fed in _collect(model, "Federation"):
        if not getattr(fed, "objective", None):
            errors.append(
                f"[V-01] Federation '{fed.name}' must have an objective. (§7.7)"
            )

    # V-07, V-08 — delegation structural rules
    errors.extend(_validate_delegations(delegations, commitments, all_objects, model))

    # AM-31-V1..V5 — authorization structural rules
    for a in _collect(model, "Authorization"):
        errors.extend(_validate_authorization(a, all_objects, all_tokens))

    # V-09 — single holder per token
    errors.extend(_validate_token_holders(model, all_tokens))

    # V-10 — commitment actor must be party/agent
    for c in commitments:
        errors.extend(_validate_commitment(c, all_objects))

    # V-11 — prescription actor rules
    for p in _collect(model, "Prescription"):
        errors.extend(_validate_prescription(p, all_objects))

    # V-12 — federation member references
    for fed in _collect(model, "Federation"):
        errors.extend(_validate_federation(fed, all_communities))

    # V-13 — pessimistic enforcement mechanism
    for pol in all_policies.values():
        errors.extend(_validate_policy(pol))

    # 2.1.0-2 — typed policy values: type, calendar date, instant,
    # range ends, currency code (clause to be confirmed)
    errors.extend(_validate_policy_value_types(model))
    errors.extend(_validate_calendar_dates(model))
    errors.extend(_validate_instants(model))
    errors.extend(_validate_range_ends(model))
    errors.extend(_validate_currency_codes(model))

    # 2.2.0-11 — options sets (clause to be confirmed)
    errors.extend(_validate_option_duplicates(model))
    errors.extend(_validate_option_set_names(model))

    # 2.1.0-13 — comparisons and envelopes (clause to be confirmed)
    errors.extend(_validate_comparison_types(model))
    errors.extend(_validate_fact_key_clash(model))
    errors.extend(_validate_comparison_in_step(model))
    errors.extend(_validate_envelope_currency(model))
    errors.extend(_validate_envelope_membership(model))

    # 2.1.0-14 — strict burden discharged only through a precondition (advisory)
    errors.extend(_validate_strict_precondition(model))

    # 2.1.0-19 — standing duties (clause to be confirmed)
    errors.extend(_validate_standing_fields(model))
    errors.extend(_validate_standing_in_group(model))
    errors.extend(_validate_term_end_type(model))
    errors.extend(_validate_standing_no_end(model))
    errors.extend(_validate_standing_shared_fact(model))
    errors.extend(_validate_standing_not_modelled(model))   # 2.1.0-20

    # 2.2.0-9 — policy-fed deadlines (clause to be confirmed)
    errors.extend(_validate_deadline_policy_type(model))

    # V-14 — PolicyRef targets in communities
    for community in all_communities.values():
        errors.extend(_validate_policy_refs(community))

    # V-15 — delegation obligation chain continuity
    errors.extend(_validate_obligation_chain(commitments, delegations, model))

    # V-NEW-19 — CommunityObject.abstracts must resolve (AM-26)
    errors.extend(_validate_community_objects(model, all_communities))

    # V-NEW-21 — Domain controlling/controlled filler, either syntax (AM-40)
    errors.extend(_validate_domain_controlling_controlled(model))

    # V-NEW-22 — 'fills' names a role of the same element (AM-114, §7.8.2)
    errors.extend(_validate_role_fillers(model))

    # Role types: `instances:` bounds, fill counts, role names and isa.
    errors.extend(_validate_instances_repeated_line(model))
    errors.extend(_validate_instances_min_above_max(model))
    errors.extend(_validate_instances_zero_maximum(model))
    errors.extend(_validate_instances_too_many_fillers(model))
    errors.extend(_validate_instances_duplicate_filler(model))
    errors.extend(_validate_role_name_duplicate(model))
    errors.extend(_validate_isa_not_read(model))
    errors.extend(_validate_instances_not_modelled(model))

    # Role labels: looked up per community; a label shared by two or more
    # communities; Community.role on plain-name fields; each / one.
    errors.extend(_validate_role_label_shared(model))
    errors.extend(_validate_role_label_shared_used(model))
    errors.extend(_validate_role_label_ambiguous(model))
    errors.extend(_validate_role_qualifier(model))
    errors.extend(_validate_effect_role_each_one(model))

    # V-16a — TokenGroup member provenance check (§6.4.2)
    errors.extend(_validate_token_group_provenance(model))

    # V-16b — singleton SatisfactionCondition warning (AM-29)
    errors.extend(_validate_satisfaction_singleton(model))

    # W-16c — multi-parent notice (AM-90, §7.10.1)
    errors.extend(_validate_multi_parent_notice(model))

    # W-16d — same-token conflict (AM-90, §6.4.1)
    errors.extend(_validate_same_token_conflict(model))

    # W-16e — standing principal_of multi-parent notice (AM-91, §7.10.1)
    errors.extend(_validate_standing_multi_parent_notice(model))

    # W-16f — action leaves a co-granting authority unconsulted (AM-94, §6.6.4, §6.4.6)
    errors.extend(_validate_unconsulted_permit_authority(model))

    # W-16g — declared-parent union across all channels (AM-95, §7.10.1)
    errors.extend(_validate_all_channel_multi_parent_notice(model))

    # W-16h — ungrantable permit requirement (AM-96, §6.4.6, §7.10.1)
    errors.extend(_validate_ungrantable_permit_requirement(model))

    # W-18 — embargo for_action outside its naming Actions (AM-102, §6.4.4, §6.4.6)
    errors.extend(_validate_embargo_for_action_consistency(model))

    # W-19 — strict burden without a measurable deadline (AM-103, §6.4.3, §7.8.7)
    errors.extend(_validate_strict_burden_deadline(model))

    # W-20 — strict burden no ViolationResponse names (AM-103, §6.3.8, §7.8.6)
    errors.extend(_validate_strict_burden_violation_response(model))

    # W-21 — terminate response with nothing to revoke (AM-104, §6.3.8, §7.8.6, §6.6.4)
    errors.extend(_validate_terminate_response_target(model))

    # W-22 — escalate response that obligates nobody (AM-104, §6.3.8, §7.8.6 NOTE 2)
    errors.extend(_validate_escalate_response_burden(model))

    # W-23 — escalate_to must be a party; the dormant V-NEW-16 (AM-104, §6.3.8, §7.4)
    errors.extend(_validate_escalate_to_party(model))

    # V-NEW-23 — revoked Authorizations: revocable, embargo, obligates' grant (AM-115, §6.6.4)
    errors.extend(_validate_response_revocations(model))

    # response-permit-authority — suspended or expired Authorizations: obligates'
    # grant (2.5.0-2; clause to be confirmed)
    errors.extend(_validate_response_permit_authority(model))

    # V-NEW-24 — declaration actions: strict burden, under a permit (AM-115,
    # 2.3.0-5; §6.3.8, §6.6.5, §7.10.4)
    errors.extend(_validate_declaration_actions(model))

    # V-NEW-25 — creates_burden_for_role needs creates_burden (AM-115, §7.8.6 NOTE 2)
    errors.extend(_validate_response_role_target(model))

    # W-29 — creates_burden_for_role names an unfilled role (AM-115, §7.8.2)
    errors.extend(_validate_response_role_filled(model))

    # 2.3.0-5 — responses to and declarations of permit and embargo violations
    # (§6.3.8, §6.6.5, §7.8.6 NOTE 2)
    errors.extend(_validate_breach_response_duty(model))
    errors.extend(_validate_refused_attempts_burden(model))
    errors.extend(_validate_breach_undeclarable(model))

    # W-24 — eventual burden that can never be violated (AM-108, §6.4.3, §7.8.7)
    errors.extend(_validate_unviolatable_eventual_burden(model))

    # W-25 — deadline with a number but no recognised time unit (AM-111, §6.4.3, §7.8.7)
    errors.extend(_validate_deadline_without_unit(model))

    # 2.1.0-8 — date deadlines not measured or invalid; several durations (§6.4.3, §7.8.7)
    errors.extend(_validate_date_deadlines(model))

    # W-26 — discharged_by event that no action emits (AM-113, §6.4.3, §7.8.7)
    errors.extend(_validate_undischargeable_event_burden(model))

    # W-27/W-28 — burden/permit whose action no role filler may perform (AM-114, §7.8.2)
    errors.extend(_validate_role_filler_performers(model))

    # W-burden-not-modelled — burden with no root (§7.8.7, §6.4.1, §7.10.3)
    errors.extend(_validate_burden_not_modelled(model))

    # 2.4.0-4 — an action fills a role (§7.8.2, §7.6.2, §7.6.3)
    errors.extend(_validate_fill_one_filler(model))
    errors.extend(_validate_fill_filled_role(model))
    errors.extend(_validate_fill_excluded_role(model))
    errors.extend(_validate_fill_not_modelled(model))

    # 2.5.0-1 — an Authorization's duration is not enforced (clause to be confirmed)
    errors.extend(_validate_authorization_duration(model))

    # 2.5.0-1 — strict burden discharged only under a timed permit (clause to be confirmed)
    errors.extend(_validate_strict_timed_permit(model))

    # an embargo's deadline is not enforced (clause to be confirmed)
    errors.extend(_validate_embargo_deadline(model))

    # V-17 — Burden/Embargo for_action conflict (§6.4.3, §6.4.4)
    errors.extend(_validate_burden_embargo_conflict(model))

    return errors


# ── Per-rule implementations ──────────────────────────────────────────────────

def _validate_community(c) -> List[str]:
    errors: List[str] = []
    cname = c.name

    # V-01: exactly one objective (grammar enforces presence; this
    # catches if grammar changes to allow 0 objectives).
    if not hasattr(c, "objective") or c.objective is None:
        errors.append(
            f"[V-01] Community '{cname}' must have exactly one objective. (§7.7)"
        )

    # Collect role and process names for forward-reference checks
    role_names = {r.name for r in getattr(c, "roles", [])}
    process_names = {p.name for p in getattr(c, "processes", [])}

    # V-05: assignment policy roles must exist.
    # AM-21: contract dissolved — assignment_policies is now a direct field on Community.
    for ap in getattr(c, "assignment_policies", []):
        if ap.role_name not in role_names:
            errors.append(
                f"[V-05] Community '{cname}': assignment_policy references "
                f"unknown role '{ap.role_name}'. (§7.8.2)"
            )

    # V-06: sub-objective assignments
    obj = getattr(c, "objective", None)
    if obj:
        for so in getattr(obj, "sub_objectives", []):
            if so.assigned_to_name:
                if so.assigned_to_kind == "role" and so.assigned_to_name not in role_names:
                    errors.append(
                        f"[V-06] Community '{cname}', sub-objective '{so.name}': "
                        f"assigned_to role '{so.assigned_to_name}' not declared. (§7.7)"
                    )
                if so.assigned_to_kind == "process" and so.assigned_to_name not in process_names:
                    errors.append(
                        f"[V-06] Community '{cname}', sub-objective '{so.name}': "
                        f"assigned_to process '{so.assigned_to_name}' not declared. (§7.7)"
                    )

    # V-02, V-03, V-04: process / step rules
    for proc in getattr(c, "processes", []):
        proc_errors = _validate_process(proc, cname)
        errors.extend(proc_errors)

    return errors


def _validate_process(proc, community_name: str) -> List[str]:
    errors: List[str] = []
    pname = proc.name
    prefix = f"Community '{community_name}', process '{pname}'"

    # V-02
    if not getattr(proc, "steps", []):
        errors.append(f"[V-02] {prefix}: must have at least one step. (§7.8.5)")

    # V-04
    if not getattr(proc, "initiation", "").strip():
        errors.append(f"[V-04] {prefix}: must declare 'initiates'. (§7.8.5)")
    if not getattr(proc, "termination", "").strip():
        errors.append(f"[V-04] {prefix}: must declare 'terminates'. (§7.8.5)")

    # V-03: every step — steps now use items*=StepBodyItem
    for step in getattr(proc, "steps", []):
        step_items = getattr(step, "items", [])
        has_actor = any(_cls(i) == "ActorRef" for i in step_items)
        # Also check legacy .actors for forward compat
        if not has_actor and not getattr(step, "actors", []):
            errors.append(
                f"[V-03] {prefix}, step '{step.name}': "
                f"must have at least one actor. (§7.8.5)"
            )

    return errors


def _validate_delegations(
    delegations: List[Any],
    commitments: List[Any],
    all_objects: Dict[str, Any],
    model: Any,
) -> List[str]:
    """V-07/V-08/V-NEW-10 over every Delegation.

    AM-92: V-08 is now token-aware and order-independent — see
    _validate_sub_delegation() below for the algorithm and rationale.
    """
    errors: List[str] = []

    from el_reasoner import delegation_graph
    graph = delegation_graph(model)
    links_by_name: Dict[str, Any] = {
        link.delegation_name: link
        for links in graph.values()
        for link in links
        if not link.structural
    }
    incoming_by_agent: Dict[str, List[Any]] = {}
    for links in graph.values():
        for link in links:
            if link.structural:
                continue
            incoming_by_agent.setdefault(link.to_obj, []).append(link)

    for d in delegations:
        dname = d.name

        # V-07: delegator and delegate must be declared objects of kind party|agent
        delegator_obj = all_objects.get(getattr(d.delegator, "name", None))
        delegate_obj  = all_objects.get(getattr(d.delegate, "name", None))

        if delegator_obj and delegator_obj.kind not in _AGENT_KINDS:
            errors.append(
                f"[V-07] Delegation '{dname}': delegator '{delegator_obj.name}' "
                f"must be 'party' or 'agent' (found '{delegator_obj.kind}'). (§7.10.1)"
            )
        if delegate_obj and delegate_obj.kind not in _AGENT_KINDS:
            errors.append(
                f"[V-07] Delegation '{dname}': delegate '{delegate_obj.name}' "
                f"must be 'party' or 'agent' (found '{delegate_obj.kind}'). (§7.10.1)"
            )

        # V-08: sub-delegation check (AM-92)
        if delegator_obj and delegator_obj.kind == "agent":
            errors.extend(_validate_sub_delegation(
                d, dname, delegator_obj.name, incoming_by_agent, links_by_name
            ))

        # V-NEW-10: transfers_burden and transfers_token_group are mutually
        # exclusive — a delegation either transfers a single burden or a
        # token group, not both. (§6.6.6, §7.10.1)
        if getattr(d, "burden", None) and getattr(d, "token_group", None):
            errors.append(
                f"[V-NEW-10] Delegation '{dname}' declares both "
                f"'transfers_burden' and 'transfers_token_group' "
                f"— these are mutually exclusive."
            )

    return errors


def _validate_sub_delegation(
    d: Any,
    dname: str,
    agent_name: str,
    incoming_by_agent: Dict[str, List[Any]],
    links_by_name: Dict[str, Any],
) -> List[str]:
    """V-08 (AM-92): d's delegator (agent_name) is an agent, so d is a
    sub-delegation — it requires that every incoming, genuine (non-
    structural) Delegation to agent_name which actually transfers one of
    d's own tokens permits sub-delegation.

    Token-aware (S1): for each token T that d structurally transfers
    (transfers_burden, or its transfers_token_group's members — read off
    delegation_graph()'s already-extracted DelegationLink fields, not
    re-derived here), find the incoming Delegation(s) to agent_name that
    structurally name T. If any such Delegation has
    sub_delegation_allowed=false, that is a genuine V-08 violation for T.

    Order-independent by construction (S3): "the incoming Delegations to
    agent_name" is looked up from a pre-built structural index, not by
    scanning for "the first" one — there is no first here, only the set
    of genuine parents.

    Conservative fallback (S2): if T is not named by ANY incoming
    Delegation, or d itself has neither transfers_burden nor
    transfers_token_group set at all, this falls back to the pre-AM-92
    check: every incoming Delegation to agent_name must permit
    sub-delegation, regardless of what it transfers. For a single-parent
    agent this is IDENTICAL to the pre-AM-92 verdict AND to the pre-AM-92
    message text (no token named) — confirmed empirically against every
    tracked scenario (zero diffs) as part of AM-92's recon.

    Deliberate scope boundary, not an oversight: an incoming Delegation
    with NEITHER transfers_burden nor transfers_token_group set can never
    S1-match a token (it has no structural token to match against) — it
    only ever participates in the S2 fallback. So if some OTHER incoming
    Delegation structurally matches and permits T, a neither-field
    incoming Delegation to the same agent does not block T even though it
    itself forbids sub-delegation in general — S1's per-token match is
    authoritative once it succeeds; S2 only applies when no incoming
    Delegation makes any structural claim on T at all.

    One error per (d, forbidding parent Delegation) — deduplicated: if one
    parent forbids several of d's tokens, they are all named, sorted and
    comma-joined, in a single error, not one error per token."""
    incoming = incoming_by_agent.get(agent_name, [])
    link_d = links_by_name.get(dname)
    tokens_d: Set[str] = set()
    if link_d:
        if link_d.burden_name:
            tokens_d.add(link_d.burden_name)
        tokens_d |= set(link_d.token_group_members)

    forbidding_tokens: Dict[str, Set[str]] = {}

    def _mark(parent_name: str, token: Optional[str]) -> None:
        forbidding_tokens.setdefault(parent_name, set())
        if token is not None:
            forbidding_tokens[parent_name].add(token)

    if tokens_d:
        for token in sorted(tokens_d):
            matching = [
                inc for inc in incoming
                if inc.burden_name == token or token in inc.token_group_members
            ]
            if matching:
                for inc in matching:
                    if not inc.sub_delegation_allowed:
                        _mark(inc.delegation_name, token)
            else:
                # S2: this specific token is unmatched by any incoming Delegation
                for inc in incoming:
                    if not inc.sub_delegation_allowed:
                        _mark(inc.delegation_name, None)
    else:
        # S2: d has neither transfers_burden nor transfers_token_group
        for inc in incoming:
            if not inc.sub_delegation_allowed:
                _mark(inc.delegation_name, None)

    errors: List[str] = []
    for parent_name in sorted(forbidding_tokens):
        toks = forbidding_tokens[parent_name]
        if toks:
            token_list = ", ".join(f"'{t}'" for t in sorted(toks))
            errors.append(
                f"[V-08] Delegation '{dname}': agent '{agent_name}' "
                f"attempts to sub-delegate {token_list} but parent delegation "
                f"'{parent_name}' has sub_delegation_allowed=false. (§7.10.1)"
            )
        else:
            errors.append(
                f"[V-08] Delegation '{dname}': agent '{agent_name}' "
                f"attempts to sub-delegate but parent delegation "
                f"'{parent_name}' has sub_delegation_allowed=false. (§7.10.1)"
            )
    return errors


def _validate_authorization(a, all_objects: Dict[str, Any], all_tokens: Dict[str, Any]) -> List[str]:
    """AM-31: Authorization must be a well-formed empowerment. (§6.6.4, §7.10.2)"""
    errors: List[str] = []
    aname = a.name

    # AM-31-V1: authority must be a party — agents cannot grant authorizations
    authority_obj = all_objects.get(getattr(a.authority, "name", None))
    if authority_obj and authority_obj.kind != "party":
        errors.append(
            f"[AM-31-V1] Authorization '{aname}': authority must be a party "
            f"(§6.6.4); agents cannot grant authorizations "
            f"(found '{authority_obj.kind}')."
        )

    # AM-31-V2: revocable authorization must name an on_revocation embargo
    # (on_revocation_embargo is a plain ID: absent → "" per textX default, not None)
    if getattr(a, "revocable", False) and not getattr(a, "on_revocation_embargo", ""):
        errors.append(
            f"[AM-31-V2] Authorization '{aname}' is revocable but declares "
            f"no on_revocation embargo; withdrawal has no architectural effect."
        )

    # AM-31-V3: exactly one of to_agent / to_role
    # (authorized_role is a plain ID: absent → "" per textX default, not None)
    has_agent = getattr(a, "authorized_agent", None) is not None
    has_role = bool(getattr(a, "authorized_role", ""))
    if has_agent == has_role:
        errors.append(
            f"[AM-31-V3] Authorization '{aname}' must specify exactly one of "
            f"to_agent or to_role (AM-31 §4.0)."
        )

    # AM-31-V4: grants_permit must reference a permit-kind token
    permit_tok = getattr(a, "permit", None)
    if permit_tok is not None and getattr(permit_tok, "kind", None) != "permit":
        errors.append(
            f"[AM-31-V4] Authorization '{aname}' grants_permit must reference "
            f"a permit token (found kind '{getattr(permit_tok, 'kind', None)}')."
        )

    # AM-31-V5: on_revocation embargo must resolve to a declared embargo token
    # (on_revocation_embargo is a plain ID: absent → "" per textX default, not None)
    embargo_name = getattr(a, "on_revocation_embargo", "")
    if embargo_name:
        embargo_tok = all_tokens.get(embargo_name)
        if embargo_tok is None or getattr(embargo_tok, "kind", None) != "embargo":
            errors.append(
                f"[AM-31-V5] Authorization '{aname}' on_revocation references "
                f"'{embargo_name}' which is not a declared embargo."
            )

    return errors


def _validate_token_holders(model, all_tokens: Dict[str, Any]) -> List[str]:
    """
    V-09: A deontic token is held by exactly one active enterprise object. (§6.4.1)
    Check for tokens declared as 'holds' in more than one top-level ObjectDecl.
    """
    errors: List[str] = []
    token_holders: Dict[str, List[str]] = {}

    # After P2, body is dissolved — holds_tokens is a direct List[DeonticToken] on the object.
    for obj in [e for e in model.elements if _cls(e) == "EnterpriseObject"]:
        for token in getattr(obj, "holds_tokens", []):
            token_name = getattr(token, "name", None)
            if token_name:
                token_holders.setdefault(token_name, []).append(obj.name)

    for token_name, holders in token_holders.items():
        if len(holders) > 1:
            errors.append(
                f"[V-09] Token '{token_name}' is held by multiple objects: "
                f"{holders}. A deontic token must be held by exactly one "
                f"active enterprise object. (§6.4.1)"
            )

    return errors


def _validate_commitment(c, all_objects: Dict[str, Any]) -> List[str]:
    """V-10: Commitment actor must be party or agent. (§6.6.2)"""
    errors: List[str] = []
    actor_name = getattr(c.actor, "name", None)
    obj = all_objects.get(actor_name)
    if obj and obj.kind not in _AGENT_KINDS:
        errors.append(
            f"[V-10] Commitment '{c.name}': actor '{actor_name}' "
            f"must be 'party' or 'agent' (found '{obj.kind}'). (§6.6.2)"
        )
    return errors


def _validate_prescription(p, all_objects: Dict[str, Any]) -> List[str]:
    """V-11: Prescription actor must be party/agent or hold a prescription permit. (§7.10.5)"""
    errors: List[str] = []
    actor_name = getattr(p.actor, "name", None)
    obj = all_objects.get(actor_name)
    has_permit = getattr(p, "permit", None) is not None
    if obj and obj.kind not in _AGENT_KINDS and not has_permit:
        errors.append(
            f"[V-11] Prescription '{p.name}': actor '{actor_name}' is not a "
            f"party/agent and no requires_permit is declared. (§7.10.5)"
        )
    return errors


def _validate_federation(fed, all_communities: Dict[str, Any]) -> List[str]:
    """V-12: Federation members must reference declared communities. (§7.5.2)"""
    errors: List[str] = []
    # AM-26: members is now List[MemberRef]; dereference .community for name check
    for member in getattr(fed, "members", []):
        community = getattr(member, "community", None)
        member_name = getattr(community, "name", None)
        if member_name and member_name not in all_communities:
            errors.append(
                f"[V-12] Federation '{fed.name}': member '{member_name}' "
                f"is not a declared community. (§7.5.2)"
            )
    return errors


def _validate_community_objects(model, all_communities: Dict[str, Any]) -> List[str]:
    """V-NEW-19: CommunityObject.abstracts must reference a declared community. (§6.2.2, §7.8.3)"""
    errors: List[str] = []
    for co in _collect(model, "CommunityObject"):
        if co.abstracts is None:
            errors.append(
                f"[V-NEW-19] CommunityObject '{co.name}' must declare 'abstracts' "
                f"referencing a Community or Domain. (§6.2.2, §7.8.3)"
            )
        else:
            abstracted_name = getattr(co.abstracts, "name", None)
            if abstracted_name and abstracted_name not in all_communities:
                errors.append(
                    f"[V-NEW-19] CommunityObject '{co.name}': 'abstracts' references "
                    f"'{abstracted_name}' which is not a declared community. (§7.8.3)"
                )
    return errors


def _validate_policy(pol) -> List[str]:
    """V-13: Policed-pessimistic policies must declare a mechanism. (§7.9.4)"""
    errors: List[str] = []
    enforcement = getattr(pol, "enforcement", None)
    if enforcement and getattr(enforcement, "mode", None) == "pessimistic":
        if not getattr(enforcement, "mechanism", "").strip():
            errors.append(
                f"[V-13] Policy '{pol.name}': pessimistic enforcement requires "
                f"a 'mechanism' description. (§7.9.4)"
            )
    return errors


# ── 2.1.0-2: typed policy values ──────────────────────────────────────────────
#
# Five checks over every Policy and NormativePolicy value: its initial_value,
# each value of a list envelope rule ('one of', 'set of', 'list of') and each
# end of a 'range of [a to b]' rule. The DSL compares typed values; it does
# not compute with them. Envelope membership is not checked here.

_TYPED_CITATION = "(clause to be confirmed)"

# Policy type keyword -> value kinds it accepts. 'number' is an alias of
# 'decimal'. A type that is not a keyword (an ID) is not checked.
_TYPE_ACCEPTS = {
    "integer":    {"integer", "interval"},
    "decimal":    {"decimal", "integer", "interval"},
    "number":     {"decimal", "integer", "interval"},
    "percentage": {"percentage"},
    "amount":     {"amount"},
    "string":     {"name"},
    "boolean":    {"boolean"},
    "duration":   {"duration"},
    "date":       {"date"},
    "instant":    {"instant"},
}

# Three-letter abbreviations of a duration unit, read by currency-code to
# suggest the duration an author probably meant ("5 min", "5 hrs").
_DURATION_ABBREVIATIONS = {
    "min": "minute", "hrs": "hour", "dys": "day", "wks": "week",
    "mth": "month", "mos": "month", "mon": "month", "yrs": "year",
}


def _value_kind(v) -> Optional[str]:
    """2.1.0-2: the kind of a parsed policy value or range end.
    2.1.0-4: the engine's policy_value_kind(), so the validator and the
    seeded WorldState.policy_values agree on kinds."""
    from el_engine import policy_value_kind
    return policy_value_kind(v)


def _number_text(n) -> str:
    # A Decimal in plain notation, never an exponent (str(Decimal) may be 1E-7).
    return format(n, "f") if isinstance(n, Decimal) else str(n)


def _value_text(v) -> str:
    """2.1.0-2: a policy value as written, for messages."""
    kind = _value_kind(v)
    if kind in ("instant", "date"):
        return v.value
    if kind == "duration":
        return f"{v.value} {v.unit}"
    if kind == "percentage":
        return f"{_number_text(v.value)}%"
    if kind == "amount":
        return f"{_number_text(v.value)} {v.code}"
    if kind == "interval":
        return f"{v.lower}..{v.upper}"
    if kind == "boolean":
        return "true" if v else "false"
    if kind == "decimal":
        return _number_text(v)
    if kind == "name":
        return f'"{v}"'
    return str(v)


def _value_form_fault(v) -> bool:
    """2.1.0-2: True when calendar-date or instant-valid reports v;
    range-ends then skips the range, so one fault gives one error."""
    kind = _value_kind(v)
    if kind == "date":
        return _calendar_date(v.value) is None
    if kind == "instant":
        return _instant_moment(v.value) is None
    return False


def _typed_policies(model) -> List[Any]:
    return [e for e in model.elements if _cls(e) in ("Policy", "NormativePolicy")]


def _policy_values(pol):
    """2.1.0-2: (where, value) for each value of a policy: initial_value,
    list envelope values and range ends."""
    if getattr(pol, "initial_value", None) is not None:
        yield "initial_value", pol.initial_value
    envelope = getattr(pol, "envelope", None)
    for rule in (getattr(envelope, "envelope_rules", None) or []):
        if rule.kind == "range":
            yield "envelope range low end", rule.lower
            yield "envelope range high end", rule.upper
        else:
            for v in rule.values:
                yield f"envelope '{rule.kind} of' value", v


def _policy_label(pol) -> str:
    return f"{_cls(pol)} '{pol.name}'"


def _validate_policy_value_types(model) -> List[str]:
    """policy-value-type (2.1.0-2): each value matches its policy's keyword
    type. An ID type (an options set) is not checked. 2.2.0-11: an ID type
    that names a declared options set is checked (_option_value_errors());
    one that names none stays unchecked and silent, as in 2.1.0."""
    errors: List[str] = []
    for pol in _typed_policies(model):
        accepts = _TYPE_ACCEPTS.get(getattr(pol, "policy_type", None) or "")
        if accepts is None:
            errors.extend(_option_value_errors(pol))   # 2.2.0-11
            continue
        article = "an" if pol.policy_type[0] in "aeiou" else "a"
        for where, v in _policy_values(pol):
            if _value_kind(v) not in accepts:
                errors.append(
                    f"[policy-value-type] {_policy_label(pol)}: {where} "
                    f"{_value_text(v)} is not {article} {pol.policy_type} value. "
                    f"{_TYPED_CITATION}"
                )
    return errors


def _option_value_errors(pol) -> List[str]:
    """policy-value-type (2.2.0-11) for a policy whose type names a declared
    options set: each value (initial_value, envelope values, range ends) is
    one of its options. A quoted string and a bare name both read as text,
    so "approved" is accepted as the option approved."""
    from el_engine import policy_options
    options = policy_options(pol)
    if options is None:
        return []
    return [
        f"[policy-value-type] {_policy_label(pol)}: {where} {_value_text(v)} "
        f"is not one of the options of '{pol.policy_type}' [{', '.join(options)}]. "
        f"{_TYPED_CITATION}"
        for where, v in _policy_values(pol)
        if not (_value_kind(v) == "name" and v in options)
    ]


def _option_sets(model) -> List[Any]:
    return [e for e in model.elements if _cls(e) == "OptionSet"]


def _validate_option_duplicates(model) -> List[str]:
    """option-duplicate (2.2.0-11): an options set lists each option once.
    One message per repeated option. The options are plain names, so the
    grammar keeps the repeat."""
    errors: List[str] = []
    for oset in _option_sets(model):
        seen: Set[str] = set()
        repeated: List[str] = []
        for opt in oset.options or []:
            if opt in seen and opt not in repeated:
                repeated.append(opt)
            seen.add(opt)
        errors.extend(f"[option-duplicate] Options '{oset.name}': option '{opt}' is "
                      f"listed more than once. {_TYPED_CITATION}" for opt in repeated)
    return errors


def _validate_option_set_names(model) -> List[str]:
    """option-set-name (2.2.0-11): an options set named like a policy type
    keyword can never be used: `policy P : date` is a date policy, so it
    never takes the options."""
    from el_engine import POLICY_TYPE_KEYWORDS
    return [
        f"[option-set-name] Options '{oset.name}': '{oset.name}' is a policy type "
        f"keyword, so a policy of type {oset.name} takes {oset.name} values, never "
        f"these options. Rename the options set. {_TYPED_CITATION}"
        for oset in _option_sets(model) if oset.name in POLICY_TYPE_KEYWORDS
    ]


def _validate_calendar_dates(model) -> List[str]:
    """calendar-date (2.1.0-2): a Date, or an Instant's date part, is a
    real calendar date."""
    errors: List[str] = []
    for pol in _typed_policies(model):
        for where, v in _policy_values(pol):
            if _value_kind(v) in ("date", "instant") and \
                    _calendar_date(v.value[:10]) is None:
                errors.append(
                    f"[calendar-date] {_policy_label(pol)}: {where} "
                    f"{v.value} is not a calendar date. {_TYPED_CITATION}"
                )
    for label, cmp, where in _comparison_literals(model):   # 2.2.0-6
        v = cmp.literal
        if _value_kind(v) in ("date", "instant") and _calendar_date(v.value[:10]) is None:
            errors.append(f"[calendar-date] {label}: {where} {_comparison_text(cmp)}: limit "
                          f"{v.value} is not a calendar date. {_TYPED_CITATION}")
    return errors


def _validate_instants(model) -> List[str]:
    """instant-valid (2.1.0-2): an Instant's time of day and UTC offset are
    in range. The grammar requires the offset."""
    errors: List[str] = []
    for pol in _typed_policies(model):
        for where, v in _policy_values(pol):
            if _value_kind(v) != "instant":
                continue
            problem = _instant_problem(v.value)
            if problem is not None:
                errors.append(
                    f"[instant-valid] {_policy_label(pol)}: {where} {v.value} "
                    f"is not an instant: {problem}. {_TYPED_CITATION}"
                )
    for label, cmp, where in _comparison_literals(model):   # 2.2.0-6
        v = cmp.literal
        problem = _instant_problem(v.value) if _value_kind(v) == "instant" else None
        if problem is not None:
            errors.append(f"[instant-valid] {label}: {where} {_comparison_text(cmp)}: limit "
                          f"{v.value} is not an instant: {problem}. {_TYPED_CITATION}")
    return errors


def _comparison_literals(model):
    """2.2.0-6: (label, comparison, "precondition" or "keeps") for each
    comparison whose limit is a literal."""
    for label, cmp, _ in _comparisons(model):
        if getattr(cmp, "policy", None) is None and cmp.literal is not None:
            yield label, cmp, ("keeps" if label.startswith("Standing duty") else "precondition")


def _range_key(v):
    """2.1.0-2: (family, comparable) for a range end. Integers and decimals
    share the family 'number'. A duration compares in steps through the
    engine's unit table (one step is one minute, a 30-day month, a 365-day
    year). Amounts are compared only within one currency, never converted
    (range-ends checks the currency first)."""
    from el_engine import _DEADLINE_UNIT_SECONDS, _STEP_SECONDS
    kind = _value_kind(v)
    if kind in ("integer", "decimal"):
        return ("number", v)
    if kind in ("percentage", "amount"):
        return (kind, v.value)
    if kind == "duration":
        seconds = v.value * _DEADLINE_UNIT_SECONDS[v.unit.rstrip("s")]
        return ("duration", seconds // _STEP_SECONDS)
    if kind == "date":
        return ("date", _calendar_date(v.value))
    if kind == "instant":
        return ("instant", _instant_moment(v.value))
    return (kind, None)


def _validate_range_ends(model) -> List[str]:
    """range-ends (2.1.0-2): a range's ends are of one kind (amounts in
    one currency) and its low end is not above its high end. A range with
    an end that calendar-date or instant-valid reports is skipped."""
    errors: List[str] = []
    for pol in _typed_policies(model):
        envelope = getattr(pol, "envelope", None)
        for rule in (getattr(envelope, "envelope_rules", None) or []):
            if rule.kind != "range":
                continue
            low, high = rule.lower, rule.upper
            if _value_form_fault(low) or _value_form_fault(high):
                continue
            prefix = (f"[range-ends] {_policy_label(pol)}: range "
                      f"[{_value_text(low)} to {_value_text(high)}]")
            (low_family, low_key), (high_family, high_key) = \
                _range_key(low), _range_key(high)
            if low_family != high_family:
                errors.append(
                    f"{prefix} has ends of different kinds ({_value_kind(low)} "
                    f"and {_value_kind(high)}). {_TYPED_CITATION}"
                )
            elif low_family == "amount" and low.code.upper() != high.code.upper():
                errors.append(
                    f"{prefix} has ends in different currencies ({low.code} "
                    f"and {high.code}); amounts are compared only within one "
                    f"currency. {_TYPED_CITATION}"
                )
            elif low_key > high_key:
                errors.append(
                    f"{prefix} has its low end above its high end. "
                    f"{_TYPED_CITATION}"
                )
    return errors


def _validate_currency_codes(model) -> List[str]:
    """currency-code (2.1.0-2): an Amount's code is three upper-case ASCII
    letters A-Z, the ISO 4217 alphabetic code form. Membership in the code
    list is not checked. A code that abbreviates a duration unit ("5 min",
    "5 hrs") is told how to write the duration it probably meant."""
    errors: List[str] = []
    for pol in _typed_policies(model):
        for where, v in _policy_values(pol):
            if _value_kind(v) != "amount" or re.fullmatch(r"[A-Z]{3}", v.code):
                continue
            message = (
                f"[currency-code] {_policy_label(pol)}: {where} {_value_text(v)} "
                f"has currency code '{v.code}', not three upper-case letters "
                f"A-Z (ISO 4217 form)"
            )
            unit = _DURATION_ABBREVIATIONS.get(v.code.lower())
            if unit is not None and isinstance(v.value, int):
                plural = "" if v.value == 1 else "s"
                message += (f"; if you meant a duration, write it as "
                            f"{v.value} {unit}{plural}")
            elif unit is not None:
                message += (f"; if you meant a duration, write it as a "
                            f"whole number of {unit}s")
            errors.append(f"{message}. {_TYPED_CITATION}")
    return errors


# ── 2.1.0-13: comparisons and envelopes ───────────────────────────────────────

_COMPARABLE_POLICY_TYPES = ("integer", "decimal", "number", "percentage", "amount",
                            "date", "instant", "duration")   # 2.2.0-6: and the time kinds


def _precondition_holders(model):
    """2.1.0-13: (label, preconditions, is_step) for every Action of every
    role, and every Step (nested ones too) of every process."""
    def steps(items):
        for step in items or []:
            yield step
            yield from steps(getattr(step, "sub_steps", None))

    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []) or []:
            for action in getattr(role, "actions", []) or []:
                yield f"Action '{action.name}'", action.preconditions, False
        for process in getattr(el, "processes", []) or []:
            for step in steps(getattr(process, "steps", None)):
                yield f"Step '{step.name}'", step.preconditions, True
    # 2.1.0-19: a standing duty's keeps is a comparison too (comparison-type
    # and fact-key-clash read it; it is never a step)
    for el in _standing_duties(model):
        if el.keeps is not None:
            yield f"Standing duty '{el.name}'", [el.keeps], False


def _standing_duties(model) -> List[Any]:
    return [el for el in model.elements
            if _cls(el) == "DeonticToken" and getattr(el, "standing", False)]


def _comparisons(model):
    for label, preconditions, is_step in _precondition_holders(model):
        for p in preconditions or []:
            if not isinstance(p, str):
                yield label, p, is_step


def _comparison_text(cmp) -> str:
    """A comparison as written: "fact" op limit."""
    policy = getattr(cmp, "policy", None)
    limit = policy.name if policy is not None else _value_text(cmp.literal)
    return f'"{cmp.fact}" {cmp.op} {limit}'


def _comparison_limit_kind(cmp) -> Optional[str]:
    """2.1.0-13: "number", "percentage", "amount in <code>", or None when
    the limit has no comparable value. 2.2.0-6: also "date", "instant" or
    "duration". 2.2.0-12: "option of '<type>'" for a Policy of an options
    type compared with == or != whose value is one of its options."""
    from el_engine import _operand, policy_options
    policy = getattr(cmp, "policy", None)
    typed = getattr(policy, "initial_value", None) if policy is not None else cmp.literal
    options = policy_options(policy) if policy is not None else None
    if options is not None:   # 2.2.0-12: an option, with == and != only
        if cmp.op in ("==", "!=") and _value_kind(typed) == "name" and typed in options:
            return f"option of '{policy.policy_type}'"
        return None
    kind, value = _operand(typed)
    if kind == "amount":
        return f"amount in {value[1]}"
    return kind


def _validate_comparison_types(model) -> List[str]:
    """comparison-type (2.1.0-13): a comparison's limit is a number,
    percentage or amount literal, or a Policy of a comparable type keyword
    with a comparable value; an amount's code has the ISO 4217 form (three
    upper-case letters A-Z), so "60 sec" (read as an amount with code
    'sec'; 2.2.0-4: "60 day" is a duration) is refused. 2.2.0-6: a date,
    instant or duration literal or Policy is accepted too; an invalid date
    or instant is calendar-date's or instant-valid's, not reported here.
    2.2.0-12: a Policy of an options type is accepted with == and != and
    refused with an ordering operator; a value that is not one of its
    options is policy-value-type's, not reported here."""
    from el_engine import policy_options
    errors: List[str] = []
    for label, cmp, _ in _comparisons(model):
        policy = getattr(cmp, "policy", None)
        typed = getattr(policy, "initial_value", None) if policy is not None else cmp.literal
        problem = None
        options = policy_options(policy) if policy is not None else None
        if options is not None:   # 2.2.0-12
            if cmp.op not in ("==", "!="):
                problem = (f"limit {policy.name} is a policy of options type "
                           f"'{policy.policy_type}'; options are compared with == and != only")
            # a value that is not one of the options: policy-value-type reports it
        elif policy is not None and (getattr(policy, "policy_type", None) or "") not in _COMPARABLE_POLICY_TYPES:
            problem = (f"limit {policy.name} is a policy of type "
                       f"'{policy.policy_type}'; a comparison takes a policy of type "
                       f"integer, decimal, number, percentage, amount, date, instant or "
                       f"duration")   # 2.2.0-6
        elif typed is not None and _value_form_fault(typed):
            pass   # 2.2.0-6: calendar-date or instant-valid reports it
        elif _comparison_limit_kind(cmp) is None:
            problem = (f"limit {_value_text(typed) if typed is not None else '?'} is not a "
                       f"number, percentage, amount, date, instant or duration")   # 2.2.0-6
        elif _value_kind(typed) == "amount" and not re.fullmatch(r"[A-Z]{3}", typed.code):
            problem = (f"limit {_value_text(typed)} has currency code '{typed.code}', not three "
                       f"upper-case letters A-Z (ISO 4217 form); a duration's unit is "
                       f"minute, hour, day, week, month or year")   # 2.2.0-4
        if problem is not None:
            where = "keeps" if label.startswith("Standing duty") else "precondition"
            errors.append(f"[comparison-type] {label}: {where} {_comparison_text(cmp)}: "
                          f"{problem}. {_TYPED_CITATION}")
    return errors


def _validate_fact_key_clash(model) -> List[str]:
    """fact-key-clash (2.1.0-13): one fact key read two ways in the
    specification: by a plain precondition (truthy) and by a comparison, or
    by comparisons of different kinds or currencies. One reported value
    cannot satisfy both readings."""
    uses: Dict[str, Dict[str, List[str]]] = {}
    for label, preconditions, _ in _precondition_holders(model):
        for p in preconditions or []:
            if isinstance(p, str):
                key, reading = p, "a plain fact"
            else:
                kind = _comparison_limit_kind(p)
                if kind is None:
                    continue  # comparison-type reports it
                article = "an" if kind.startswith(("amount", "instant", "option")) else "a"
                key, reading = p.fact, f"{article} {kind}"
            uses.setdefault(key, {}).setdefault(reading, []).append(label)
    errors: List[str] = []
    for key, readings in uses.items():
        if len(readings) < 2:
            continue
        shown = "; ".join(f"{reading} in {', '.join(labels)}"
                          for reading, labels in sorted(readings.items()))
        errors.append(f"[fact-key-clash] Fact '{key}' is read in more than one way ({shown}); "
                      f"one reported value cannot satisfy both. Use a different fact key for "
                      f"each reading. {_TYPED_CITATION}")
    return errors


def _validate_comparison_in_step(model) -> List[str]:
    """comparison-in-step (2.1.0-13): no engine path enforces a Step's
    preconditions, so a comparison there would look like a check and do
    nothing. Put it on the Action instead."""
    errors: List[str] = []
    for label, cmp, is_step in _comparisons(model):
        if is_step:
            errors.append(f"[comparison-in-step] {label}: precondition {_comparison_text(cmp)} "
                          f"is never checked: Step preconditions are not enforced. Put the "
                          f"comparison on the Action. {_TYPED_CITATION}")
    return errors


def _envelope_values(pol):
    envelope = getattr(pol, "envelope", None)
    for rule in (getattr(envelope, "envelope_rules", None) or []):
        if rule.kind == "range":
            yield rule, rule.lower
            yield rule, rule.upper
        else:
            for v in rule.values:
                yield rule, v


def _validate_envelope_currency(model) -> List[str]:
    """envelope-currency (2.1.0-13): a Policy whose initial_value is an
    amount and whose envelope holds an amount in another currency. Amounts
    are never converted."""
    errors: List[str] = []
    for pol in _typed_policies(model):
        initial = getattr(pol, "initial_value", None)
        if _value_kind(initial) != "amount":
            continue
        others = sorted({v.code for _, v in _envelope_values(pol)
                         if _value_kind(v) == "amount" and v.code.upper() != initial.code.upper()})
        if others:
            errors.append(f"[envelope-currency] {_policy_label(pol)}: initial_value "
                          f"{_value_text(initial)} is in {initial.code}, but its envelope holds "
                          f"amounts in {', '.join(others)}; amounts are compared only within "
                          f"one currency. {_TYPED_CITATION}")
    return errors


def _member_key(v):
    """2.1.0-13: a value's key for equality with an envelope value: the
    range key for orderable kinds (numbers by value, durations in steps,
    dates, instants by moment), an amount with its currency, else the
    kind and the value."""
    kind = _value_kind(v)
    if kind == "amount":
        return ("amount", v.code.upper(), v.value)
    if kind == "interval":
        return ("interval", (v.lower, v.upper))
    if kind in ("integer", "decimal", "percentage", "duration", "date", "instant"):
        return _range_key(v)
    return (kind, v)


def _in_range(v, low, high) -> Optional[bool]:
    """True/False when v can be placed in [low, high], None when not
    comparable (different kinds or currencies; other rules report those)."""
    if _value_kind(v) == "interval":
        return (_in_range(v.lower, low, high) is True
                and _in_range(v.upper, low, high) is True)
    key, lo, hi = _member_key(v), _member_key(low), _member_key(high)
    if not (key[0] == lo[0] == hi[0]):
        return None
    if key[0] == "amount":
        if not (key[1] == lo[1] == hi[1]):
            return None
        return lo[2] <= key[2] <= hi[2]
    return lo[1] <= key[1] <= hi[1]


def _validate_envelope_membership(model) -> List[str]:
    """envelope-membership (2.1.0-13): a Policy's initial_value lies inside
    every envelope rule: equal to a listed value ('one of', 'set of', 'list
    of'; numbers by value, so 4.50 equals 4.5) or within a range, ends
    included. Skipped where another rule already reports the fault: an
    initial_value or range end that is no calendar date or valid instant,
    a range whose ends are of different kinds or out of order, an amount
    in another currency (envelope-currency). A NormativePolicy has no
    envelope in the grammar, so only Policies are checked in practice."""
    errors: List[str] = []
    for pol in _typed_policies(model):
        initial = getattr(pol, "initial_value", None)
        envelope = getattr(pol, "envelope", None)
        if initial is None or envelope is None or _value_form_fault(initial):
            continue
        for rule in envelope.envelope_rules:
            if rule.kind == "range":
                low, high = rule.lower, rule.upper
                if _value_form_fault(low) or _value_form_fault(high):
                    continue
                lo, hi = _member_key(low), _member_key(high)
                if lo[0] != hi[0] or (lo[0] == "amount" and lo[1] != hi[1]) \
                        or lo[1:] > hi[1:]:
                    continue  # range-ends reports a range that is mixed or out of order
                inside = _in_range(initial, low, high)
                if inside is None and _value_kind(initial) == "amount":
                    continue  # another currency: envelope-currency
                if inside is None:
                    inside = False
                if not inside:
                    errors.append(
                        f"[envelope-membership] {_policy_label(pol)}: initial_value "
                        f"{_value_text(initial)} is not within its envelope range "
                        f"[{_value_text(low)} to {_value_text(high)}]. {_TYPED_CITATION}")
            else:
                if _value_kind(initial) == "amount" and any(
                        _value_kind(v) == "amount" and v.code.upper() != initial.code.upper()
                        for v in rule.values):
                    continue  # envelope-currency
                key = _member_key(initial)
                if not any(_member_key(v) == key for v in rule.values):
                    listed = ", ".join(_value_text(v) for v in rule.values)
                    errors.append(
                        f"[envelope-membership] {_policy_label(pol)}: initial_value "
                        f"{_value_text(initial)} is not one of its envelope '{rule.kind} of' "
                        f"values [{listed}]. {_TYPED_CITATION}")
    return errors


def _validate_strict_precondition(model) -> List[str]:
    """[W-strict-precondition] (2.1.0-14): a strict Burden (top-level or
    role-scoped) whose discharging action (el_engine.discharging_actions())
    has a precondition, plain or a comparison. The verifier assumes every
    precondition holds, so for a strict burden it reports `compelled`
    although the engine refuses the discharge when a precondition is false
    or not established. GET /obligations/{token}/status lists these under
    assumes_preconditions. Advisory."""
    from el_engine import discharging_actions, precondition_text

    burdens = [t for t in _collect(model, "DeonticToken") if getattr(t, "kind", None) == "burden"]
    for el in model.elements:
        if _cls(el) in ("Community", "Domain", "Federation"):
            for role in getattr(el, "roles", []) or []:
                burdens.extend(t for t in getattr(role, "holds_tokens", []) or []
                               if _cls(t) == "InlineToken" and getattr(t, "kind", None) == "burden")
    warnings: List[str] = []
    for tok in burdens:
        if getattr(tok, "discharge_mode", None) != "strict":
            continue
        for action in discharging_actions(model, tok.name):
            if not action.preconditions:
                continue
            listed = "; ".join(precondition_text(p) for p in action.preconditions)
            warnings.append(
                f"[W-strict-precondition] Strict burden '{tok.name}' is discharged by action "
                f"'{action.name}', which has preconditions ({listed}): the verifier assumes "
                f"they hold, so the status route may report it compelled while the engine "
                f"refuses the discharge. {_TYPED_CITATION}")
    return warnings


def _validate_authorization_duration(model) -> List[str]:
    """[W-authorization-duration] (2.5.0-1): an Authorization with a
    `duration` clause. The duration is recorded and not enforced: nothing
    reads it, so it does not limit the permit granted. A permit's time limit
    is the permit's own `deadline`. Advisory."""
    return [
        f"[W-authorization-duration] Authorization '{auth.name}' has duration "
        f"'{auth.duration}': the duration is recorded and not enforced, so it does "
        f"not limit the permit it grants. {_TYPED_CITATION}"
        for auth in _collect(model, "Authorization")
        if auth.duration
    ]


def _validate_strict_timed_permit(model) -> List[str]:
    """[W-strict-timed-permit] (2.5.0-1): a strict Burden (top-level or
    role-scoped) whose discharging action (el_engine.discharging_actions())
    requires a permit with a time limit (el_engine.deadline_text()). A permit's
    time limit is enforced, and a strict burden is never violated by the clock,
    so once the permit's time is up the discharge can be refused and the burden
    stuck, as in the open finding on a blocked strict discharge. Advisory."""
    from el_engine import deadline_text, discharging_actions

    burdens = [t for t in _collect(model, "DeonticToken") if getattr(t, "kind", None) == "burden"]
    for el in model.elements:
        if _cls(el) in ("Community", "Domain", "Federation"):
            for role in getattr(el, "roles", []) or []:
                burdens.extend(t for t in getattr(role, "holds_tokens", []) or []
                               if _cls(t) == "InlineToken" and getattr(t, "kind", None) == "burden")
    warnings: List[str] = []
    for tok in burdens:
        if getattr(tok, "discharge_mode", None) != "strict":
            continue
        for action in discharging_actions(model, tok.name):
            for req in action.deontic_requirements:
                if req.kind != "requires_permit" or not req.token:
                    continue
                limit = deadline_text(req.token)
                if limit:
                    warnings.append(
                        f"[W-strict-timed-permit] Strict burden '{tok.name}' is discharged by "
                        f"action '{action.name}', which requires permit '{req.token.name}' with "
                        f"a time limit ('{limit}'): once the permit's time is up the discharge "
                        f"can be refused, and a strict burden is never violated by the clock, "
                        f"so it can get stuck. {_TYPED_CITATION}")
    return warnings


def _validate_embargo_deadline(model) -> List[str]:
    """[W-embargo-deadline]: an Embargo (top-level or role-scoped) with a
    deadline, written as a string (a duration or a date) or as a Policy's
    name. The deadline is recorded and not enforced: nothing lifts the
    embargo when that time is up. Advisory."""
    tokens = list(_collect(model, "DeonticToken"))
    for el in model.elements:
        if _cls(el) in ("Community", "Domain", "Federation"):
            for role in getattr(el, "roles", []) or []:
                tokens.extend(t for t in getattr(role, "holds_tokens", []) or []
                              if _cls(t) == "InlineToken")
    warnings: List[str] = []
    for tok in tokens:
        if getattr(tok, "kind", None) != "embargo":
            continue
        policy = getattr(tok, "deadline_policy", None)
        deadline = policy.name if policy is not None else getattr(tok, "deadline", None)
        if deadline:
            warnings.append(
                f"[W-embargo-deadline] Embargo '{tok.name}' has deadline '{deadline}': "
                f"the deadline is recorded and not enforced, so the prohibition is not "
                f"lifted when that time is up. {_TYPED_CITATION}")
    return warnings


def _validate_standing_fields(model) -> List[str]:
    """standing-fields (2.1.0-19): a standing duty is a burden, eventual
    (a strict one would block the clock, and the verifier would report it
    compelled by a discharge the engine never makes), in state active or
    pending, with no deadline (its term is its time), no discharged_by and
    no for_action (nothing but its term end ends it), and an ended_by other
    than its triggered_by (one event cannot start and end the term). The
    discharge mode is read after defaults, so no form escapes the check."""
    errors: List[str] = []
    for el in _standing_duties(model):
        problems = []
        if el.kind != "burden":
            article = "an" if el.kind[:1] in "aeiou" else "a"
            problems.append(f"it is {article} {el.kind}; only a burden can be a standing duty")
        if (getattr(el, "discharge_mode", None) or "eventual") != "eventual":
            problems.append("it is strict; a standing duty must be eventual")
        if el.state not in ("active", "pending"):
            problems.append(f"its state is '{el.state}'; it must be active or pending")
        if getattr(el, "deadline", None) or getattr(el, "deadline_policy", None) is not None:
            problems.append("it has a deadline; its term is set by ends_at or ended_by")
        if getattr(el, "discharged_by", None) is not None:
            problems.append("it has discharged_by; only its term end ends it")
        if getattr(el, "for_action", None):
            problems.append("it has a for_action; no action ends it")
        ended = getattr(getattr(el, "ended_by", None), "name", None)
        if ended is not None and ended == getattr(getattr(el, "triggered_by", None), "name", None):
            problems.append(f"'{ended}' both starts and ends its term")
        for problem in problems:
            errors.append(f"[standing-fields] Standing duty '{el.name}': {problem}. "
                          f"{_TYPED_CITATION}")
    return errors


def _validate_standing_in_group(model) -> List[str]:
    """standing-in-group (2.1.0-19): a standing duty is not a TokenGroup
    member: it is never discharged by an action, so it would block a group,
    and the verifier would count it as discharged."""
    names = {el.name for el in _standing_duties(model)}
    errors: List[str] = []
    for group in _collect(model, "TokenGroup"):
        for tok in getattr(group, "tokens", []) or []:
            if _obj_name(tok) in names:
                errors.append(f"[standing-in-group] Standing duty '{_obj_name(tok)}' is a member "
                              f"of token group '{group.name}'; a standing duty is never a group "
                              f"member. {_TYPED_CITATION}")
    return errors


def _validate_term_end_type(model) -> List[str]:
    """term-end-type (2.1.0-19): ends_at is a calendar date or a valid
    instant (the 2.1.0 checks), or a Policy of type date or instant."""
    errors: List[str] = []
    for el in _standing_duties(model):
        policy = getattr(el, "ends_at_policy", None)
        end = getattr(el, "ends_at", None)
        problem = None
        if policy is not None:
            ptype = getattr(policy, "policy_type", "") or ""
            if ptype not in ("date", "instant"):
                problem = (f"ends_at {policy.name} is a policy of type '{ptype}'; it must be "
                           f"of type date or instant")
            else:
                end = getattr(policy, "initial_value", None)
        if problem is None and end is not None:
            kind = _value_kind(end)
            if kind not in ("date", "instant"):
                problem = f"ends_at {_value_text(end)} is not a date or instant"
            elif _calendar_date(end.value[:10]) is None:
                problem = f"ends_at {end.value} is not a calendar date"
            elif kind == "instant" and _instant_problem(end.value) is not None:
                problem = f"ends_at {end.value} is not an instant: {_instant_problem(end.value)}"
        if problem is not None:
            errors.append(f"[term-end-type] Standing duty '{el.name}': {problem}. "
                          f"{_TYPED_CITATION}")
    return errors


def _validate_deadline_policy_type(model) -> List[str]:
    """deadline-policy-type (2.2.0-9): a Policy named in a deadline slot
    (`deadline: <Policy>`, top-level or role-scoped token) is of type
    duration, and its value is a usable duration (el_engine.deadline_text()
    reads it); otherwise the token has no measurable deadline."""
    from el_engine import deadline_text

    tokens = list(_collect(model, "DeonticToken"))
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []) or []:
            tokens.extend(t for t in getattr(role, "holds_tokens", []) or []
                          if _cls(t) == "InlineToken")
    errors: List[str] = []
    for tok in tokens:
        pol = getattr(tok, "deadline_policy", None)
        if pol is None:
            continue
        ptype = getattr(pol, "policy_type", "") or ""
        if ptype != "duration":
            problem = f"is a policy of type '{ptype}'; it must be of type duration"
        elif deadline_text(tok) is None:
            problem = (f"has value {_value_text(getattr(pol, 'initial_value', None))}, "
                       f"not a usable duration (a whole number of a unit, not negative)")
        else:
            continue
        errors.append(f"[deadline-policy-type] Token '{tok.name}': deadline {pol.name} "
                      f"{problem}. {_TYPED_CITATION}")
    return errors


def _validate_standing_no_end(model) -> List[str]:
    """[W-standing-no-end] (2.1.0-19): a standing duty with neither ends_at
    nor ended_by: its term never ends, so it is never met, only kept or
    breached. Advisory."""
    return [f"[W-standing-no-end] Standing duty '{el.name}' has neither ends_at nor "
            f"ended_by: its term never ends, so it is never met, only kept or breached. "
            f"{_TYPED_CITATION}"
            for el in _standing_duties(model)
            if getattr(el, "ends_at", None) is None
            and getattr(el, "ends_at_policy", None) is None
            and getattr(el, "ended_by", None) is None]


def _static_holders(model, token_name: str) -> Set[str]:
    """2.1.0-19: who holds a token according to the specification: an
    object's holds, a Commitment's actor, a Delegation's delegate."""
    holders: Set[str] = set()
    for el in model.elements:
        cls = _cls(el)
        if cls == "EnterpriseObject" and any(
                _obj_name(t) == token_name for t in getattr(el, "holds_tokens", []) or []):
            holders.add(el.name)
        elif cls == "Commitment" and _obj_name(getattr(el, "burden", None)) == token_name:
            holders.add(_obj_name(el.actor))
        elif cls == "Delegation" and _obj_name(getattr(el, "burden", None)) == token_name:
            holders.add(_obj_name(el.delegate))
    return holders


def _validate_standing_shared_fact(model) -> List[str]:
    """[W-standing-shared-fact] (2.1.0-19): standing duties held by
    different parties read the same keeps fact key. The facts of one check
    carry one value per key, not one per party, so a single report would
    judge every holder's duty. Advisory."""
    by_fact: Dict[str, List[Tuple[str, Set[str]]]] = {}
    for el in _standing_duties(model):
        if el.keeps is not None:
            by_fact.setdefault(el.keeps.fact, []).append((el.name, _static_holders(model, el.name)))
    warnings: List[str] = []
    for fact, duties in sorted(by_fact.items()):
        holders = set().union(*(h for _, h in duties))
        if len(duties) < 2 or len(holders) < 2:
            continue
        shown = "; ".join(f"'{name}' held by {', '.join(sorted(h)) or 'nobody declared'}"
                          for name, h in duties)
        warnings.append(f"[W-standing-shared-fact] Fact '{fact}' is read by standing duties of "
                        f"different holders ({shown}): one reported value judges all of them. "
                        f"Use one fact key per holder. {_TYPED_CITATION}")
    return warnings


def _validate_standing_not_modelled(model) -> List[str]:
    """[W-standing-not-modelled] (2.1.0-20): the verifier treats a standing
    duty as an ordinary obligation its holder can discharge at any step; it
    does not model its term end or breach. GET /obligations/{token}/status
    reports it as "standing duty: not modelled" with no verdict, the witness
    route refuses propositions that depend on it, and the recommended
    action leaves out its discharge. Advisory."""
    return [f"[W-standing-not-modelled] Standing duty '{el.name}': the verifier does not "
            f"model its term end or breach; the status route gives no verdict for it and "
            f"the recommended action never discharges it. {_TYPED_CITATION}"
            for el in _standing_duties(model)]


def _validate_policy_refs(community) -> List[str]:
    """V-14: PolicyRef target names must resolve within community scope."""
    errors: List[str] = []
    role_names    = {r.name for r in getattr(community, "roles", [])}
    process_names = {p.name for p in getattr(community, "processes", [])}

    for ref in getattr(community, "policy_refs", []):
        ref_name = getattr(ref, "ref_name", None)
        ref_scope = getattr(ref, "scope", None)
        if not ref_name or not ref_scope:
            continue
        if ref_scope == "role" and ref_name not in role_names:
            errors.append(
                f"[V-14] Community '{community.name}': policy applies to "
                f"unknown role '{ref_name}'. (§7.9.1)"
            )
        if ref_scope == "process" and ref_name not in process_names:
            errors.append(
                f"[V-14] Community '{community.name}': policy applies to "
                f"unknown process '{ref_name}'. (§7.9.1)"
            )

    return errors


def _validate_token_group_provenance(model) -> List[str]:
    """V-16a: every TokenGroup member must have a backing obligation descriptor.

    A member is 'backed' if it appears as:
      (a) the burden of a top-level CommitmentDecl,
      (b) a token within a Delegation.transfers_token_group group, or
      (c) a token held via 'holds' in any role body within a community,
          federation, or domain.

    Path (c) covers scenarios that declare burdens through role membership
    (holds: tokenName) rather than top-level Commitment declarations —
    both are valid ODP-EL modelling styles.

    Without any of the above, _build_obligation_descriptors() at runtime
    will silently produce no descriptor for the token, making it invisible
    to the engine. Catching this at static validation time closes the gap.
    ISO basis: §6.4.2 (TokenGroup as named collection of deontic tokens).
    """
    errors: List[str] = []
    backed_by_commitment = {
        _obj_name(getattr(c, "burden", None))
        for c in _collect(model, "Commitment")
        if _obj_name(getattr(c, "burden", None))
    }
    backed_by_delegation: Set[str] = set()
    for d in _collect(model, "Delegation"):
        group_ref = getattr(d, "token_group", None)
        if group_ref is None:
            continue
        for tok in getattr(group_ref, "tokens", []):
            name = _obj_name(tok)
            if name:
                backed_by_delegation.add(name)
    backed_by_role_holds: Set[str] = set()
    for el in model.elements:
        if type(el).__name__ not in ("Community", "Federation", "Domain"):
            continue
        for role in getattr(el, "roles", []):
            for ht in getattr(role, "holds_tokens", []):
                # P3 process_role() dissolves HoldsToken wrappers; the list
                # contains DeonticToken objects directly after processing.
                name = _obj_name(ht)
                if name:
                    backed_by_role_holds.add(name)
    backed = backed_by_commitment | backed_by_delegation | backed_by_role_holds
    for tg in _collect(model, "TokenGroup"):
        for tok in getattr(tg, "tokens", []):
            name = _obj_name(tok)
            if name and name not in backed:
                errors.append(
                    f"[E-16a] TokenGroup '{tg.name}' member '{name}' has no "
                    f"backing Commitment or Delegation — obligation descriptor "
                    f"will be missing at runtime"
                )
    return errors


def _validate_satisfaction_singleton(model) -> List[str]:
    """V-16b: SatisfactionCondition with a single member has no collective semantics.

    Warns (prefix [W-16b]) in both forms:
      - AM-27 TokenGroup form: group has exactly one member token
      - AM-29 inline form: raw_args list contains exactly one entry

    A single-member condition is functionally equivalent to checking one
    token individually and does not benefit from the group construct.
    """
    warnings: List[str] = []
    tg_names = {e.name for e in model.elements if _cls(e) == "TokenGroup"}
    tg_tokens: Dict[str, List] = {}
    for el in model.elements:
        if _cls(el) == "TokenGroup":
            tg_tokens[el.name] = getattr(el, "tokens", [])

    for el in model.elements:
        if _cls(el) not in ("Community", "Federation", "Domain"):
            continue
        obj = getattr(el, "objective", None)
        if obj is None:
            continue
        sat = getattr(obj, "satisfaction", None)
        if sat is None:
            continue
        raw_args = getattr(sat, "raw_args", [])
        arg_names = [a.name for a in raw_args if getattr(a, "name", None)]
        if not arg_names:
            continue
        # AM-27 form: single arg that names a TokenGroup with one member
        if len(arg_names) == 1 and arg_names[0] in tg_names:
            members = tg_tokens.get(arg_names[0], [])
            if len(members) == 1:
                warnings.append(
                    f"[W-16b] Community '{el.name}': SatisfactionCondition "
                    f"references TokenGroup '{arg_names[0]}' which has only one "
                    f"member — no collective semantics. Consider whether a "
                    f"TokenGroup is needed. (AM-29)"
                )
        # AM-29 form: inline list with only one entry
        elif len(arg_names) == 1:
            warnings.append(
                f"[W-16b] Community '{el.name}': SatisfactionCondition "
                f"has a single inline member '{arg_names[0]}' — no collective "
                f"semantics. Consider whether a TokenGroup is needed. (AM-29)"
            )
    return warnings


def _validate_multi_parent_notice(model) -> List[str]:
    """W-16c (AM-90): an agent/party that is the delegate of Delegations
    from >=2 DISTINCT delegators — multi-parent is legitimate per
    §7.10.1 ("the parties (collectively) become principal"), so this is
    advisory, never an error; a token's own chain still resolves to
    exactly one holder (§6.4.1/§7.8.7), this only names the agent's
    surrounding authority structure.

    Built entirely from el_reasoner.parents_of() — the message and that
    public read-only query share the same data by construction, so they
    cannot diverge. N counts DISTINCT parents, not delegations; a parent
    with multiple delegations to this agent lists each one, grouped under
    that parent.

    Documented out of scope (see parents_of()'s own docstring): a
    structural principal_of affiliation with no Delegation of its own,
    and a to_role Authorization (no single resolved agent to attribute it
    to)."""
    from el_reasoner import delegation_graph, parents_of

    graph = delegation_graph(model)
    delegate_names = sorted(
        {link.to_obj for links in graph.values() for link in links if not link.structural}
    )

    warnings: List[str] = []
    for agent_name in delegate_names:
        records, auths = parents_of(model, agent_name)
        distinct_parents = sorted({r.parent for r in records})
        if len(distinct_parents) < 2:
            continue

        parent_groups = []
        for parent in distinct_parents:
            pairs = [f"{r.delegation_name} -> {', '.join(r.tokens)}" for r in records if r.parent == parent]
            parent_groups.append(f"{parent} ({'; '.join(pairs)})")

        msg = (
            f"[W-16c] Agent '{agent_name}' has {len(distinct_parents)} parents: "
            f"{', '.join(parent_groups)}. "
            f"Principals are collectively responsible (§7.10.1). "
            f"If these parents' authorities overlap, how they combine is "
            f"application-defined; the toolchain does not compose them."
        )
        if auths:
            auth_parts = [f"{a.authorization_name} ({a.authority}: {a.permit})" for a in auths]
            msg += (
                f" Permits granted to '{agent_name}' (authority sources, not "
                f"necessarily principals): {', '.join(auth_parts)}."
            )
        msg += f" See el_reasoner.parents_of(model, '{agent_name}')."
        warnings.append(msg)

    return warnings


def _validate_same_token_conflict(model) -> List[str]:
    """W-16d (AM-90): one token transferred by >=2 distinct Delegations to
    the SAME delegate (double-source), or by the SAME delegator to >=2
    DIFFERENT delegates (fork). Advisory, never an error — which transfer
    actually governs is application-defined.

    Sequential chains (P -> A, then A -> B carrying the same token onward)
    do NOT trigger this: each Delegation's own transferred-token set is
    scoped to that one hop, so grouping by (token, delegate) or
    (token, delegator) never conflates a chain with a conflict. A single
    Delegation declaring both transfers_burden and transfers_token_group
    naming the same token (a V-NEW-10 violation — gp_referral_scenario.el
    has this) does not self-flag: tokens are deduped per Delegation via
    the same set-union parents_of() uses, before grouping.

    Built on el_reasoner.delegation_graph()'s already-extracted
    burden_name/token_group_members fields — no separate getattr(d,
    "burden"/"token_group") expansion here, same shared-data principle as
    parents_of() (§6.4.1/§7.8.7, §7.10.1)."""
    from el_reasoner import delegation_graph

    graph = delegation_graph(model)

    token_transfers: Dict[str, List[Tuple[str, str, str]]] = {}
    for links in graph.values():
        for link in links:
            if link.structural:
                continue
            tokens = ({link.burden_name} if link.burden_name else set()) | set(link.token_group_members)
            for tok in tokens:
                token_transfers.setdefault(tok, []).append(
                    (link.from_obj, link.to_obj, link.delegation_name)
                )

    warnings: List[str] = []
    for token_name in sorted(token_transfers):
        by_delegate: Dict[str, Set[str]] = {}
        by_delegator: Dict[str, Set[str]] = {}
        for delegator, delegate, dname in token_transfers[token_name]:
            by_delegate.setdefault(delegate, set()).add(dname)
            by_delegator.setdefault(delegator, set()).add(delegate)

        for delegate in sorted(by_delegate):
            dnames = by_delegate[delegate]
            if len(dnames) >= 2:
                warnings.append(
                    f"[W-16d] Token '{token_name}' is transferred to '{delegate}' "
                    f"by {len(dnames)} distinct delegations: {', '.join(sorted(dnames))}. "
                    f"Which transfer takes effect is application-defined; the "
                    f"toolchain does not resolve it."
                )

        for delegator in sorted(by_delegator):
            delegates = by_delegator[delegator]
            if len(delegates) >= 2:
                warnings.append(
                    f"[W-16d] Token '{token_name}' is transferred by '{delegator}' "
                    f"to {len(delegates)} distinct delegates: {', '.join(sorted(delegates))}. "
                    f"Which transfer takes effect is application-defined; the "
                    f"toolchain does not resolve it."
                )

    return warnings


def _validate_standing_multi_parent_notice(model) -> List[str]:
    """W-16e (AM-91): an agent with >=2 DISTINCT standing principal_of
    parents — a one-sided structural affiliation with no Delegation of its
    own (el_reasoner.delegation_graph()'s link.structural=True), NOT a
    paired principal_of+delegated_from relationship (already covered by a
    real Delegation, per el_reasoner._is_standing_affiliation()). Advisory,
    never an error — §7.10.1 makes multi-parent legitimate.

    Distinct from W-16c, which counts only genuine Delegation-based
    parents: an agent can trigger W-16c, W-16e, both, or neither,
    independently, depending on which kind of parent edge it has.

    Built entirely from el_reasoner.standing_parents_of() — the message
    and that public read-only query share the same data by construction,
    so they cannot diverge. This is also why the message's "the first
    alphabetically" claim about chain-based views is safe to make: it is
    exactly what el_kripke.py's _delegation_chain_for_token() now falls
    back to (AM-91) when no Commitment anchors the choice."""
    from el_reasoner import delegation_graph, standing_parents_of

    graph = delegation_graph(model)
    agent_names = sorted(
        {link.to_obj for links in graph.values() for link in links if link.structural}
    )

    warnings: List[str] = []
    for agent_name in agent_names:
        parents = standing_parents_of(model, agent_name)
        if len(parents) < 2:
            continue
        warnings.append(
            f"[W-16e] Agent '{agent_name}' has {len(parents)} standing principal_of "
            f"parents: {', '.join(parents)}. For a token with no Commitment of its own, "
            f"chain-based views name one of them (the first alphabetically); the choice "
            f"is stable but arbitrary. Which parent's authority applies is "
            f"application-defined. See el_reasoner.standing_parents_of(model, '{agent_name}')."
        )
    return warnings


def _validate_all_channel_multi_parent_notice(model) -> List[str]:
    """W-16g (AM-95): an agent with >=2 DISTINCT declared parents across
    the UNION of all three channels — genuine Delegation (parents_of()),
    standing principal_of (standing_parents_of()), and delegated_from
    (el_reasoner._delegated_from_parents()) — where that union is not
    already exactly what W-16c or W-16e alone would name. Advisory,
    never an error — §7.10.1 makes multi-parent legitimate; §6.6.8
    NOTE 3 makes delegated_from a self-sufficient declaration needing no
    backing Delegation, so it is counted here on its own terms, never
    requiring a matching Delegation to be visible.

    Built entirely from el_reasoner.all_declared_parents_of()'s three
    underlying primitives — the message and that public read-only query
    share the same data by construction, so they cannot diverge.

    Non-redundancy rule: fires iff len(union) >= 2 AND union != the
    Delegation-only parent set (what W-16c would name) AND union != the
    standing-only parent set (what W-16e would name). If either channel
    alone already explains the whole union, that channel's own warning
    already says it — a third warning naming the exact same set would be
    redundant. When W-16c or W-16e fires for a strict subset of the
    union (a third, distinct parent from another channel), W-16g fires
    alongside it — that extra parent is new information neither of them
    stated.

    A parent declared via more than one channel to the same agent (e.g.
    a real Delegation paired with a matching delegated_from entry from
    the same party — referral_scenario.el's and consent_scenario.el's
    own idiom for a genuine delegated principal-agent relationship, per
    el_reasoner._is_standing_affiliation()'s docstring) renders as ONE
    entry naming every channel it came from, never duplicated.

    [W-16c], [W-16d], and [W-16e] are unchanged by this rule — same
    triggers, same wording, same tests."""
    from el_reasoner import (
        _collect,
        _delegated_from_parents,
        _obj_name,
        parents_of,
        standing_parents_of,
    )

    agent_names = sorted(
        {n for o in _collect(model, "EnterpriseObject") if (n := _obj_name(o))}
    )

    warnings: List[str] = []
    for agent_name in agent_names:
        records, _ = parents_of(model, agent_name)
        delegation_parents = {r.parent for r in records}
        standing = set(standing_parents_of(model, agent_name))
        delegated_from_parents = _delegated_from_parents(model, agent_name)
        union = delegation_parents | standing | delegated_from_parents

        if len(union) < 2 or union == delegation_parents or union == standing:
            continue

        delegation_names_by_parent: Dict[str, List[str]] = {}
        for r in records:
            delegation_names_by_parent.setdefault(r.parent, []).append(r.delegation_name)

        parts = []
        for parent in sorted(union):
            tags: List[str] = []
            if parent in delegation_parents:
                tags.extend(sorted(delegation_names_by_parent.get(parent, [])))
            if parent in standing:
                tags.append("standing principal_of")
            if parent in delegated_from_parents:
                tags.append("delegated_from")
            parts.append(f"{parent} ({', '.join(tags)})")

        warnings.append(
            f"[W-16g] Agent '{agent_name}' has {len(union)} declared parents across "
            f"all channels: {', '.join(parts)}. Principals are collectively "
            f"responsible (§7.10.1); delegated_from is itself a self-sufficient "
            f"static declaration (§6.6.8 NOTE 3) and is counted here even with no "
            f"backing Delegation. How these authorities combine is "
            f"application-defined; the toolchain does not compose them. "
            f"See el_reasoner.all_declared_parents_of(model, '{agent_name}')."
        )
    return warnings


def _validate_unconsulted_permit_authority(model) -> List[str]:
    """W-16f (AM-94): an Action requires >=1 permit of a set of permits
    co-granted to one target (to_agent or to_role, separate namespaces) in
    one non-empty domain_scope by >=2 distinct authorities, but at least
    one of those authorities has none of its permits (within the set)
    required by the Action — so that authority is never consulted, and the
    Action still runs if its authorization is revoked. Advisory, never an
    error: how the authorities combine is application-defined and the
    toolchain does not compose them.

    Built entirely from el_reasoner.permit_omissions() — the message and
    that public read-only query share the same data by construction (no
    twin logic). One warning per (action, set).

    Documented out of scope: permits obtained by role `holds`; an
    Authorization without a domain_scope (never joins a set — fail-open);
    ConditionalAction (its requires_permit is read by nothing, so advising
    "add the missing requires_permit" would change nothing — see the open
    finding in docs/CONCEPTS_INDEX.md); Step, Prescription and Declaration
    requirements; role-to-agent resolution (the warning is about the permit
    set, not about who performs the action)."""
    from el_reasoner import permit_omissions

    warnings: List[str] = []
    for om in permit_omissions(model):
        a, cs = om.action, om.permit_set
        unconsulted = "; ".join(
            f"authority '{o.authority}' ("
            + "; ".join(f"Authorization '{g.authorization_name}': permit '{g.permit}'" for g in o.grants)
            + ")"
            for o in om.omitted
        )
        warnings.append(
            f"[W-16f] Action '{a.name}' (role '{a.role}', community '{a.community}') "
            f"requires {', '.join(repr(p) for p in om.required)} from the permits co-granted "
            f"to {cs.target_kind} '{cs.target}' in domain_scope '{cs.domain_scope}' by "
            f"{len(cs.authorities)} distinct authorities ({', '.join(cs.authorities)}). "
            f"Not consulted: {unconsulted}. "
            f"If every listed authority must approve this action, add the missing "
            f"requires_permit; if any one suffices, this is intended. How these "
            f"authorities combine is application-defined; the toolchain does not "
            f"compose them."
        )
    return warnings


def _validate_ungrantable_permit_requirement(model) -> List[str]:
    """W-16h (AM-96): an Action's requires_permit names a permit that
    el_reasoner.grantable_permit_names() does not contain — no
    Authorization grants it, no holds clause (EnterpriseObject or Role)
    names it, and no action effect creates it, anywhere in the
    specification. Advisory, never an error, but worded as a
    spec-authoring defect to fix (distinct from W-16c/e/f/g's
    "application-defined, the toolchain does not compose them" closing):
    unlike those, this is not a composition question between legitimate
    alternatives — the requirement is unsatisfiable from the start, a
    dead end, not a substitution risk. Runtime enforcement already blocks
    it correctly (el_engine step 6 / Runtime.advance()); this only adds
    the missing static diagnostic.

    Built entirely from el_reasoner.ungrantable_permit_requirements() —
    the message and that public read-only query share the same data by
    construction, so they cannot diverge.

    When the ungrantable permit is ALSO named in a Delegation transfer
    (el_reasoner.delegation_transferred_token_names()) — the case
    grantable_permit_names() deliberately excludes as evidence, since a
    Delegation transfers an existing token rather than creating one
    (§6.4.7 NOTE 1) — the message says so explicitly, so a spec author
    isn't left wondering why a permit that is "transferred somewhere"
    still triggers the rule.

    Documented out of scope, same as W-16f: ConditionalAction (its
    requires_permits is read by nothing — see the open finding in
    docs/CONCEPTS_INDEX.md); Step, Prescription and Declaration
    requirements."""
    from el_reasoner import delegation_transferred_token_names, ungrantable_permit_requirements

    transferred = delegation_transferred_token_names(model)

    warnings: List[str] = []
    for req in ungrantable_permit_requirements(model):
        a = req.action
        delegation_note = (
            ", though it is named in a Delegation transfer (which "
            "presupposes, not creates, the token)"
            if req.permit in transferred else ""
        )
        warnings.append(
            f"[W-16h] Action '{a.name}' (role '{a.role}', community '{a.community}') "
            f"requires permit '{req.permit}', but nothing in this specification "
            f"grants it — no Authorization names it, no holds clause (object or "
            f"role) names it, and no action effect creates it{delegation_note}. "
            f"The requirement can never be satisfied. Add a grant for "
            f"'{req.permit}', or remove the requirement if it is no longer needed. "
            f"See el_reasoner.ungrantable_permit_requirements(model)."
        )
    return warnings


def _validate_domain_controlling_controlled(model) -> List[str]:
    """V-NEW-21: Domain must have at least one controlling and one
    controlled filler, via either syntax. (§7.5.1)

    Object-reference syntax: at least one controlling_object and one
    controlled_object.
    Role-based syntax (AM-40, proposed): at least one controlling_role and
    one controlled_role, each filled by at least one DomainRoleFiller
    ('fills') resolving to that role.

    Identity comparison (`is`), not equality: a role cross-reference
    resolves to the enclosing element's own role first, else to the one
    role with that label anywhere (see RoleLabel in the grammar), so a
    same-named role declared in a different domain could otherwise slip
    past a value-equality or name-string check.
    Plain dataclasses here use default value-based __eq__, so `in`/`==`
    would risk a false positive; `is` against this domain's own
    controlling_roles/controlled_roles is the only check that actually
    confirms the filler resolved to *this* domain's role.

    This rule checks only "at least one" on either side. How many may fill
    a role is the role's `instances:` bounds (see the role-type rules).
    """
    errors: List[str] = []
    for d in _collect(model, "Domain"):
        has_obj_syntax = bool(d.controlling_objects) and bool(d.controlled_objects)

        has_role_syntax = any(
            any(rf.role is c for c in d.controlling_roles)
            for rf in d.role_fillers
        ) and any(
            any(rf.role is c for c in d.controlled_roles)
            for rf in d.role_fillers
        )

        if not has_obj_syntax and not has_role_syntax:
            errors.append(
                f"[V-NEW-21] Domain '{d.name}': must declare at least one "
                f"controlling_object and one controlled_object, or at "
                f"least one controlling_role and one controlled_role each "
                f"filled by a role-filling statement ('fills'). (§7.5.1)"
            )
    return errors


def _validate_role_fillers(model) -> List[str]:
    """V-NEW-22 (AM-114): a Community or Federation `obj fills role`
    statement must name a role declared in that same element. (§7.8.2)

    Identity comparison (`is`), as in the domain rule above: a label no role of this element
    carries resolves to the one role with that label elsewhere, so a
    same-named role of another element could otherwise pass.
    """
    errors: List[str] = []
    for kind in ("Community", "Federation"):
        for el in _collect(model, kind):
            for rf in getattr(el, "role_fillers", []):
                if not any(rf.role is r for r in getattr(el, "roles", [])):
                    errors.append(
                        f"[V-NEW-22] {kind} '{el.name}': '{_obj_name(rf.obj)} fills "
                        f"{_obj_name(rf.role)}' names a role not declared in "
                        f"'{el.name}'. (§7.8.2)"
                    )
    return errors


# ── Role types: how many occurrences of a role, and who fills them ───────────

def _declared_roles(element) -> List[Any]:
    """The roles a Community, Federation or Domain declares. A Domain keeps
    its own in controlling_roles and controlled_roles, not in roles."""
    if _cls(element) == "Domain":
        return list(element.controlling_roles) + list(element.controlled_roles)
    return list(getattr(element, "roles", []) or [])


def _role_holding_elements(model) -> List[Any]:
    return [e for e in model.elements
            if _cls(e) in ("Community", "Federation", "Domain")]


def _counted_roles(model) -> List[Tuple[Any, Any, Dict[str, List[Tuple[str, str]]]]]:
    """(element, role, fills) for every declared role. fills maps each
    distinct filler's name to where it was named: one (source, via) pair
    per statement, in order. The sources are a `fills` statement of a
    Community, Federation or Domain, and a federation's `member: C fills R`,
    whose filler is the represented_by community object, else C. via is a
    domain fill's federation name, for messages only. Counting is per role
    declaration (the object a statement resolved to), not per label. A
    Community or Federation `fills` naming a role not declared there is not
    counted: the check for a fill that names a role not declared in its body
    already reports it."""
    counted = [(el, role, {}) for el in _role_holding_elements(model)
               for role in _declared_roles(el)]
    by_role = {id(role): fills for _, role, fills in counted}

    def _add(role, filler: str, source: str, via: str = "") -> None:
        fills = by_role.get(id(role))
        if fills is not None:
            fills.setdefault(filler, []).append((source, via))

    for el in _role_holding_elements(model):
        for rf in getattr(el, "role_fillers", []) or []:
            if _cls(el) != "Domain" and not any(rf.role is r for r in _declared_roles(el)):
                continue   # reported as naming a role not declared here
            _add(rf.role, _obj_name(rf.obj), "fills", _obj_name(getattr(rf, "via", None)))
        if _cls(el) == "Federation":
            for member in el.members:
                if member.fills is None:
                    continue
                community = _obj_name(member.community)
                _add(member.fills, _obj_name(member.represented_by) or community,
                     f"member {community}")
    return counted


def _role_label(element, role) -> str:
    return f"{_cls(element)} '{element.name}': role '{role.name}'"


def _instances_usable(role) -> bool:
    """False where the role's own bounds are faulty (two lines, minimum
    above maximum, or maximum 0): that fault is reported, and no count is
    measured against them."""
    if len(role.instance_decls) > 1:
        return False
    return role.max_instances is None or (
        role.max_instances > 0 and role.min_instances <= role.max_instances)


def _validate_instances_repeated_line(model) -> List[str]:
    """[instances-repeated-line]: a role has more than one `instances:` line."""
    return [
        f"[instances-repeated-line] {_role_label(el, role)} has more than one "
        f"instances line; keep one. {_TYPED_CITATION}"
        for el, role, _ in _counted_roles(model) if len(role.instance_decls) > 1
    ]


def _validate_instances_min_above_max(model) -> List[str]:
    """[instances-min-above-max]: a role's minimum is above its maximum."""
    return [
        f"[instances-min-above-max] {_role_label(el, role)} has instances "
        f"{role.min_instances}..{role.max_instances}, with its minimum above its "
        f"maximum. {_TYPED_CITATION}"
        for el, role, _ in _counted_roles(model)
        if len(role.instance_decls) == 1 and role.max_instances is not None
        and role.min_instances > role.max_instances
    ]


def _validate_instances_zero_maximum(model) -> List[str]:
    """[instances-zero-maximum]: `instances: 0` or `0..0`."""
    errors: List[str] = []
    for el, role, _ in _counted_roles(model):
        if (len(role.instance_decls) == 1 and role.max_instances == 0
                and role.min_instances == 0):
            written = "0" if role.instance_decls[0].upper is None else "0..0"
            errors.append(
                f"[instances-zero-maximum] {_role_label(el, role)} has instances "
                f"{written}, which allows no occurrences; remove the role, or give "
                f"a maximum above 0. {_TYPED_CITATION}")
    return errors


def _validate_instances_too_many_fillers(model) -> List[str]:
    """[instances-too-many-fillers]: more distinct fillers than the maximum.
    A filler named more than once counts once."""
    errors: List[str] = []
    for el, role, fills in _counted_roles(model):
        if (not _instances_usable(role) or role.max_instances is None
                or len(fills) <= role.max_instances):
            continue
        names = ", ".join(
            filler + "".join(f" via {via}" for via in dict.fromkeys(v for _, v in where) if via)
            for filler, where in fills.items())
        limit = (f"its instances allow at most {role.max_instances}"
                 if role.instance_decls else
                 "with no instances line it allows at most 1")
        errors.append(
            f"[instances-too-many-fillers] {_role_label(el, role)} is filled by "
            f"{len(fills)} objects ({names}); {limit}. {_TYPED_CITATION}")
    return errors


def _validate_instances_duplicate_filler(model) -> List[str]:
    """[instances-duplicate-filler]: one filler named more than once for one
    role: the same `fills` or `member` line twice, or one object filling a
    domain role through two `via` lines."""
    errors: List[str] = []
    for el, role, fills in _counted_roles(model):
        for filler, where in fills.items():
            if len(where) < 2:
                continue
            shown = ""
            if any(source != "fills" or via for source, via in where):
                shown = " (" + ", ".join(
                    f"{source} via {via}" if via else source for source, via in where) + ")"
            errors.append(
                f"[instances-duplicate-filler] {_cls(el)} '{el.name}': '{filler}' fills "
                f"role '{role.name}' more than once{shown}; one object fills at most "
                f"one occurrence of a role. {_TYPED_CITATION}")
    return errors


def _validate_role_name_duplicate(model) -> List[str]:
    """[role-name-duplicate]: two roles with one name in one Community,
    Federation or Domain (a domain's controlling and controlled roles
    together). A name that a statement refers to is rejected earlier, at
    parse time."""
    errors: List[str] = []
    for el in _role_holding_elements(model):
        names = [role.name for role in _declared_roles(el)]
        for name in dict.fromkeys(names):
            if names.count(name) > 1:
                errors.append(
                    f"[role-name-duplicate] {_cls(el)} '{el.name}' declares more than one "
                    f"role named '{name}'; role names must be unique within a "
                    f"{_cls(el).lower()}. {_TYPED_CITATION}")
    return errors


def _validate_isa_not_read(model) -> List[str]:
    """[W-isa-not-read]: `isa` on a community or a role. It is parsed and
    resolved, and nothing reads it. Advisory."""
    found: List[str] = []
    for el in _role_holding_elements(model):
        if getattr(el, "type_ref", None) is not None:
            found.append(f"{_cls(el)} '{el.name}' isa '{el.type_ref.name}'")
        for role in _declared_roles(el):
            if role.type_ref is not None:
                found.append(f"{_role_label(el, role)} isa '{role.type_ref.name}'")
    return [
        f"[W-isa-not-read] {what}: isa carries nothing yet; nothing is inherited. "
        f"{_TYPED_CITATION}"
        for what in found
    ]


def _validate_instances_not_modelled(model) -> List[str]:
    """[W-instances-not-modelled]: a Community or Federation role whose
    maximum is above 1. Domain roles are left out. Advisory."""
    warnings: List[str] = []
    for el, role, _ in _counted_roles(model):
        if (_cls(el) == "Domain" or not _instances_usable(role)
                or role.max_instances == 1):
            continue
        allowed = ("any number of" if role.max_instances is None
                   else f"up to {role.max_instances}")
        warnings.append(
            f"[W-instances-not-modelled] {_role_label(el, role)} allows {allowed} "
            f"occurrences; the run time and verifier treat it as one role until "
            f"occurrences are supported. {_TYPED_CITATION}")
    return warnings


# ── Role labels: looked up per community; the same label in two places ───────
#
# A role is a placeholder for behaviour defined in its community, and its
# name is only a label: A.dev and B.dev are different roles. The parser
# looks a role cross-reference up per community. The engine, runtime and
# verifier compare labels only, so any use of a label that two communities
# declare is an error until they can tell such roles apart.

def _holder_of(node) -> Optional[Any]:
    """The Community, Federation or Domain that contains node, else None."""
    while node is not None:
        if _cls(node) in ("Community", "Federation", "Domain"):
            return node
        node = getattr(node, "parent", None)
    return None


def _roles_labelled(model, label: str) -> List[Tuple[Any, Any]]:
    """(element, role) for every declared role with this label."""
    return [(el, role) for el in _role_holding_elements(model)
            for role in _declared_roles(el) if role.name == label]


def _shared_role_labels(model) -> Dict[str, List[Any]]:
    """label -> the elements that declare it, for each label that two or more
    Communities, Federations or Domains declare. A label repeated inside one
    element is [role-name-duplicate], not shared."""
    owners: Dict[str, List[Any]] = {}
    for el in _role_holding_elements(model):
        for role in _declared_roles(el):
            named = owners.setdefault(role.name, [])
            if not any(el is other for other in named):
                named.append(el)
    return {label: els for label, els in owners.items() if len(els) > 1}


def _names_joined(names: List[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _lookup_role(model, holder, label: str, community: Optional[str] = None):
    """The role a written label means: Community.role names that community's
    role; else the enclosing element's own; else the one role with the
    label anywhere. None when there is none, or two or more with no local
    one (the ambiguous case has its own rule)."""
    found = _roles_labelled(model, label)
    if community:
        return next((role for el, role in found if el.name == community), None)
    if holder is not None:
        local = next((role for el, role in found if el is holder), None)
        if local is not None:
            return local
    return found[0][1] if len(found) == 1 else None


def _behaviour_nodes(el) -> List[Tuple[Any, Any]]:
    """(role, node) for every Action and ConditionalAction a role of the
    element declares, and (None, step) for every Step of its processes,
    sub-steps included."""
    nodes: List[Tuple[Any, Any]] = []
    for role in _declared_roles(el):
        nodes.extend((role, a) for a in getattr(role, "actions", None) or [])
        nodes.extend((role, c) for c in getattr(role, "conditional_actions", None) or [])

    def _steps(steps) -> None:
        for step in steps or []:
            nodes.append((None, step))
            _steps(getattr(step, "sub_steps", None))

    for proc in getattr(el, "processes", None) or []:
        _steps(getattr(proc, "steps", None))
    return nodes


def _written(community: Optional[str], label: str) -> str:
    return f"{community}.{label}" if community else label


def _plain_role_sites(model) -> List[Tuple[Optional[Any], str, str, Optional[str], str]]:
    """Every plain-name role field that can be written Community.role:
    (holder, where, short, community, label). holder is the enclosing
    element (None for an Authorization); where names the place for a
    message about that field; short names it for a message about the
    label."""
    sites = []
    for el in _role_holding_elements(model):
        for _, node in _behaviour_nodes(el):
            for eff in getattr(node, "deontic_effects", None) or ():
                effect = f"effect {eff.operation} {_obj_name(eff.token)}"
                for side in ("from", "to"):
                    label = getattr(eff, f"{side}_role", None)
                    if label:
                        community = getattr(eff, f"{side}_community", None)
                        written = f"{effect} {side} {_written(community, label)}"
                        sites.append((el, f"{_cls(el)} '{el.name}': {written}",
                                      f"{el.name}: '{written}'", community, label))
    for auth in _collect(model, "Authorization"):
        label = getattr(auth, "authorized_role", None)
        if label:
            community = getattr(auth, "authorized_role_community", None)
            written = f"to_role: {_written(community, label)}"
            sites.append((None, f"Authorization '{auth.name}': to_role {_written(community, label)}",
                          f"Authorization '{auth.name}': '{written}'", community, label))
    return sites


def _role_label_uses(model) -> List[Tuple[str, str]]:
    """(label, where) for every place a role label is named outside the
    role's own declaration, in a fixed order: fills statements, member
    lines, isa, effect fills, then the plain-name fields, then the
    top-level Authorizations and ViolationResponses. A role's own actions
    naming it with `actor:` are part of its declaration and are not uses."""
    uses: List[Tuple[str, str]] = []

    def add(label, where: str) -> None:
        if label:
            uses.append((label, where))

    for el in _role_holding_elements(model):
        for rf in getattr(el, "role_fillers", None) or []:
            add(_obj_name(rf.role), f"{el.name}: '{_obj_name(rf.obj)} fills {_obj_name(rf.role)}'")
    for fed in _collect(model, "Federation"):
        for member in fed.members:
            if member.fills is not None:
                add(member.fills.name,
                    f"{fed.name}: 'member: {_obj_name(member.community)} fills {member.fills.name}'")
    for el in _role_holding_elements(model):
        for role in _declared_roles(el):
            if role.type_ref is not None:
                add(role.type_ref.name,
                    f"{el.name}: 'role {role.name} isa {role.type_ref.name}'")
        for role, node in _behaviour_nodes(el):
            for fill in getattr(node, "role_fills", None) or ():
                add(_obj_name(fill.role),
                    f"{el.name}: 'effect fill {_obj_name(fill.role)} with {_obj_name(fill.filler)}'")
            for actor in getattr(node, "actors", None) or ():
                if role is None or actor != role.name:
                    add(actor, f"{el.name}: 'actor: {actor}'")
            for req in getattr(node, "deontic_requirements", None) or ():
                add(getattr(req, "role_name", None),
                    f"{el.name}: '{req.kind} {_obj_name(req.token)} for {req.role_name}'")
        for policy in getattr(el, "assignment_policies", None) or []:
            add(policy.role_name, f"{el.name}: 'assignment_policy for {policy.role_name}'")
            for rule in getattr(policy, "rules", None) or []:
                add(getattr(rule, "excluded_role_name", None),
                    f"{el.name}: 'excludes_role {getattr(rule, 'excluded_role_name', '')}'")
        for jle in getattr(el, "join_leave_effects", None) or []:
            add(jle.role_name, f"{el.name}: '{jle.kind} {jle.role_name}'")
        objective = getattr(el, "objective", None)
        for sub in getattr(objective, "sub_objectives", None) or []:
            if getattr(sub, "assigned_to_kind", None) == "role":
                add(sub.assigned_to_name,
                    f"{el.name}: 'sub_objective {sub.name} assigned_to role {sub.assigned_to_name}'")
    for _, _, short, _, label in _plain_role_sites(model):
        add(label, short)
    for vr in _collect(model, "ViolationResponse"):
        role = getattr(vr, "burden_role", None)
        if role is not None:
            add(role.name, f"ViolationResponse '{vr.name}': 'creates_burden_for_role: {role.name}'")
    return uses


def _validate_role_label_shared(model) -> List[str]:
    """[W-role-label-shared]: a label that two or more Communities,
    Federations or Domains declare, and that nothing names outside its own
    declarations. Advisory: the run time does not yet tell the roles apart.
    A label that is named is [role-label-shared-used]'s."""
    used = {label for label, _ in _role_label_uses(model)}
    return [
        f"[W-role-label-shared] Role label '{label}' is declared in "
        f"{_names_joined([el.name for el in els])}; the run time does not yet tell "
        f"these roles apart. {_TYPED_CITATION}"
        for label, els in _shared_role_labels(model).items() if label not in used
    ]


def _validate_role_label_shared_used(model) -> List[str]:
    """[role-label-shared-used]: a label that two or more Communities,
    Federations or Domains declare, and that something names: a fills
    statement of any kind, a role cross-reference or a plain-name role
    field, qualified or not. One error per label, naming the first use.
    Until the run time tells such roles apart, a shared label cannot be
    used."""
    first: Dict[str, str] = {}
    for label, where in _role_label_uses(model):
        first.setdefault(label, where)
    return [
        f"[role-label-shared-used] Role label '{label}' is declared in "
        f"{_names_joined([el.name for el in els])} and is used ({first[label]}); the run "
        f"time cannot tell these roles apart yet, so rename one. {_TYPED_CITATION}"
        for label, els in _shared_role_labels(model).items() if label in first
    ]


def _validate_role_label_ambiguous(model) -> List[str]:
    """[role-label-ambiguous]: a bare label on a plain-name role field
    (effect from / to, Authorization to_role) that two or more communities
    declare, written outside all of them. The parser cannot choose, as it
    does for a cross-reference; write Community.role."""
    shared = _shared_role_labels(model)
    errors: List[str] = []
    for holder, where, _, community, label in _plain_role_sites(model):
        owners = shared.get(label)
        if community or owners is None or any(holder is el for el in owners):
            continue
        choices = " or ".join(f"{el.name}.{label}" for el in owners)
        errors.append(
            f"[role-label-ambiguous] {where}: '{label}' is declared in "
            f"{_names_joined([el.name for el in owners])}; write {choices}. {_TYPED_CITATION}")
    return errors


def _validate_role_qualifier(model) -> List[str]:
    """[role-qualifier-unknown]: a written Community.role on a plain-name
    role field whose community does not exist, or does not declare that
    role. (On a cross-reference the parser refuses it.)"""
    holders = {el.name: el for el in _role_holding_elements(model)}
    errors: List[str] = []
    for _, where, _, community, label in _plain_role_sites(model):
        if not community:
            continue
        if community not in holders:
            why = f"no community, federation or domain named '{community}'"
        elif not any(role.name == label for role in _declared_roles(holders[community])):
            why = f"{_cls(holders[community])} '{community}' declares no role '{label}'"
        else:
            continue
        errors.append(f"[role-qualifier-unknown] {where}: {why}. {_TYPED_CITATION}")
    return errors


def _validate_effect_role_each_one(model) -> List[str]:
    """[effect-role-needs-each-one]: `effect create|transfer ... to R`, or
    `transfer ... from R`, with no `each` or `one`, where R allows other
    than exactly one occurrence. clone and activate are not checked: the
    run time gives a clone's copy to the performer and ignores its target.
    A name that is no role is not checked here."""
    errors: List[str] = []
    for el in _role_holding_elements(model):
        for _, node in _behaviour_nodes(el):
            for eff in getattr(node, "deontic_effects", None) or ():
                if eff.operation not in ("create", "transfer"):
                    continue
                sides = [("to", eff.to_role, eff.to_community, eff.to_spread, "gets one", "to be claimed")]
                if eff.operation == "transfer":
                    sides.append(("from", eff.from_role, eff.from_community, eff.from_spread,
                                  "gives one", "to be chosen"))
                for side, label, community, spread, every, single in sides:
                    if not label or spread:
                        continue
                    role = _lookup_role(model, el, label, community)
                    if role is None or not _instances_usable(role) or role.max_instances == 1:
                        continue
                    allowed = ("any number of" if role.max_instances is None
                               else f"up to {role.max_instances}")
                    written = _written(community, label)
                    errors.append(
                        f"[effect-role-needs-each-one] {_cls(el)} '{el.name}': effect "
                        f"{eff.operation} {_obj_name(eff.token)} {side} {written}: '{label}' "
                        f"allows {allowed} occurrences; write '{side} each {written}' "
                        f"or '{side} one {written}'. The run time does not yet read "
                        f"either word; each means every occurrence {every}, and one "
                        f"means one of them, {single}. {_TYPED_CITATION}")
    return errors


def _validate_obligation_chain(
    commitments: List[Any],
    delegations: List[Any],
    model: Any,
) -> List[str]:
    """
    V-15: a Delegation's transfer must trace back to a resolvable origin.

    AM-55: structural-first, mirroring AM-54's el_reasoner.py fix (same
    conceptual gap in a different layer — free-text obligation matching
    alone is not standard-grounded; §6.4.7 NOTE 1 describes delegation as
    literal token transfer). A Delegation with a structural reference
    (transfers_burden / transfers_token_group) is checked by that alone:
    is at least one referenced token's origin resolvable via a Commitment
    naming it, or a Role's 'holds' naming it (AM-53-style role-conferred
    grounding)? "Delegation-continuation" (a mid-chain delegation passing
    along an already-grounded token) needs no separate case — grounding
    is checked per TOKEN NAME, not per delegation-chain-position, so any
    delegation moving an already-grounded token is automatically valid.
    Per-token-group-member auditing is V-16a's job, not this rule's — V-15
    only needs at least one referenced token grounded to confirm this
    Delegation isn't wholly obligation-orphaned.

    A Delegation with NO structural reference at all (grammar-legal, but
    ground-truth confirmed zero live examples across every scenario file —
    see AM-54's amendment entry) falls back to the original free-text
    check: its obligation text must exactly match some Commitment's.
    """
    errors: List[str] = []
    committed_token_names = {
        _obj_name(getattr(c, "burden", None)) for c in commitments
    } - {""}
    role_held_token_names = {
        _obj_name(tok)
        for community in _collect(model, "Community") + _collect(model, "Federation")
        for role in getattr(community, "roles", [])
        for tok in getattr(role, "holds_tokens", [])
    } - {""}
    grounded_token_names = committed_token_names | role_held_token_names
    committed_obligations = {c.obligation for c in commitments}

    for d in delegations:
        burden_name = _obj_name(getattr(d, "burden", None))
        group = getattr(d, "token_group", None)
        group_names = (
            {_obj_name(t) for t in getattr(group, "tokens", [])} - {""}
            if group is not None else set()
        )
        referenced = ({burden_name} if burden_name else set()) | group_names

        if referenced:
            if not (referenced & grounded_token_names):
                errors.append(
                    f"[V-15] Delegation '{d.name}': none of its referenced "
                    f"token(s) ({sorted(referenced)}) has a resolvable "
                    f"origin — no Commitment names it and no Role 'holds' "
                    f"it. (§7.10.1)"
                )
            continue

        if d.obligation not in committed_obligations:
            errors.append(
                f"[V-15] Delegation '{d.name}': obligation '{d.obligation}' "
                f"does not match any CommitmentDecl. "
                f"Delegation chain has no commitment root. (§7.10.1)"
            )

    return errors


def _validate_embargo_for_action_consistency(model) -> List[str]:
    """W-18 (AM-102): an Embargo that one or more role Actions name via
    `inhibited_by_embargo`, and whose for_action is outside that set.
    Under the shared blocking rule (el_engine._embargo_coverage()) the
    naming Actions decide what the embargo blocks, in the engine and the
    verifier alike, so the for_action is ignored — the reader of the
    spec would expect it to be blocked, and it is not. Advisory, never an
    error. Built from el_engine._embargo_naming_actions(), the map the
    blocking rule itself reads, so the two cannot diverge. Role Action
    bodies only (ConditionalAction is not read by anything)."""
    from el_engine import _embargo_naming_actions

    named = _embargo_naming_actions(model)
    warnings: List[str] = []
    for tok in _collect(model, "DeonticToken"):
        if getattr(tok, "kind", None) != "embargo":
            continue
        for_action = getattr(tok, "for_action", None)
        actions = named.get(tok.name)
        if not for_action or not actions or for_action in actions:
            continue
        warnings.append(
            f"[W-18] Embargo '{tok.name}' has for_action '{for_action}', but "
            f"the Actions that declare inhibited_by_embargo {tok.name} are "
            f"{sorted(actions)}. The embargo blocks those Actions only; "
            f"'{for_action}' is not blocked by it. Name '{for_action}' in its "
            f"for_action only if it is one of them, or add inhibited_by_embargo "
            f"{tok.name} to '{for_action}'. (§6.4.4, §6.4.6)"
        )
    return warnings


def _token_deadline(tok) -> Optional[str]:
    """2.2.0-9: a token's deadline as the engine and the verifier read it
    (el_engine.deadline_text(): a literal, or a duration policy's declared
    value), None for none."""
    from el_engine import deadline_text
    return deadline_text(tok) or None


def _strict_burdens(model) -> List[Any]:
    """AM-103: every discharge_mode: strict Burden — top-level DeonticTokens
    and role-scoped InlineTokens (AM-24; P3 places them in role.holds_tokens)."""
    tokens = list(_collect(model, "DeonticToken"))
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []) or []:
            tokens.extend(t for t in getattr(role, "holds_tokens", []) or []
                          if _cls(t) == "InlineToken")
    return [t for t in tokens
            if getattr(t, "kind", None) == "burden"
            and getattr(t, "discharge_mode", None) == "strict"]


def _validate_strict_burden_deadline(model) -> List[str]:
    """W-19 (AM-103): a strict Burden with no deadline that carries an
    elapsed-time magnitude. The live engine never violates a strict Burden
    on its clock (check_live_violations() excludes them); its violation is
    to come from an external, authorised violation declaration, which needs
    a deadline to judge against. "A deadline" means
    el_engine._has_deadline_magnitude() is true — the same test
    check_live_violations() uses for a genuine deadline. A prose deadline
    ("clinical session") or a bare number only yields
    _parse_deadline_steps()'s default of 5, which does not count.
    The token's own `deadline` is the only source: Commitment has no
    deadline field. Advisory, never an error."""
    from el_engine import _has_deadline_magnitude

    warnings: List[str] = []
    for tok in _strict_burdens(model):
        deadline = _token_deadline(tok)   # 2.2.0-9: through the resolver
        if _has_deadline_magnitude(deadline):
            continue
        if deadline is None:
            problem = "has no deadline"
        else:
            problem = (f"has deadline '{deadline}', which carries no elapsed-time "
                       f"magnitude (a number with a unit)")
        warnings.append(
            f"[W-19] Strict burden '{tok.name}' {problem}. Its violation can only "
            f"be declared against a deadline; the verifier falls back to 5 steps "
            f"and the engine cannot measure it. Add a deadline such as "
            f"\"15 minutes\". (§6.4.3, §7.8.7)"
        )
    return warnings


def _validate_strict_burden_violation_response(model) -> List[str]:
    """W-20 (AM-103): a strict Burden that no ViolationResponse names in
    on_violation_of. While it is actionable, the engine refuses every
    non-discharging action (Step 3.5); if its holder never acts, nothing
    responds. Fires on every such Burden, including ones whose
    enforcement point discharges them atomically (executing-compelled),
    which the validator cannot distinguish; the message names that
    exception. Advisory, never an error."""
    named = {
        getattr(getattr(vr, "violated_burden", None), "name", None)
        for vr in _collect(model, "ViolationResponse")
    }
    warnings: List[str] = []
    for tok in _strict_burdens(model):
        if tok.name in named:
            continue
        warnings.append(
            f"[W-20] Strict burden '{tok.name}' is named by no ViolationResponse "
            f"(on_violation_of). If its holder never discharges it, nothing "
            f"responds. Not needed if the enforcement point discharges the burden "
            f"atomically; otherwise add a violation_response. (§6.3.8, §7.8.6)"
        )
    return warnings


def _validate_burden_not_modelled(model) -> List[str]:
    """[W-burden-not-modelled]: a top-level burden with no root, that is,
    no key in el_engine._build_obligation_descriptors(model). The
    pre-execution model has no obligation for it, so the verifier gives
    no verdict on it. A burden the runtime does grant (an object's holds,
    an action's effect create) is seen only by a hybrid model; a role's
    holds is never granted; a role's on_join token is granted to whoever
    fills the role (2.4.0-4 hint). Standing duties are left out
    (W-standing-not-modelled covers them). Limit: role-body inline
    burdens (InlineToken) are not read; the descriptor builder never
    indexes them. Advisory."""
    from el_engine import _build_obligation_descriptors

    descriptors = _build_obligation_descriptors(model)
    object_holders: Dict[str, str] = {}
    for obj in _collect(model, "EnterpriseObject"):
        for tok in getattr(obj, "holds_tokens", None) or ():
            object_holders.setdefault(_obj_name(tok), obj.name)
    creators: Dict[str, str] = {}
    role_holders: Dict[str, str] = {}
    joiners: Dict[str, str] = {}   # 2.4.0-4: burden -> role granting it on_join
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for jle in getattr(el, "join_leave_effects", None) or ():
            if getattr(jle, "kind", None) == "on_join":
                joiners.setdefault(_obj_name(getattr(jle, "token", None)), jle.role_name)
        for role in getattr(el, "roles", []) or []:
            for tok in getattr(role, "holds_tokens", None) or ():
                role_holders.setdefault(_obj_name(tok), role.name)
            for action in getattr(role, "actions", []) or []:
                for eff in getattr(action, "deontic_effects", None) or ():
                    if getattr(eff, "operation", None) == "create":
                        creators.setdefault(_obj_name(getattr(eff, "token", None)), action.name)

    fill_actions: Dict[str, str] = {}
    for action, role, _ in _effect_fills(model):
        fill_actions.setdefault(role, action)

    warnings: List[str] = []
    for tok in _collect(model, "DeonticToken"):
        if getattr(tok, "kind", None) != "burden" or getattr(tok, "standing", False):
            continue
        if tok.name in descriptors:
            continue
        if tok.name in object_holders:
            hint = (f" Object '{object_holders[tok.name]}' holds it, so the runtime "
                    f"grants it and only a hybrid model sees it.")
        elif tok.name in creators:
            hint = (f" Action '{creators[tok.name]}' creates it (effect create), so "
                    f"only a hybrid model sees it once it exists.")
        elif tok.name in role_holders:
            hint = (f" Role '{role_holders[tok.name]}' holds it, but the runtime never "
                    f"grants a role's holds; give the role's filler a Commitment.")
        elif tok.name in joiners:
            role = joiners[tok.name]
            hint = (f" Role '{role}' grants it on joining (on_join); the runtime "
                    f"grants it to whoever fills {role}, and only a hybrid model sees it.")
            if role in fill_actions:
                hint += f" Action '{fill_actions[role]}' fills {role} (effect fill)."
        else:
            hint = ""
        warnings.append(
            f"[W-burden-not-modelled] Burden '{tok.name}' has no root: no Commitment "
            f"or other construct creates it for a holder, so the pre-execution model "
            f"has no obligation for it and the verifier gives no verdict on it. Add a "
            f"Commitment by the object accountable for it.{hint} "
            f"(§7.8.7, §6.4.1, §7.10.3)"
        )
    return warnings


def _validate_terminate_response_target(model) -> List[str]:
    """W-21 (AM-104): a response_kind terminate ViolationResponse that
    would fire and revoke nothing. On fire, the engine revokes each
    Authorization whose to_agent is in the violator chain
    (el_engine._violator_chain() of the violated burden's holder), that is
    revocable with an on_revocation embargo, and whose authority is the
    response's obligates. Warns when no declared Authorization meets all
    of these. The holder is the one el_engine._build_obligation_descriptors()
    resolves (root construct, then the delegation walk); a burden with no
    descriptor has no static holder and is skipped. to_role Authorizations
    are not revoked by terminate, so they do not count. A response with an
    explicit revokes list (AM-115) is V-NEW-23's, not this rule's. A
    response with a suspends or expires line (2.5.0-2) acts when it
    fires, so it is skipped too. Advisory."""
    from el_engine import _build_obligation_descriptors, _violator_chain

    descriptors = _build_obligation_descriptors(model)
    authorizations = _collect(model, "Authorization")
    warnings: List[str] = []
    for vr in _collect(model, "ViolationResponse"):
        if getattr(vr, "response_kind", None) != "terminate":
            continue
        if getattr(vr, "revokes", None):
            continue  # AM-115: an explicit revokes list replaces the chain (V-NEW-23)
        if getattr(vr, "suspends", None) or getattr(vr, "expires", None):
            continue  # 2.5.1: a suspends or expires line acts when the response fires
        burden = _obj_name(getattr(vr, "violated_burden", None))
        desc = descriptors.get(burden)
        if desc is None:
            continue
        responder = _obj_name(getattr(vr, "responding_actor", None))
        chain = _violator_chain(model, desc.holder)
        revocable = [
            a for a in authorizations
            if _obj_name(getattr(a, "authorized_agent", None)) in chain
            and getattr(a, "revocable", False)
            and getattr(a, "on_revocation_embargo", "")
            and _obj_name(getattr(a, "authority", None)) == responder
        ]
        if revocable:
            continue
        warnings.append(
            f"[W-21] Terminate response '{vr.name}' has nothing to revoke: no "
            f"revocable Authorization with an on_revocation embargo, granted by "
            f"'{responder}', is held by '{desc.holder}' or its agents "
            f"({', '.join(sorted(chain))}). It would fire and do nothing. "
            f"(§6.3.8, §7.8.6, §6.6.4)"
        )
    return warnings


def _validate_escalate_response_burden(model) -> List[str]:
    """W-22 (AM-104): a response_kind escalate ViolationResponse with no
    creates_burden. It fires as a ledger entry only; nobody becomes
    obligated to act on the escalation, although §7.8.6 NOTE 2 makes the
    response rule an obligation on the object it applies to. Advisory."""
    warnings: List[str] = []
    for vr in _collect(model, "ViolationResponse"):
        if getattr(vr, "response_kind", None) != "escalate":
            continue
        if getattr(vr, "creates_burden", None) is not None:
            continue
        warnings.append(
            f"[W-22] Escalate response '{vr.name}' has no creates_burden: it "
            f"fires as a ledger entry only; nobody becomes obligated. "
            f"(§6.3.8, §7.8.6 NOTE 2)"
        )
    return warnings


def _validate_escalate_to_party(model) -> List[str]:
    """W-23 (AM-104): the dormant V-NEW-16 from el_domain.ViolationResponse's
    docstring, as a warning — a response_kind escalate ViolationResponse
    must name a party in escalate_to. Missing escalate_to also warns,
    unless the response escalates to a role through creates_burden_for_role
    (AM-115): the role's fillers become obligated, which is the escalation.
    Advisory."""
    warnings: List[str] = []
    for vr in _collect(model, "ViolationResponse"):
        if getattr(vr, "response_kind", None) != "escalate":
            continue
        target = getattr(vr, "escalate_to", None)
        if target is None and getattr(vr, "burden_role", None) is not None:
            continue
        if target is None:
            problem = "names no escalate_to"
        elif getattr(target, "kind", None) != "party":
            problem = f"escalates to '{target.name}' ({getattr(target, 'kind', None)}), not a party"
        else:
            continue
        warnings.append(
            f"[W-23] Escalate response '{vr.name}' {problem}. Escalation goes "
            f"to a party. (V-NEW-16; §6.3.8, §7.4)"
        )
    return warnings


def _authority_mismatch(auth, responder) -> Optional[str]:
    """The problem text when an Authorization is granted by someone other
    than the response's obligates, else None. Shared by V-NEW-23 and
    [response-permit-authority]; each caller adds its own citation."""
    authority = _obj_name(getattr(auth, "authority", None))
    if authority != responder:
        return f"is granted by '{authority}', not by obligates '{responder}'"
    return None


def _validate_response_revocations(model) -> List[str]:
    """V-NEW-23 (AM-115): each Authorization a ViolationResponse lists in
    revokes must be revocable with an on_revocation embargo, and granted
    by the response's obligates — the party withdrawing a grant is the
    authority that made it (§6.6.4; AM-104's rule for terminate). The
    typed reference already makes the Authorization exist. Error: the
    engine would log the revocation as not made."""
    errors: List[str] = []
    for vr in _collect(model, "ViolationResponse"):
        responder = _obj_name(getattr(vr, "responding_actor", None))
        for auth in getattr(vr, "revokes", []) or []:
            problems = []
            if not getattr(auth, "revocable", False):
                problems.append("is not revocable")
            if not getattr(auth, "on_revocation_embargo", ""):
                problems.append("has no on_revocation embargo")
            mismatch = _authority_mismatch(auth, responder)
            if mismatch:
                problems.append(mismatch)
            if problems:
                errors.append(
                    f"[V-NEW-23] ViolationResponse '{vr.name}' revokes Authorization "
                    f"'{auth.name}', which {' and '.join(problems)}. (§6.6.4, §7.8.6)"
                )
    return errors


def _validate_response_permit_authority(model) -> List[str]:
    """[response-permit-authority] (2.5.0-2): each Authorization a
    ViolationResponse names in suspends or expires must have the
    response's obligates as its authority. §6.6.4 identifies the authority
    as the grantor; that only the grantor may suspend or expire its permit
    is this toolchain's reading, clause to be confirmed. Authority
    only: suspending or expiring a grant needs neither revocable nor an
    on_revocation embargo. One error per line, suspends lines first, then
    expires lines (grammar order)."""
    errors: List[str] = []
    for vr in _collect(model, "ViolationResponse"):
        responder = _obj_name(getattr(vr, "responding_actor", None))
        for verb in ("suspends", "expires"):
            for auth in getattr(vr, verb, []) or []:
                mismatch = _authority_mismatch(auth, responder)
                if mismatch:
                    errors.append(
                        f"[response-permit-authority] ViolationResponse '{vr.name}' "
                        f"{verb} Authorization '{auth.name}', which {mismatch}. "
                        f"{_TYPED_CITATION}"
                    )
    return errors


def _validate_declaration_actions(model) -> List[str]:
    """V-NEW-24 (AM-115, 2.3.0-5): an Action with `declares_violation_of T`
    is a declaration (§6.6.5). A burden T must be strict: an eventual burden
    is violated by the clock (check_live_violations()), and declaring it
    could only anticipate its deadline. 2.3.0-5: T may also be a permit or
    an embargo, whose violation is recorded as an event (§6.3.8, §7.8.6;
    el_engine.declare_breach()). The Action must require a permit
    (§7.10.4: declaration is tied to a permit), which the engine checks.
    Error."""
    errors: List[str] = []
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []) or []:
            for action in getattr(role, "actions", []) or []:
                declared = getattr(action, "declares_violation_of", []) or []
                if not declared:
                    continue
                for tok in declared:
                    if getattr(tok, "kind", None) != "burden":
                        continue   # 2.3.0-5: a permit or embargo may be declared violated
                    if (getattr(tok, "discharge_mode", None) or "eventual") != "strict":
                        errors.append(
                            f"[V-NEW-24] Action '{action.name}' declares_violation_of "
                            f"'{tok.name}', an eventual burden: its deadline violates it "
                            f"(check_live_violations()); only a strict burden is declared "
                            f"violated. (§6.6.5, §7.8.7)"
                        )
                if not any(req.kind == "requires_permit"
                           for req in getattr(action, "deontic_requirements", []) or []):
                    errors.append(
                        f"[V-NEW-24] Declaration action '{action.name}' requires no permit; "
                        f"a declaration is made under a permit. Add requires_permit. "
                        f"(§6.6.5, §7.10.4)"
                    )
    return errors


def _breach_responses(model):
    """2.3.0-5: (response, target token) for each ViolationResponse whose
    on_violation_of is a permit or an embargo."""
    for vr in _collect(model, "ViolationResponse"):
        target = getattr(vr, "violated_burden", None)
        if getattr(target, "kind", None) in ("permit", "embargo"):
            yield vr, target


def _validate_breach_response_duty(model) -> List[str]:
    """[W-breach-response-duty] (2.3.0-5): a ViolationResponse to a permit
    or embargo violation that obliges no action: obligates is named, but
    nothing is prescribed for it to do, although §7.8.6 NOTE 2 makes the
    response rule an obligation on that object. The response must oblige
    an action: creates_burden, revokes, suspends or expires (2.5.0-2). A
    terminate response is exempt: it revokes the violator's Authorizations
    without a revokes line. Advisory, like W-22."""
    warnings: List[str] = []
    for vr, target in _breach_responses(model):
        if getattr(vr, "response_kind", None) == "terminate":
            continue
        if (getattr(vr, "creates_burden", None) is not None or getattr(vr, "revokes", None)
                or getattr(vr, "suspends", None) or getattr(vr, "expires", None)):
            continue
        warnings.append(
            f"[W-breach-response-duty] ViolationResponse '{vr.name}' responds to a violation "
            f"of {target.kind} '{target.name}' but obliges no action: add creates_burden "
            f"(granted to obligates, or with creates_burden_for_role to the role's fillers), "
            f"or a revokes, suspends or expires line. (§6.3.8, §7.8.6 NOTE 2)"
        )
    return warnings


def _validate_refused_attempts_burden(model) -> List[str]:
    """[W-refused-attempts-burden] (2.3.0-5): also_on_refused_attempts on a
    response to a burden. A refused attempt breaches a permit or an embargo
    only, so the flag has no effect there. Advisory."""
    warnings: List[str] = []
    for vr in _collect(model, "ViolationResponse"):
        target = getattr(vr, "violated_burden", None)
        if getattr(vr, "also_on_refused_attempts", False) and \
                getattr(target, "kind", None) == "burden":
            warnings.append(
                f"[W-refused-attempts-burden] ViolationResponse '{vr.name}' sets "
                f"also_on_refused_attempts but responds to burden '{target.name}': a refused "
                f"attempt breaches only a permit or an embargo. (§6.3.8, §7.8.6)"
            )
    return warnings


def _validate_breach_undeclarable(model) -> List[str]:
    """[W-breach-undeclarable] (2.3.0-5): a declaration Action names a
    permit or embargo that applies to no declared action, so
    el_engine.declare_breach() refuses every declaration of it. A permit
    applies to an action that requires it or that is its for_action; an
    embargo to the actions el_engine._embargo_coverage() gives it (every
    action, for a general embargo). Advisory."""
    actions = []
    for el in model.elements:
        if _cls(el) in ("Community", "Domain", "Federation"):
            for role in getattr(el, "roles", []) or []:
                actions.extend(getattr(role, "actions", []) or [])
    names = {a.name for a in actions}
    required = {req.token.name for a in actions
                for req in getattr(a, "deontic_requirements", []) or []
                if req.kind == "requires_permit" and req.token}
    coverage = _embargo_coverage(model)
    warnings: List[str] = []
    for action in actions:
        for tok in getattr(action, "declares_violation_of", []) or []:
            kind = getattr(tok, "kind", None)
            if kind == "permit":
                applies = tok.name in required or getattr(tok, "for_action", None) in names
            elif kind == "embargo":
                covered = coverage.get(tok.name)
                applies = covered is None or bool(covered & names)
            else:
                continue
            if not applies:
                warnings.append(
                    f"[W-breach-undeclarable] Action '{action.name}' declares_violation_of "
                    f"{kind} '{tok.name}', which applies to no declared action: every "
                    f"declaration of it would be refused. (§6.3.8, §6.6.5, §7.8.6)"
                )
    return warnings


def _validate_response_role_target(model) -> List[str]:
    """V-NEW-25 (AM-115): creates_burden_for_role names who receives
    creates_burden, so it needs one. Error."""
    errors: List[str] = []
    for vr in _collect(model, "ViolationResponse"):
        role = getattr(vr, "burden_role", None)
        if role is not None and getattr(vr, "creates_burden", None) is None:
            errors.append(
                f"[V-NEW-25] ViolationResponse '{vr.name}' has creates_burden_for_role "
                f"'{_obj_name(role)}' but no creates_burden. (§7.8.6 NOTE 2, §7.8.2)"
            )
    return errors


def _validate_response_role_filled(model) -> List[str]:
    """W-29 (AM-115): creates_burden_for_role names a role no `fills`
    statement fills and no action fills (2.4.0-4). The engine grants the
    burden to the role's fillers only; with none it grants nothing (fail-closed, as AM-114), and the
    verifier has no holder for it. Advisory."""
    from el_engine import role_fillers

    filled = {role for _, role in role_fillers(model)}
    filled |= {role for _, role, _ in _effect_fills(model)}   # 2.4.0-4
    warnings: List[str] = []
    for vr in _collect(model, "ViolationResponse"):
        role = _obj_name(getattr(vr, "burden_role", None))
        if role and getattr(vr, "creates_burden", None) is not None and role not in filled:
            warnings.append(
                f"[W-29] ViolationResponse '{vr.name}' creates '{_obj_name(vr.creates_burden)}' "
                f"for role '{role}', which no object fills: on firing, nobody receives it. "
                f"Add an `obj fills {role}` statement. (§7.8.2, §7.8.6 NOTE 2)"
            )
    return warnings


def _validate_unviolatable_eventual_burden(model) -> List[str]:
    """W-24 (AM-108): an eventual Burden (top-level or role-scoped) whose
    deadline has no elapsed-time magnitude (el_engine._has_deadline_magnitude():
    prose, a bare number, or none) and that has no episode-conclusion path:
    it is not in the satisfaction group of any Community/Federation/Domain
    that opts in with lifecycle { terminating { on_objective_achieved: true } },
    together with at least one other member. The engine then never violates
    it (check_live_violations(): no clock without a magnitude, no conclusion
    without such a group), and since AM-108 neither does the verifier (T2
    skips it, T2b needs the group). Strict burdens are [W-19]'s. Advisory."""
    from el_engine import (
        _build_satisfaction_conditions,
        _concludes_on_objective_achieved,
        _has_deadline_magnitude,
        _read_date_deadline,
    )

    concludes = {
        el.name: _concludes_on_objective_achieved(el)
        for el in model.elements
        if _cls(el) in ("Community", "Federation", "Domain")
    }
    concludable: Set[str] = set()
    for el_name, (_op, members) in _build_satisfaction_conditions(model).items():
        if concludes.get(el_name) and len(members) > 1:
            concludable.update(members)

    tokens = list(_collect(model, "DeonticToken"))
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []) or []:
            tokens.extend(t for t in getattr(role, "holds_tokens", []) or []
                          if _cls(t) == "InlineToken")

    warnings: List[str] = []
    for tok in tokens:
        if getattr(tok, "kind", None) != "burden":
            continue
        if (getattr(tok, "discharge_mode", None) or "eventual") != "eventual":
            continue
        if getattr(tok, "standing", False):
            continue  # 2.1.0-19: a standing duty is breached at a check, met at its term end
        deadline = _token_deadline(tok)   # 2.2.0-9: through the resolver
        if _has_deadline_magnitude(deadline) or tok.name in concludable:
            continue
        if _read_date_deadline(deadline)[0] is not None:
            continue  # 2.1.0-8: a measured date, judged against as_at
        shown = f"'{deadline}'" if deadline else "none"
        warnings.append(
            f"[W-24] Eventual burden '{tok.name}' has no enforceable deadline "
            f"({shown}) and no episode-conclusion path: it is never violated, "
            f"at runtime or in the verifier. Give it a deadline with a time "
            f"unit, or put it in a satisfaction group whose community opts in "
            f"with on_objective_achieved. (§6.4.3, §7.8.7)"
        )
    return warnings


def _validate_deadline_without_unit(model) -> List[str]:
    """W-25 (AM-111): a Burden (top-level or role-scoped, eventual or
    strict) whose deadline contains a digit but no elapsed-time magnitude
    (el_engine._has_deadline_magnitude(): a number followed within 20
    characters by second/minute/hour/day/week/month/year). The author
    evidently meant a measurable deadline, but the unit is unrecognised
    ("2 hrs"), missing ("10"), or the number is a date ("by 2026-05-20"):
    the parser ignores the number, so neither the engine nor the verifier
    measures the deadline. Before AM-111 "1 year" was such a case. Fires
    alongside [W-24]/[W-19] where those apply; this one names the cause.
    Advisory."""
    from el_engine import _DATE_SHAPE_RE, _DEADLINE_UNIT_SECONDS, _has_deadline_magnitude

    tokens = list(_collect(model, "DeonticToken"))
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []) or []:
            tokens.extend(t for t in getattr(role, "holds_tokens", []) or []
                          if _cls(t) == "InlineToken")

    units = ", ".join(_DEADLINE_UNIT_SECONDS)
    warnings: List[str] = []
    for tok in tokens:
        if getattr(tok, "kind", None) != "burden":
            continue
        deadline = _token_deadline(tok)   # 2.2.0-9: through the resolver
        if not deadline or not any(c.isdigit() for c in deadline):
            continue
        if _has_deadline_magnitude(deadline):
            continue
        if _DATE_SHAPE_RE.search(deadline):
            continue  # 2.1.0-8: the date-deadline warnings cover it
        warnings.append(
            f"[W-25] Burden '{tok.name}' has deadline '{deadline}': it contains "
            f"a number but no recognised time unit ({units}), so the number is "
            f"ignored and the deadline is never measured, at runtime or in the "
            f"verifier. Write the unit out, e.g. \"2 hours\". (§6.4.3, §7.8.7)"
        )
    return warnings


def _deadline_burdens(model) -> List[Any]:
    """Burdens with their own deadline: top-level and role-scoped."""
    tokens = list(_collect(model, "DeonticToken"))
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []) or []:
            tokens.extend(t for t in getattr(role, "holds_tokens", []) or []
                          if _cls(t) == "InlineToken")
    return [t for t in tokens if getattr(t, "kind", None) == "burden"]


def _date_problem(text: str) -> Optional[str]:
    """2.1.0-8: why a date in the 2.1.0 notation (a Date, or an Instant
    with its offset) cannot be judged, or None."""
    from el_engine import _DATE_ALONE_RE, DeadlineClock, _due_instant
    from datetime import timezone
    if _calendar_date(text[:10]) is None:
        return "not a calendar date"
    if not _DATE_ALONE_RE.fullmatch(text):
        problem = _instant_problem(text)
        if problem is not None:
            return problem
    if _due_instant(text, DeadlineClock(utc_offset=timezone.utc)) is None:
        return "after the last representable time"
    return None


def _validate_date_deadlines(model) -> List[str]:
    """2.1.0-8: three advisory warnings on a Burden's deadline (top-level or
    role-scoped, eventual or strict; permits and embargoes are not checked):

    [W-deadline-date-not-measured] the deadline contains a calendar date
    that the engine never judges (el_engine._read_date_deadline() gives a
    reason): a date with other numbers or a second date, or a date not in
    the 2.1.0 notation.
    [W-deadline-date-invalid] a date in the 2.1.0 notation inside the
    deadline is not a calendar date, or its time or UTC offset is out of
    range (the checks of the 2.1.0 Date and Instant values).
    [W-deadline-several-durations] no date, and more than one number with
    a unit ("2 weeks and 3 days"): only the first is measured."""
    from el_engine import (
        _DATE_ALONE_RE, _DATE_SHAPE_RE, _DATE_TOKEN_RE, _DEADLINE_MAGNITUDE_RE,
        _INSTANT_RE, _read_date_deadline,
    )

    warnings: List[str] = []
    for tok in _deadline_burdens(model):
        deadline = _token_deadline(tok)   # 2.2.0-9: through the resolver
        if not deadline:
            continue
        if _DATE_SHAPE_RE.search(deadline):
            _, reason = _read_date_deadline(deadline)
            if reason is not None:
                warnings.append(
                    f"[W-deadline-date-not-measured] Burden '{tok.name}' has deadline "
                    f"'{deadline}': {reason}, so it is never judged. Write a date alone "
                    f"(\"by 2026-11-30\") or a date and time with its UTC offset "
                    f"(\"2026-11-30T17:00+10:00\"), judged against a clock with one "
                    f"fixed UTC offset (no daylight saving or holidays), or one duration "
                    f"from activation (\"21 days\"). (§6.4.3, §7.8.7)"
                )
            for m in _DATE_TOKEN_RE.finditer(deadline):
                text = m.group(0)
                if not (_DATE_ALONE_RE.fullmatch(text) or _INSTANT_RE.fullmatch(text)):
                    continue
                problem = _date_problem(text)
                if problem is not None:
                    warnings.append(
                        f"[W-deadline-date-invalid] Burden '{tok.name}' has deadline "
                        f"'{deadline}': {text} is not a valid date or time ({problem}), "
                        f"so the deadline is never judged. (§6.4.3, §7.8.7)"
                    )
        elif len(_DEADLINE_MAGNITUDE_RE.findall(deadline.lower())) > 1:
            warnings.append(
                f"[W-deadline-several-durations] Burden '{tok.name}' has deadline "
                f"'{deadline}': it contains more than one duration; only the first "
                f"is measured, so the burden is violated earlier than stated. Write "
                f"one duration, e.g. \"17 days\". (§6.4.3, §7.8.7)"
            )
    return warnings


def _validate_undischargeable_event_burden(model) -> List[str]:
    """W-26 (AM-113): a Burden (top-level or role-scoped) whose
    discharged_by event no Action emits. Since AM-113 only that event
    discharges such a burden — its for_action no longer does — so no
    action in the specification can discharge it; only an external
    fire_event() or discharge_burden() call can. Before AM-113 the holder's
    for_action discharged it, and the verifier raised the event on that
    discharge. Advisory."""
    tokens = list(_collect(model, "DeonticToken"))
    emitted: Set[str] = set()
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []) or []:
            tokens.extend(t for t in getattr(role, "holds_tokens", []) or []
                          if _cls(t) == "InlineToken")
            for action in getattr(role, "actions", []) or []:
                event = getattr(action, "emits", None)
                if event is not None and getattr(event, "name", None):
                    emitted.add(event.name)

    warnings: List[str] = []
    for tok in tokens:
        if getattr(tok, "kind", None) != "burden":
            continue
        event = getattr(getattr(tok, "discharged_by", None), "name", None)
        if not event or event in emitted:
            continue
        warnings.append(
            f"[W-26] Burden '{tok.name}' is discharged_by '{event}', which no "
            f"action emits: this burden can never be discharged by its event, "
            f"and its for_action does not discharge it either. Only an "
            f"external fire_event('{event}') or discharge_burden() call can. "
            f"Add 'emits: {event}' to the action that should discharge it. "
            f"(§6.4.3, §7.8.7)"
        )
    return warnings


def _validate_role_filler_performers(model) -> List[str]:
    """W-27/W-28 (AM-114): since AM-114 an action may be performed only by
    an actor filling a role that declares it (§7.8.2), and the runtimes
    and the static verifier take role fillers from `fills` statements.

    W-27: a Burden that can never be discharged. For a burden with
    discharged_by, the event discharges it whoever emits it (AM-113): warn
    when nobody fills a role declaring an emitting action. Otherwise warn
    when its holder fills no role declaring its for_action. The holder is
    the one el_engine._build_obligation_descriptors() resolves.
    W-28: a Permit whose holder (Authorization to_agent, or an object's
    `holds`) fills no role declaring its for_action.

    Checked only where every element declaring the relevant action states
    its fillers (has at least one `fills`, or an action's `effect fill` of
    one of its roles, 2.4.0-4: a possible filler): elsewhere role membership is
    not in the specification (API builders may still assign it). An
    undeclared action has no role to fill and is skipped. Advisory."""
    from el_engine import _build_obligation_descriptors

    effect_fills = _effect_fills(model)
    fillers: Dict[int, Dict[str, Set[str]]] = {}   # id(element) -> actor -> roles
    declared: Dict[str, List[Tuple[Any, str]]] = {}  # action -> [(element, role)]
    emitters: Dict[str, List[str]] = {}              # event -> [action]
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        by_actor: Dict[str, Set[str]] = {}
        if _cls(el) != "Domain":
            for rf in getattr(el, "role_fillers", []) or []:
                by_actor.setdefault(_obj_name(rf.obj), set()).add(_obj_name(rf.role))
            local = {r.name for r in getattr(el, "roles", []) or []}
            for _, role, filler in effect_fills:   # 2.4.0-4: possible fillers
                if role in local:
                    by_actor.setdefault(filler, set()).add(role)
        fillers[id(el)] = by_actor
        for role in getattr(el, "roles", []) or []:
            for action in getattr(role, "actions", []) or []:
                declared.setdefault(action.name, []).append((el, role.name))
                event = getattr(getattr(action, "emits", None), "name", None)
                if event:
                    emitters.setdefault(event, []).append(action.name)

    def _scope(actions: List[str]) -> Optional[List[Tuple[Any, str]]]:
        decl = [d for a in actions for d in declared.get(a, [])]
        if not decl or not all(fillers[id(el)] for el, _ in decl):
            return None
        return decl

    def _fills_one(actor: Optional[str], decl: List[Tuple[Any, str]]) -> bool:
        return any(role in fillers[id(el)].get(actor, set()) for el, role in decl)

    def _roles(decl: List[Tuple[Any, str]]) -> str:
        return " or ".join(repr(r) for r in sorted({r for _, r in decl}))

    warnings: List[str] = []
    for oid, desc in sorted(_build_obligation_descriptors(model).items()):
        if desc.fires_event:
            actions = emitters.get(desc.fires_event, [])
            decl = _scope(actions)
            if decl is None:
                continue
            if not any(_fills_one(actor, decl)
                       for el, _ in decl for actor in fillers[id(el)]):
                warnings.append(
                    f"[W-27] Burden '{oid}' is discharged_by '{desc.fires_event}', "
                    f"emitted only by {', '.join(repr(a) for a in sorted(set(actions)))}, "
                    f"but nobody fills role {_roles(decl)}: the burden can never "
                    f"be discharged. (§7.8.2, §6.4.3)"
                )
            continue
        decl = _scope([desc.for_action] if desc.for_action else [])
        if decl is None or _fills_one(desc.holder, decl):
            continue
        warnings.append(
            f"[W-27] Burden '{oid}' is held by '{desc.holder}', which fills no "
            f"role declaring its for_action '{desc.for_action}' ({_roles(decl)}): "
            f"the holder may not perform it, so the burden can never be "
            f"discharged. (§7.8.2, §6.4.3)"
        )

    permit_holders: Set[Tuple[str, str]] = set()
    for auth in _collect(model, "Authorization"):
        permit = _obj_name(getattr(auth, "permit", None))
        agent = _obj_name(getattr(auth, "authorized_agent", None))
        if permit and agent:
            permit_holders.add((permit, agent))
    for obj in _collect(model, "EnterpriseObject"):
        for ref in getattr(obj, "holds_tokens", []) or []:
            tok = getattr(ref, "token", None) or ref
            if getattr(tok, "kind", None) == "permit":
                permit_holders.add((tok.name, obj.name))
    permits = {t.name: t for t in _collect(model, "DeonticToken")
               if getattr(t, "kind", None) == "permit"}
    for permit, holder in sorted(permit_holders):
        tok = permits.get(permit)
        action = getattr(tok, "for_action", None)
        decl = _scope([action] if action else [])
        if decl is None or _fills_one(holder, decl):
            continue
        warnings.append(
            f"[W-28] Permit '{permit}' is held by '{holder}', which fills no role "
            f"declaring its for_action '{action}' ({_roles(decl)}): the permit "
            f"can never be exercised. (§7.8.2, §6.4.5)"
        )
    return warnings


def _effect_fills(model) -> List[Tuple[str, str, str]]:
    """2.4.0-4: (action, role, filler) names for every `effect fill` of a
    role Action in a Community, Domain or Federation (Action.role_fills),
    in declared order (§7.6.2, §7.8.2)."""
    triples: List[Tuple[str, str, str]] = []
    for el in model.elements:
        if _cls(el) not in ("Community", "Domain", "Federation"):
            continue
        for role in getattr(el, "roles", []) or []:
            for action in getattr(role, "actions", []) or []:
                for fill in getattr(action, "role_fills", None) or ():
                    triples.append((action.name, _obj_name(fill.role),
                                    _obj_name(fill.filler)))
    return triples


def _validate_fill_one_filler(model) -> List[str]:
    """[fill-one-filler] (2.4.0-4): one action fills the same role more
    than once, with the same or a different object. At most one object
    fills a role at any time (§7.8.2)."""
    counts: Dict[Tuple[str, str], int] = {}
    for action, role, _ in _effect_fills(model):
        counts[(action, role)] = counts.get((action, role), 0) + 1
    return [
        f"[fill-one-filler] Action '{action}' fills role '{role}' more than once: "
        f"at most one object fills a role at any time. (§7.8.2)"
        for (action, role), n in counts.items() if n > 1
    ]


def _validate_fill_filled_role(model) -> List[str]:
    """[W-fill-role-filled] (2.4.0-4): an action fills a role that a
    `fills` statement already fills. A filled role is not refilled, so
    the engine always refuses the action (§7.8.2, §7.6.3). Advisory."""
    from el_engine import role_fillers

    stated: Dict[str, str] = {}
    for obj, role in role_fillers(model):
        stated.setdefault(role, obj)
    warnings: List[str] = []
    seen: Set[Tuple[str, str]] = set()
    for action, role, _ in _effect_fills(model):
        if role not in stated or (action, role) in seen:
            continue
        seen.add((action, role))
        warnings.append(
            f"[W-fill-role-filled] Action '{action}' fills role '{role}', which "
            f"'{stated[role]}' already fills (a fills statement): one object fills a "
            f"role at a time and a filled role is not refilled, so the action is "
            f"always refused. (§7.8.2, §7.6.3)"
        )
    return warnings


def _validate_fill_excluded_role(model) -> List[str]:
    """[W-fill-excluded-role] (2.4.0-4): an action fills role R with an
    object that, by a `fills` statement, fills a role S, where R's
    assignment_policy excludes S or S's excludes R (`excludes_role`).
    The engine always refuses the action (§7.8.2 NOTE 5, §7.6.2).
    Advisory."""
    from el_engine import _excluded_roles, role_fillers

    excludes = _excluded_roles(model)
    stated = role_fillers(model)
    warnings: List[str] = []
    seen: Set[Tuple[str, str, str]] = set()
    for action, role, filler in _effect_fills(model):
        for other in sorted({r for obj, r in stated if obj == filler}):
            if (action, role, other) in seen:
                continue
            if other in excludes.get(role, ()):
                policy, excluded = role, other
            elif role in excludes.get(other, ()):
                policy, excluded = other, role
            else:
                continue
            seen.add((action, role, other))
            warnings.append(
                f"[W-fill-excluded-role] Action '{action}' fills role '{role}' with "
                f"'{filler}', which fills '{other}'; the assignment policy of "
                f"'{policy}' excludes '{excluded}', so the action is always refused. "
                f"(§7.8.2 NOTE 5, §7.6.2)"
            )
    return warnings


def _validate_fill_not_modelled(model) -> List[str]:
    """[W-fill-not-modelled] (2.4.0-4): once per role that some action
    fills. The verifier does not model the fill: a static model has no
    filler from it, and a hybrid model sees the filler only once the act
    has run (§7.6.2 NOTE 2, §7.8.2). Advisory."""
    by_role: Dict[str, List[str]] = {}
    for action, role, _ in _effect_fills(model):
        actions = by_role.setdefault(role, [])
        if action not in actions:
            actions.append(action)
    return [
        f"[W-fill-not-modelled] Role '{role}' is filled by an action "
        f"({', '.join(actions)}): the verifier does not model the fill. A static "
        f"model has no filler from it, so the role's actions and on_join tokens "
        f"are missing for that filler; a hybrid model sees the filler only once "
        f"the act has run. (§7.6.2 NOTE 2, §7.8.2)"
        for role, actions in by_role.items()
    ]


def _validate_burden_embargo_conflict(model) -> List[str]:
    """
    V-17: An ACTIVE Burden's for_action must not match an ACTIVE Embargo's
    for_action — the spec would obligate an actor to perform the one
    action it is simultaneously prohibited from performing. (§6.4.3
    obligation, §6.4.4 prohibition)

    Specification-time check, not a Kripke/runtime one — consistent with
    the specification_time_assurance conflict-resolution strategy already
    used at the federation level (§7.9.1 NOTE 3), rather than letting the
    Kripke builder (el_kripke.py) silently mask or resolve the conflict at
    model-construction time.

    Direct for_action-to-for_action string comparison — the field both
    Burden and Embargo already carry — not DeonticToken.inhibited_by_embargo
    (confirmed dead/unused repo-wide during T5's build: no scenario sets it,
    no toolchain code reads it) and not the Action-scoped
    inhibited_by_embargo linkage T5's Embargo guard uses
    (el_kripke.py:_build_embargo_inhibition_index). This rule checks a
    different, simpler thing than that guard: not "is this specific Permit
    blocked by a linked Embargo" but "does a Burden's required action
    directly collide with an Embargo's prohibited action" — no
    Action-scoped traversal needed here.

    Single-domain-scoped, same caveat as T5's Embargo guard: cannot detect
    conflicts where the Burden and Embargo belong to different domains in a
    federation, since domain_scope does not exist on bare DeonticToken
    today — see "Permit/Embargo missing domain scope" in
    docs/CONCEPTS_INDEX.md.
    """
    errors: List[str] = []
    burdens = [
        t for t in _collect(model, "DeonticToken")
        if getattr(t, "kind", None) == "burden"
        and getattr(t, "state", None) == "active"
        and getattr(t, "for_action", None)
    ]
    embargoes = [
        t for t in _collect(model, "DeonticToken")
        if getattr(t, "kind", None) == "embargo"
        and getattr(t, "state", None) == "active"
        and getattr(t, "for_action", None)
    ]

    for burden in burdens:
        for embargo in embargoes:
            if burden.for_action == embargo.for_action:
                errors.append(
                    f"[V-17] Burden '{burden.name}' requires action "
                    f"'{burden.for_action}', which Embargo '{embargo.name}' "
                    f"actively prohibits — normative conflict. (§6.4.3, §6.4.4)"
                )

    return errors
