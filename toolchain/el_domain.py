"""
el_domain.py
============
Domain classes for the DSL-EL computable governance toolchain.

Each class corresponds to a grammar rule in grammar/v2/el_grammar.tx and
is registered with textX via the ``classes=`` parameter in el_parser.py
(Step 3). textX instantiates these directly during parsing, replacing the
generic object model with typed domain objects — eliminating the separate
compilation/hydration step.

Design principles
-----------------
- Grammar is the schema: every class attribute name matches the
  corresponding grammar rule attribute exactly, so textX can populate
  fields without any renaming.
- Frozen dataclasses: ``frozen=True`` enforces the immutability this
  WorldState design relies on. Pydantic may replace
  dataclasses once structure stabilises (Step 5).
- Object processors (Step 4) handle post-parse work: injecting enum
  defaults, flattening body wrappers, splitting unified item lists into
  typed sublists, and unwrapping thin grammar artefacts.
- Stub classes: constructs with no current runtime role (Federation,
  Domain, Correspondence, Lifecycle sub-parts) are included as stubs so
  the parser never produces untyped generic objects.

Standard reference: ISO/IEC 15414:2015 (BS ISO/IEC 15414:2015)

Class inventory (mirrors STEP1_grammar_audit.md):
    Group A  — EnterpriseSpec
    Group B  — EnterpriseObject, ObjectBody, DelegatedFrom, PrincipalOf
    Group C  — DeonticToken, TokenGroup
    Group D  — Policy, PolicyRule, AffectedElement, SettingBehaviour,
               Enforcement, Duration, NumberInterval,
               PolicyEnvelope, EnvelopeRule,
               NormativePolicy, NormativePolicyRef (AM-28),
               NormativePolicyEnforcement (AM-42)
    Group E  — Community, EventDecl, Objective, SubObjective, Invariant,
               AssignmentPolicy, AssignmentRule subtypes, JoinLeaveEffect,
               CommunityInteraction
    Group F  — Role, InlineToken, Action, EmitsDecl, DeclaresViolationItem (AM-115),
               DeonticRequirement,
               DeonticEffect, RoleFillEffect (2.4.0-2), ConditionalAction,
               Process, Step, ActorRef, ArtefactRef, ResourceRef, DescriptionAttr,
               SubObjectiveRef, SatisfiesObjective,
               RequiresPermitItem, InhibitedByItem, FavouredByItem,
               InstancesDecl, InstanceUpper
    Group G— Lifecycle, Establishing, EmbeddedCommitment, Changes,
               Terminating
    Group H  — CommunityObject, Domain, DomainControllingObj, DomainControlledObj,
               DomainControllingRole, DomainControlledRole, DomainRoleFiller,
               RoleFiller (AM-114), Federation, FedSharedObjective, MemberRef,
               WithdrawalBehaviour, ConflictResolution
               (RoleFillerRef is also defined in this group but is a plain
               Python helper, not a registered grammar class — see below)
    Group I  — Commitment, Delegation, Authorization, Prescription,
               Declaration, Evaluation, ViolationResponse, RevokesItem (AM-115),
               SuspendsItem, ExpiresItem (2.5.0)
    Group J  — Correspondence
    Group K  — PolicyRef
    Enums    — all enum types (incl. AM-23: DurationUnit, EnvelopeRuleKind)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, List, Optional, TYPE_CHECKING

# ---------------------------------------------------------------------------
# Enums
# All values are the exact keyword strings used in the grammar so that
# object processors can compare directly against parsed strings.
# ---------------------------------------------------------------------------

class ObjectKind(str, Enum):
    """§7.4 enterprise object taxonomy."""
    party           = "party"
    agent           = "agent"
    active_object   = "active_object"
    artefact_object = "artefact_object"
    resource_object = "resource_object"


class DeonticKind(str, Enum):
    """§6.4.3–6.4.5 deontic token types."""
    burden  = "burden"
    permit  = "permit"
    embargo = "embargo"


class TokenState(str, Enum):
    """§7.8.7 deontic token states."""
    active  = "active"
    pending = "pending"


class DischargeMode(str, Enum):
    """AM-13: controls Layer 4 AF verification.
    strict   — holder must act at first opportunity; AF holds by construction.
    eventual — holder may delay; AF may not hold (default).
    """
    eventual = "eventual"
    strict   = "strict"


class PriorityLevel(str, Enum):
    """AM-15: obligation priority for Layer 4 utility function (§C.3).
    Weights: critical=1.0, high=0.75, normal=0.5, low=0.25.
    """
    critical = "critical"
    high     = "high"
    normal   = "normal"
    low      = "low"


class DeonticRuleKind(str, Enum):
    """§6.5.1, §7.8.8 policy rule kinds."""
    obligation    = "obligation"
    permission    = "permission"
    prohibition   = "prohibition"
    authorization = "authorization"


class AffectedScope(str, Enum):
    """§6.5.2 scope of affected behaviour."""
    role      = "role"
    community = "community"
    process   = "process"
    action    = "action"
    object    = "object"


class EnforcementMode(str, Enum):
    """§7.9.4 policed enforcement modes."""
    optimistic  = "optimistic"
    pessimistic = "pessimistic"


class AssignableKind(str, Enum):
    """§7.7 sub-objective assignment targets."""
    role    = "role"
    process = "process"


class DeonticReqKind(str, Enum):
    """§6.4.6 conditional action requirement kinds."""
    requires_permit      = "requires_permit"
    inhibited_by_embargo = "inhibited_by_embargo"
    favoured_by_burden   = "favoured_by_burden"


class TokenOp(str, Enum):
    """§6.4.7, §7.8.7 deontic token lifecycle operations."""
    create   = "create"
    destroy  = "destroy"
    transfer = "transfer"
    activate = "activate"
    pend     = "pend"
    clone    = "clone"


class JoinLeaveKind(str, Enum):
    """§7.8.7 NOTE 3 — direction of join/leave token transfer."""
    join  = "join"
    leave = "leave"


class ConflictResolutionKind(str, Enum):
    """§7.9.2 NOTE 3 — federation conflict resolution strategies."""
    specification_time_assurance = "specification_time_assurance"
    runtime_prevention           = "runtime_prevention"
    runtime_resolution           = "runtime_resolution"
    failure_handling             = "failure_handling"


class ViewpointName(str, Enum):
    """§11 ODP viewpoint names for correspondence declarations."""
    information   = "information"
    computational = "computational"
    engineering   = "engineering"
    technology    = "technology"


class ViolationResponseKind(str, Enum):
    """§6.3.8, §7.8.6 NOTE 2 — prescribed response to a violation."""
    escalate  = "escalate"
    remediate = "remediate"
    penalise  = "penalise"
    terminate = "terminate"


class DurationUnit(str, Enum):
    """AM-23: time unit for Duration policy values."""
    minute  = "minute";  minutes = "minutes"
    hour    = "hour";    hours   = "hours"
    day     = "day";     days    = "days"
    week    = "week";    weeks   = "weeks"
    month   = "month";   months  = "months"
    year    = "year";    years   = "years"


class EnvelopeRuleKind(str, Enum):
    """AM-23: policy envelope constraint type. 2.1.0-1: range."""
    one   = "one"
    set   = "set"
    list  = "list"
    range = "range"


# ---------------------------------------------------------------------------
# Base class hierarchy — Igor Dejanovic's recommendation
# textX get_model() walks via hasattr(p, 'parent'); root objects must not
# declare parent — use _ELNode for roots, _ELParentable for contained objects
# ---------------------------------------------------------------------------

@dataclass
class _ELNode:
    """Base for root-level domain objects that have no textX containment parent.

    textX 4.x get_model() loops `while hasattr(p, "parent"): p = p.parent`.
    Root objects must NOT declare parent — otherwise the loop overshoots the
    root and returns None, breaking get_location() and get_parser() for
    registered processors. Only EnterpriseSpec inherits this class.
    """


@dataclass
class _ELParentable(_ELNode):
    """Base for all contained domain objects.

    Declares the 'parent' field that textX 4.x injects into every custom
    class's __init__ call (_end_model_construction in textx/model.py).
    get_model() traversal stops at an _ELNode root (which has no 'parent'
    attribute). All domain classes except EnterpriseSpec inherit this class.
    """
    parent: Optional[Any] = field(default=None, repr=False, compare=False)


# ---------------------------------------------------------------------------
# Group A — Top-level container
# ---------------------------------------------------------------------------

@dataclass
class EnterpriseSpec(_ELNode):
    """§7.1, §7.2 — top-level enterprise specification container.

    Grammar rule: EnterpriseSpec
    textX registration: classes=[EnterpriseSpec, ...]
    """
    name:                str              = ""
    description:         Optional[str]   = None
    field_of_application: Optional[str]  = None
    scope:               Optional[str]   = None
    elements:            List            = field(default_factory=list)
    # elements is List[SpecElement union] — typed post-parse by object processor


# ---------------------------------------------------------------------------
# Group B — Enterprise objects
# ---------------------------------------------------------------------------

@dataclass
class DelegatedFrom(_ELParentable):
    """§6.6.8 NOTE 3 — static initial delegation declaration.

    Grammar rule: DelegatedFromDecl
    AM-93: one record per `delegated_from` line; an EnterpriseObject holds
    a list of them (kept by object processor P2, not dissolved).
    """
    delegator: Optional[object] = None   # → EnterpriseObject ref
    duration:  Optional[str]   = None


@dataclass
class PrincipalOf(_ELParentable):
    """Grammar rule: PrincipalOfDecl — inverse of delegated_from.

    Folded into EnterpriseObject by object processor (P2).
    """
    agent: Optional[object] = None       # → EnterpriseObject ref


@dataclass
class HoldsToken(_ELParentable):
    """Grammar rule: HoldsToken — token held by an enterprise object.

    Wrapper dissolved by object processor (P2/P3).
    """
    token: Optional[object] = None       # → DeonticToken ref


@dataclass
class ObjectBody(_ELParentable):
    """Grammar rule: ObjectBody — body of an EnterpriseObjectDecl.

    Wrapper dissolved by object processor (P2); fields folded into
    EnterpriseObject directly.
    """
    holds_tokens:    List = field(default_factory=list)  # List[HoldsToken]
    delegated_from:  List = field(default_factory=list)  # List[DelegatedFrom]
    principal_of:    List = field(default_factory=list)  # List[PrincipalOf]


@dataclass
class EnterpriseObject(_ELParentable):
    """§6.3.1, §6.6.1, §6.6.8, §7.4 — enterprise object (party, agent, etc.).

    Grammar rule: EnterpriseObjectDecl (renamed from ObjectDecl per AM-15).
    Registered against 'EnterpriseObjectDecl' in textX classes= list.

    Cross-viewpoint naming convention (AM-15):
        EnterpriseObjectDecl → EnterpriseObject  (enterprise viewpoint)
        Future: ComputationalObjectDecl → ComputationalObject, etc.

    Object processor (P2) folds ObjectBody fields into this class directly
    and discards the ObjectBody wrapper.
    """
    kind:         str            = ""     # ObjectKind enum value
    name:         str            = ""
    type_ref:     Optional[object] = None  # → EnterpriseObject (isa)
    description:  Optional[str] = None
    body:         Optional[ObjectBody] = None  # dissolved by P2

    # Folded from ObjectBody by object processor P2:
    holds_tokens:   List = field(default_factory=list)  # List[DeonticToken]
    delegated_from: List = field(default_factory=list)  # List[DelegatedFrom] (AM-93)
    principal_of:   List = field(default_factory=list)  # List[EnterpriseObject]


# ---------------------------------------------------------------------------
# Group C — Deontic tokens
# ---------------------------------------------------------------------------

@dataclass
class DeonticToken(_ELParentable):
    """§6.4.3–6.4.5, §7.8.7 — deontic token (burden, permit, or embargo).

    Grammar rule: DeonticTokenDecl
    Single class covering all three kinds; discriminated by .kind field.

    Object processor (P1) injects defaults:
        discharge_mode = DischargeMode.eventual  (if absent)
        priority       = PriorityLevel.normal    (if absent)
    """
    kind:                 str            = ""      # DeonticKind
    name:                 str            = ""
    # 2.1.0-16: a standing duty (P1 turns the keyword into True/False)
    standing:             object         = False
    keeps:                Optional[object] = None  # Comparison
    ends_at:              Optional[object] = None  # Instant | Date
    ends_at_policy:       Optional[object] = None  # → Policy (date or instant)
    ended_by:             Optional[object] = None  # → EventDecl ref
    for_action:           Optional[str] = None
    state:                str            = ""      # TokenState
    deadline:             Optional[str] = None
    deadline_policy:      Optional[object] = None  # 2.2.0-7: → Policy (duration)
    triggered_by:         Optional[object] = None  # AM-22: → EventDecl ref
    discharged_by:        Optional[object] = None  # AM-22: → EventDecl ref
    discharge_mode:       str            = "eventual"  # DischargeMode; P1 default
    priority:             str            = "normal"    # PriorityLevel; P1 default
    description:          Optional[str] = None
    requires_permit_for:  Optional[str] = None
    inhibited_by_embargo: Optional[str] = None
    favoured_by_burden:   Optional[str] = None


@dataclass
class TokenGroup(_ELParentable):
    """§6.4.2 — named group of deontic tokens.

    Grammar rule: TokenGroup
    """
    name:    str  = ""
    members: List = field(default_factory=list)  # List[TokenGroupMember]; cleared by P10
    tokens:  List = field(default_factory=list)  # List[DeonticToken]; populated by P10


@dataclass
class TokenGroupMember(_ELParentable):
    """§6.4.2 — thin wrapper for one member declaration in a TokenGroup.

    Grammar rule: TokenGroupMember
    Object processor P10 unwraps .token into TokenGroup.tokens and clears members.
    """
    token: Optional[object] = None   # → DeonticToken ref


# ---------------------------------------------------------------------------
# Group D — Policies
# ---------------------------------------------------------------------------

@dataclass
class PolicyRule(_ELParentable):
    """§6.5.1, §7.8.8 — a single deontic rule within a policy.

    Grammar rule: PolicyRule
    """
    kind:      str = ""   # DeonticRuleKind
    target:    str = ""   # plain ID — known design debt (should be cross-ref)
    rule_text: str = ""


@dataclass
class AffectedElement(_ELParentable):
    """§6.5.2 — identifies which roles/processes/actions a policy constrains.

    Grammar rule: AffectedElement
    """
    scope:    str = ""   # AffectedScope
    ref_name: str = ""   # plain ID — known design debt


@dataclass
class SettingBehaviour(_ELParentable):
    """§7.9.3 — behaviour that changes the policy value.

    Grammar rule: SettingBehaviourDecl
    """
    description:          Optional[str]  = None
    who_can_change:       Optional[str]  = None
    negotiation_required: bool           = False


@dataclass
class Enforcement(_ELParentable):
    """§7.9.4 — enforcement mode for a policy.

    Grammar rule: Enforcement
    unpoliced?='unpoliced' is a textX boolean match — True/False assigned
    directly at parse time, no object processor needed.
    """
    mode:      Optional[str]  = None   # EnforcementMode; None = unpoliced
    mechanism: Optional[str]  = None
    unpoliced: bool            = False


@dataclass
class NormativePolicyEnforcement(_ELParentable):
    """AM-42, §7.9.4 — enforcement mode for a NormativePolicy.

    Grammar rule: NormativePolicyEnforcement
    Reuses Policy.Enforcement's EnforcementMode vocabulary (mode:
    'optimistic' | 'pessimistic'; unpoliced: bool) by direct reference,
    not a redeclaration — deliberately omits Enforcement's 'mechanism'
    sub-field, per NormativePolicy's lightweight design principle
    (docs/CONCEPTS_INDEX.md, "NormativePolicy scope").
    """
    mode:      Optional[str]  = None   # EnforcementMode; None = unpoliced
    unpoliced: bool            = False


@dataclass
class PolicyRef(_ELParentable):
    """Policy reference used inside Community, Role, Federation, Domain.

    Grammar rule: PolicyRef
    """
    policy:   Optional[object] = None   # → Policy ref
    scope:    Optional[str]    = None   # AffectedScope
    ref_name: Optional[str]    = None


@dataclass
class Duration(_ELParentable):
    """AM-23: typed duration value (e.g. 30 minutes). ISO 15414 Figure A.4."""
    value: int = 0
    unit:  str = ""   # DurationUnit


@dataclass
class CompareDuration(Duration):
    """2.2.0-4: a duration limit in a comparison (60 days); never signed.
    The same value and unit as a Duration, and the same kind."""


@dataclass
class NumberInterval(_ELParentable):
    """AM-23: integer range value (e.g. 7..10). ISO 15414 Figure A.4.
    Grammar attrs: lower=INT '..' upper=INT (renamed from from/to — Python keyword conflict).
    """
    lower: int = 0
    upper: int = 0


@dataclass
class Instant(_ELParentable):
    """2.1.0-1: a date and time of day with a UTC offset, as written
    (2026-11-30T17:00+10:00). ISO 8601 extended format. Not converted."""
    value: str = ""


@dataclass
class Date(_ELParentable):
    """2.1.0-1: a calendar date, as written (2026-11-30). ISO 8601
    extended format. Not converted."""
    value: str = ""


@dataclass
class Percentage(_ELParentable):
    """2.1.0-1: a percentage. value is the number as written (4.25 for
    4.25%), a Decimal or an int, not a fraction."""
    value: Optional[object] = None   # Decimal | int


@dataclass
class Amount(_ELParentable):
    """2.1.0-1: a number with a currency code (250.00 AUD). value is a
    Decimal or an int, as written; code is as written (ISO 4217 form
    checked by the validator). Never converted between currencies."""
    value: Optional[object] = None   # Decimal | int
    code:  str = ""


@dataclass
class OptionSet(_ELParentable):
    """2.2.0-10: a named set of options a policy value may take.

    Grammar rule: OptionSet
    'options' name=ID '[' options+=ID[','] ']'
    """
    name:    str  = ""
    options: List = field(default_factory=list)  # List[str]


@dataclass
class EnvelopeRule(_ELParentable):
    """AM-23: single constraint inside a PolicyEnvelope.
    2.1.0-1: a range rule holds its inclusive ends in lower/upper and
    leaves values empty; the list rules leave lower/upper None."""
    kind:   str  = ""    # EnvelopeRuleKind
    values: List = field(default_factory=list)  # List[PolicyValue]
    lower:  Optional[object] = None  # RangeBound
    upper:  Optional[object] = None  # RangeBound


@dataclass
class PolicyEnvelope(_ELParentable):
    """AM-23, ISO 15414 Figure A.4, §7.9.2 — constrains the set of policy values."""
    envelope_rules: List = field(default_factory=list)  # List[EnvelopeRule]


@dataclass
class Policy(_ELParentable):
    """§6.5, §7.9 — governance policy declaration.

    Grammar rule: PolicyDecl
    """
    name:              str            = ""
    policy_type:       str            = ""      # AM-23: PolicyType keyword or user-defined ID
    description:       Optional[str] = None
    initial_value:     Optional[object] = None  # typed PolicyValue: int, Decimal, Percentage, Amount, Date, Instant, Duration, NumberInterval, str, bool
    envelope:          Optional[PolicyEnvelope] = None  # AM-23: replaces plain str
    rules:             List           = field(default_factory=list)  # List[PolicyRule]
    affected_elements: List           = field(default_factory=list)  # List[AffectedElement]
    setting_behaviour: Optional[SettingBehaviour] = None
    enforcement:       Optional[Enforcement]       = None


# ---------------------------------------------------------------------------
# AM-28 — NormativePolicy (DSL extension, §6.5 specialisation)
# ---------------------------------------------------------------------------

@dataclass
class NormativePolicy(_ELParentable):
    """AM-28 — DSL extension specialising §6.5 Policy for externally-
    grounded normative instruments.

    IS-A Policy in the standard sense: has value, envelope, and setting
    behaviour. The setting_behaviour refers to an external process
    (legislative amendment, standards review cycle) not an internal role.

    Valid only in Domain and Federation body items (V-NEW-20).

    kind values: legislation | regulation | standard | guideline | contractual
    """
    name:              str            = ""
    description:       Optional[str] = None
    source:            str            = ""     # citation — mandatory
    url:               Optional[str] = None     # AM-43 — optional link for the citation
    kind:              str            = ""     # NormativePolicyKind — mandatory
    enforcement:       Optional[NormativePolicyEnforcement] = None  # AM-42
    policy_type:       Optional[str] = None
    initial_value:     Optional[object] = None
    review_cycle:      Optional[object] = None  # Duration
    setting_behaviour: Optional[str] = None     # prose — external process


@dataclass
class NormativePolicyRef(_ELParentable):
    """AM-28 — reference to a top-level NormativePolicy from a Domain
    or Federation body item.

    Grammar rule: NormativePolicyRef
    Object processors dissolve this into domain.normative_policies /
    federation.normative_policies.
    """
    policy: Optional[object] = None   # → NormativePolicy ref


# ---------------------------------------------------------------------------
# Group E — Community and its sub-parts
# ---------------------------------------------------------------------------

@dataclass
class SubObjective(_ELParentable):
    """§7.7 — sub-objective within a community objective.

    Grammar rule: SubObjectiveDecl
    """
    name:             str            = ""
    description:      str            = ""
    assigned_to_kind: Optional[str] = None   # AssignableKind
    assigned_to_name: Optional[str] = None   # plain ID — known design debt


@dataclass
class SubObjectiveRef(_ELParentable):
    """Grammar rule: SubObjectiveRef — wrapper dissolved by P3."""
    objective: Optional[object] = None   # → SubObjective ref


@dataclass
class InlineToken(_ELParentable):
    """AM-24, §6.4, §7.8.2 — token declared and held inline on a role.

    Scoped to one role; cannot be referenced from DelegationDecl,
    CommitmentDecl, or AuthorizationDecl (V-NEW-18).
    Object processor P3 adds InlineToken instances to Role.holds_tokens.
    """
    kind:          str            = ""      # DeonticKind
    name:          str            = ""
    for_action:    Optional[str] = None
    state:         str            = ""      # TokenState
    deadline:      Optional[str] = None
    deadline_policy: Optional[object] = None  # 2.2.0-7: → Policy (duration)
    triggered_by:  Optional[object] = None  # AM-22: → EventDecl ref
    discharged_by: Optional[object] = None  # AM-22: → EventDecl ref
    discharge_mode: str           = "eventual"   # DischargeMode; P1 default
    priority:      str            = "normal"     # PriorityLevel; P1 default
    description:   Optional[str] = None


@dataclass
class SatisfactionArg(_ELParentable):
    """AM-29 — thin wrapper for a single SatisfactionCondition argument.

    Grammar rule: SatisfactionArg
    Holds a plain ID string (not a typed cross-reference) so that
    el_kripke.py can resolve it as either a TokenGroup name or a
    DeonticToken name after the full model is available.
    """
    name: str = ""


@dataclass
class SatisfactionCondition(_ELParentable):
    """AM-27/AM-29 — machine-checkable objective satisfaction condition.

    Grammar rule: SatisfactionCondition
    raw_args holds SatisfactionArg objects parsed from the grammar.
    The resolution of whether each arg is a TokenGroup reference
    (AM-27, single arg matching a declared TokenGroup) or a direct
    DeonticToken name (AM-29, one or more token names) happens in
    el_kripke.py _build_satisfaction_conditions() and el_validator.py.
    """
    operator: str = ""
    raw_args: List = field(default_factory=list)  # List[SatisfactionArg]


@dataclass
class Objective(_ELParentable):
    """§6.2, §7.7 — community objective.

    Grammar rule: Objective
    """
    description:    str            = ""
    satisfaction:   Optional[object] = None  # → SatisfactionCondition (AM-27)
    sub_objectives: List           = field(default_factory=list)  # List[SubObjective]


@dataclass
class Invariant(_ELParentable):
    """Community or federation invariant.

    Grammar rule: InvariantDecl
    """
    name:        str = ""
    description: str = ""


@dataclass
class AssignmentPolicy(_ELParentable):
    """§7.6.2, §7.8.2 — rules governing role fulfilment.

    Grammar rule: AssignmentPolicyDecl
    """
    role_name: str  = ""    # plain ID — known design debt (should be Role ref)
    rules:     List = field(default_factory=list)  # List[AssignmentRule subtypes]


# AssignmentRule subtypes — four concrete alternatives

@dataclass
class RequiresCapabilityRule(_ELParentable):
    """Grammar rule: RequiresCapabilityRule"""
    description: str = ""

@dataclass
class ExcludesRoleRule(_ELParentable):
    """Grammar rule: ExcludesRoleRule"""
    excluded_role_name: str = ""

@dataclass
class RequiresTokenRule(_ELParentable):
    """Grammar rule: RequiresTokenRule"""
    kind:        str = ""   # DeonticKind
    description: str = ""

@dataclass
class RequiresRelationRule(_ELParentable):
    """Grammar rule: RequiresRelationRule"""
    description: str = ""


@dataclass
class JoinLeaveEffect(_ELParentable):
    """§7.8.7 NOTE 3 — token transfer when object fills or leaves a role.

    Grammar rule: JoinLeaveEffect
    Object processor (P10) infers .kind from parse tree structure.
    """
    role_name: str            = ""
    token:     Optional[object] = None   # → DeonticToken ref
    kind:      str            = ""       # JoinLeaveKind; P10 inferred


@dataclass
class CommunityInteraction(_ELParentable):
    """§7.3.2 — relationship between communities.

    Grammar rule: CommunityInteraction
    """
    other:          Optional[object] = None   # → Community ref
    common_policies: List = field(default_factory=list)  # List[PolicyRef]
    invariants:      List = field(default_factory=list)  # List[Invariant]
    description:     Optional[str]   = None


@dataclass
class EventDecl(_ELParentable):
    """ODP Part 2 §8.4 — named event scoped to a community.

    Events trigger and discharge deontic tokens (§6.4) and communicate
    state changes between roles (§6.3.6).
    Grammar rule: EventDecl
    """
    name:        str            = ""
    description: Optional[str] = None


@dataclass
class Community(_ELParentable):
    """§6.2, §7.3 — purpose-bound grouping with shared objective and contract.

    Grammar rule: Community
    AM-21: contract?='contract' qualifier promoted to boolean flag;
           invariants, assignment_policies, join_leave_effects promoted
           from Contract sub-block to direct community fields.
    AM-22: events list added for community-scoped EventDecl declarations.
    AM-41: normative_policies added — widens NormativePolicy from
           Domain/Federation-only to any plain Community (§7.3.1's
           universal-binding contract property). Populated by P11
           (process_community), which resolves each NormativePolicyRef
           wrapper to its .policy, same pattern as P8/P9 already use for
           Domain/Federation.
    """
    contract:            bool           = False  # AM-21: optional 'contract' qualifier
    name:                str            = ""
    type_ref:            Optional[object] = None   # → Community (isa)
    description:         Optional[str]  = None
    objective:           Optional[Objective] = None
    events:              List = field(default_factory=list)  # AM-22: List[EventDecl]
    invariants:          List = field(default_factory=list)  # AM-21: List[Invariant]
    assignment_policies: List = field(default_factory=list)  # AM-21: List[AssignmentPolicy]
    join_leave_effects:  List = field(default_factory=list)  # AM-21: List[JoinLeaveEffect]
    role_fillers:        List = field(default_factory=list)  # AM-114: List[RoleFillerRef] (P11)
    roles:               List = field(default_factory=list)  # List[Role]
    processes:           List = field(default_factory=list)  # List[Process]
    policy_refs:         List = field(default_factory=list)  # List[PolicyRef]
    normative_policies:  List = field(default_factory=list)  # List[NormativePolicy] (AM-41)
    interactions:        List = field(default_factory=list)  # List[CommunityInteraction]
    lifecycle:           Optional[object] = None              # → Lifecycle


# ---------------------------------------------------------------------------
# Group F — Roles, Actions, Processes, Steps
# ---------------------------------------------------------------------------

@dataclass
class DescriptionAttr(_ELParentable):
    """Grammar artefact: DescriptionAttr wrapper.

    Dissolved by object processors P4/P5 — .value → parent.description.
    """
    value: str = ""


@dataclass
class ActorRef(_ELParentable):
    """Grammar rule: ActorRef — actor role reference inside an action/step."""
    role_name: str = ""


@dataclass
class ArtefactRef(_ELParentable):
    """Grammar rule: ArtefactRef — artefact reference inside an action/step."""
    ref_name: str = ""


@dataclass
class ResourceRef(_ELParentable):
    """Grammar rule: ResourceRef — resource reference inside an action/step."""
    ref_name:   str  = ""
    consumable: bool = False


@dataclass
class DeonticRequirement(_ELParentable):
    """§6.4.6 — deontic requirement on an action participant.

    Grammar rule: DeonticReqDecl
    """
    kind:      str            = ""    # DeonticReqKind
    token:     Optional[object] = None  # → DeonticToken ref
    role_name: Optional[str]  = None


@dataclass
class DeonticEffect(_ELParentable):
    """§6.4.7, §7.8.7 — effect on token lifecycle when action is performed.

    Grammar rule: DeonticEffectDecl
    """
    operation: str            = ""    # TokenOp
    token:     Optional[object] = None  # → DeonticToken ref
    # The stored role strings are bare labels: the parser splits a written
    # `Community.role` into the label (here) and the community (below), so
    # the engine and the verifier compare what they always compared.
    from_role: Optional[str]  = None
    to_role:   Optional[str]  = None
    # `each` or `one` written before the role, else None. Read by the
    # validator only; the run time does not read it yet.
    from_spread: Optional[str] = None
    to_spread:   Optional[str] = None
    # The community part of a qualified role, else None. Read by the
    # validator only.
    from_community: Optional[str] = None
    to_community:   Optional[str] = None


@dataclass
class RoleFillEffect(_ELParentable):
    """2.4.0-2, §7.6.2, §7.8.2 — an action's effect that an object comes
    to fill a role when the action is performed.

    Grammar rule: RoleFillEffect. P4 collects it in Action.role_fills.
    """
    role:   Optional[object] = None  # → Role ref
    filler: Optional[object] = None  # → EnterpriseObject ref


@dataclass
class PreconditionDecl(_ELParentable):
    """Grammar rule: PreconditionDecl — action/step precondition.
    2.1.0-11: either a plain fact (description) or a Comparison."""
    description: str = ""
    comparison: Optional[object] = None   # Comparison


@dataclass
class Comparison(_ELParentable):
    """2.1.0-11: a reported value compared with a limit:
    "<fact>" <op> <literal or policy>. The DSL compares; it does not
    compute."""
    fact:    str = ""                     # key of the reported value in the act's facts
    op:      str = ""                     # CompareOp: >= <= > < == != (2.2.0-2)
    literal: Optional[object] = None      # int | Decimal | Percentage | Amount
    policy:  Optional[object] = None      # → Policy


@dataclass
class EmitsDecl(_ELParentable):
    """AM-22, ODP Part 2 §8.4 — event raised when an action is performed.

    Grammar rule: EmitsDecl (ActionBodyItem alternative).
    Object processor P4 extracts .event into Action.emits.
    """
    event: Optional[object] = None   # → EventDecl ref


@dataclass
class DeclaresViolationItem(_ELParentable):
    """AM-115, §6.6.5, §7.10.4 — `declares_violation_of <burden>` in an
    Action body. Object processor P4 collects .burden into
    Action.declares_violation_of."""
    burden: Optional[object] = None   # → DeonticToken ref


# ConditionalAction item wrappers — dissolved by P5

@dataclass
class RequiresPermitItem(_ELParentable):
    """Grammar rule: RequiresPermitItem"""
    token: Optional[object] = None   # → DeonticToken ref

@dataclass
class InhibitedByItem(_ELParentable):
    """Grammar rule: InhibitedByItem"""
    token: Optional[object] = None   # → DeonticToken ref

@dataclass
class FavouredByItem(_ELParentable):
    """Grammar rule: FavouredByItem"""
    token: Optional[object] = None   # → DeonticToken ref


@dataclass
class Action(_ELParentable):
    """§6.3.6, §7.8.4 — enterprise action.

    Grammar rule: ActionDecl
    Object processor (P4) splits .items and unwraps DescriptionAttr.
    """
    name:        str            = ""
    description: Optional[str] = None   # P4: unwrapped from DescriptionAttr
    items:       List           = field(default_factory=list)  # raw; P4 splits

    # Populated by object processor P4:
    actors:               List = field(default_factory=list)  # List[str] role_names
    artefacts:            List = field(default_factory=list)  # List[str] ref_names
    resources:            List = field(default_factory=list)  # List[ResourceRef]
    preconditions:        List = field(default_factory=list)  # List[str]
    deontic_requirements: List = field(default_factory=list)  # List[DeonticRequirement]
    deontic_effects:      List = field(default_factory=list)  # List[DeonticEffect]
    role_fills:           List = field(default_factory=list)  # 2.4.0-2: List[RoleFillEffect]; P4, declared order
    emits:                Optional[object] = None  # AM-22: → EventDecl ref; P4 from EmitsDecl
    favoured_by:          List = field(default_factory=list)  # List[DeonticToken]; P4 from FavouredByItem
    declares_violation_of: List = field(default_factory=list)  # AM-115: List[DeonticToken]; P4 from DeclaresViolationItem


@dataclass
class ConditionalAction(_ELParentable):
    """§6.4.6 — action whose occurrence depends on deontic state.

    Grammar rule: ConditionalActionDecl
    Object processor (P5) splits .items and unwraps DescriptionAttr.
    """
    name:        str            = ""
    description: Optional[str] = None   # P5: unwrapped
    items:       List           = field(default_factory=list)  # raw; P5 splits

    # Populated by object processor P5:
    requires_permits: List = field(default_factory=list)  # List[DeonticToken]
    inhibited_by:     List = field(default_factory=list)  # List[DeonticToken]
    favoured_by:      List = field(default_factory=list)  # List[DeonticToken]
    actors:           List = field(default_factory=list)  # List[str]
    deontic_effects:  List = field(default_factory=list)  # List[DeonticEffect]


@dataclass
class SatisfiesObjective(_ELParentable):
    """Grammar rule: SatisfiesObjective — wrapper dissolved by P7."""
    objective: Optional[object] = None   # → SubObjective ref


@dataclass
class Step(_ELParentable):
    """§6.3.7, §7.8.5 — abstraction of an action within a process.

    Grammar rule: StepDecl
    Object processor (P6) splits .items.
    """
    name:   str            = ""
    refines_step: Optional[object] = None   # → Step ref (refines)
    items:  List           = field(default_factory=list)  # raw; P6 splits

    # Populated by object processor P6:
    description:          Optional[str] = None
    actors:               List = field(default_factory=list)
    artefacts:            List = field(default_factory=list)
    resources:            List = field(default_factory=list)
    preconditions:        List = field(default_factory=list)
    deontic_requirements: List = field(default_factory=list)
    deontic_effects:      List = field(default_factory=list)
    sub_steps:            List = field(default_factory=list)  # List[Step]


@dataclass
class Process(_ELParentable):
    """§6.3.7, §7.8.5 — collection of steps in a prescribed manner.

    Grammar rule: ProcessDecl
    Object processor (P7) unwraps SatisfiesObjective wrappers.
    """
    name:                 str            = ""
    description:          Optional[str] = None
    satisfies_objectives: List           = field(default_factory=list)  # List[SubObjective] refs; P7
    initiation:           str            = ""
    termination:          str            = ""
    steps:                List           = field(default_factory=list)  # List[Step]


@dataclass
class Role(_ELParentable):
    """§6.3.5, §7.8.2, §7.8.3 — abstract position in a community.

    Grammar rule: RoleDecl
    Object processor (P3) splits .items into typed sublists.
    """
    interface:    bool          = False   # interface?='interface'
    name:         str           = ""
    type_ref:     Optional[object] = None  # → Role (isa)
    description:  Optional[str] = None
    items:        List          = field(default_factory=list)  # raw; P3 splits

    # Populated by object processor P3:
    holds_tokens:        List = field(default_factory=list)  # List[DeonticToken]
    policy_refs:         List = field(default_factory=list)  # List[PolicyRef]
    satisfies_objectives: List = field(default_factory=list)  # List[SubObjective]
    actions:             List = field(default_factory=list)  # List[Action]
    conditional_actions: List = field(default_factory=list)  # List[ConditionalAction]

    # `instances:` lines, all kept so the validator sees a repeated one.
    # The bounds are the first line's; with no line, exactly one (P8 sets
    # 0 and no maximum on a domain's controlled role). Read only by the
    # validator for now.
    instance_decls: List          = field(default_factory=list)  # List[InstancesDecl]
    min_instances:  int           = 1
    max_instances:  Optional[int] = 1     # None: no maximum


@dataclass
class InstancesDecl(_ELParentable):
    """Grammar rule: InstancesDecl — `instances:` line of a role body."""
    minimum: int              = 0
    upper:   Optional[object] = None   # → InstanceUpper; None: maximum = minimum

@dataclass
class InstanceUpper(_ELParentable):
    """Grammar rule: InstanceUpper — the `..` part of an `instances:` line."""
    unbounded: str              = ""     # '*' when there is no maximum
    maximum:   Optional[object] = None   # int, when a number is written


# ---------------------------------------------------------------------------
# Group G — Community lifecycle
# ---------------------------------------------------------------------------

@dataclass
class EmbeddedCommitment(_ELParentable):
    """Inline commitment inside establishing behaviour.

    Grammar rule: EmbeddedCommitment
    actor_name is a plain ID — not a cross-ref (known design debt).
    """
    actor_name:  str = ""
    description: str = ""


@dataclass
class Establishing(_ELParentable):
    """§7.6.1 — community establishing behaviour.

    Grammar rule: EstablishingDecl
    """
    implicit:    bool = False
    established_by: Optional[object] = None  # AM-33: → EventDecl ref
    description: Optional[str] = None
    commitments: List = field(default_factory=list)  # List[EmbeddedCommitment]


@dataclass
class Changes(_ELParentable):
    """§7.6.3 — dynamic changes allowed during community lifetime.

    Grammar rule: ChangesDecl
    """
    roles_dynamic:      bool         = False
    policies_dynamic:   bool         = False
    membership_dynamic: bool         = False
    description:        Optional[str] = None


@dataclass
class Terminating(_ELParentable):
    """§7.6.4 — community termination conditions.

    Grammar rule: TerminatingDecl
    on_objective maps to grammar attr on_objective (from on_objective_achieved).
    """
    on_objective: bool         = False
    permanent:    bool         = False
    description:  Optional[str] = None


@dataclass
class Lifecycle(_ELParentable):
    """§7.6 — community lifecycle declaration.

    Grammar rule: LifecycleDecl
    """
    establishing: Optional[Establishing] = None
    changes:      Optional[Changes]      = None
    terminating:  Optional[Terminating]  = None


# ---------------------------------------------------------------------------
# Group H — Domain and Federation (stub-level for now; extended in Step 7)
# ---------------------------------------------------------------------------

@dataclass
class DomainControllingObj(_ELParentable):
    """Grammar rule: DomainControllingObj"""
    obj: Optional[object] = None   # → EnterpriseObject ref

@dataclass
class DomainControlledObj(_ELParentable):
    """Grammar rule: DomainControlledObj"""
    obj: Optional[object] = None   # → EnterpriseObject ref

@dataclass
class DomainControllingRole(_ELParentable):
    """Grammar rule: DomainControllingRole (AM-40, proposed)"""
    role: Optional[object] = None   # embedded Role

@dataclass
class DomainControlledRole(_ELParentable):
    """Grammar rule: DomainControlledRole (AM-40, proposed)"""
    role: Optional[object] = None   # embedded Role

@dataclass
class DomainRoleFiller(_ELParentable):
    """Grammar rule: DomainRoleFiller (AM-40, proposed)"""
    obj:  Optional[object] = None   # → EnterpriseObject ref
    role: Optional[object] = None   # → Role ref
    via:  Optional[object] = None   # → Federation ref, optional

@dataclass
class RoleFiller(_ELParentable):
    """Grammar rule: RoleFiller (AM-114, §7.8.2) — `obj fills role` in a
    Community or Federation body. P9/P11 convert each to a RoleFillerRef."""
    obj:  Optional[object] = None   # → EnterpriseObject ref
    role: Optional[object] = None   # → Role ref

@dataclass
class RoleFillerRef:
    """AM-40 (proposed) — a resolved obj/role/via triple for Domain role-filling.
    AM-114: also Community/Federation `fills` statements (via None)."""
    obj:  Optional[object] = None   # → EnterpriseObject ref
    role: Optional[object] = None   # → Role ref
    via:  Optional[object] = None   # → Federation ref, optional


@dataclass
class CommunityObject(_ELParentable):
    """§6.2.2, §7.8.3 — active EO abstracting a community.

    A CommunityObject represents a community as a whole in another
    community's context. It fills roles in federations and other
    communities on behalf of the community it abstracts.
    Object processor P2 does not apply — CommunityObject is a
    SpecElement, not a community body item.
    """
    name:        str            = ""
    description: Optional[str] = None
    abstracts:   Optional[object] = None   # → Community/Domain/Federation ref


@dataclass
class Domain(Community):
    """§7.5.1 — <X>-domain community type.

    AM-25: inherits Community (§7.5 — domain IS a community type), so Domain
    instances satisfy [Community] cross-references in MemberRef via isinstance.
    name, description, policy_refs, events, invariants are inherited from
    Community and not redeclared here.

    Grammar rule: Domain
    Object processor (P8) splits body_items.
    """
    # Domain-specific fields only — Community fields inherited above
    relationship:        Optional[str] = None   # characterized_by
    body_items:          List = field(default_factory=list)  # raw; P8 splits
    controlling_objects:  List = field(default_factory=list)  # List[EnterpriseObject]
    controlled_objects:   List = field(default_factory=list)  # List[EnterpriseObject]
    normative_policies:   List = field(default_factory=list)  # List[NormativePolicy] (AM-28)
    # AM-40 (proposed) — role-based alternative, populated alongside the above
    controlling_roles:    List = field(default_factory=list)  # List[Role]
    controlled_roles:     List = field(default_factory=list)  # List[Role]
    role_fillers:         List = field(default_factory=list)  # List[RoleFillerRef]


@dataclass
class FedSharedObjective(_ELParentable):
    """Grammar rule: FedSharedObjective — wrapper dissolved by P9."""
    description: str = ""

@dataclass
class MemberRef(_ELParentable):
    """Federation member reference — §7.5.2.

    Links a community to the federation, optionally specifying
    which CommunityObject represents it and which federation role it fills.
    P9 stores MemberRef objects directly in Federation.members (not dissolved).
    """
    community:      Optional[object] = None   # → Community/Domain ref
    represented_by: Optional[object] = None   # → CommunityObject (AM-26)
    fills:          Optional[object] = None   # → Role (federation role, AM-26)

@dataclass
class WithdrawalBehaviour(_ELParentable):
    """Grammar rule: WithdrawalBehaviour — wrapper dissolved by P9."""
    description: str = ""


@dataclass
class ConflictResolution(_ELParentable):
    """§7.9.2 NOTE 3 — federation conflict resolution strategy.

    Grammar rule: ConflictResolutionDecl
    """
    kind:        str            = ""    # ConflictResolutionKind
    description: Optional[str] = None


@dataclass
class Federation(_ELParentable):
    """§7.5.2, §7.9.2 — federation of pre-existing communities.

    AM-25: contract qualifier, mandatory objective (§7.7), and events list added.

    Grammar rule: Federation
    Object processor (P9) splits body_items.
    """
    contract:    bool           = False               # AM-25: optional 'contract' qualifier
    name:        str            = ""
    description: Optional[str] = None
    objective:   Optional[Objective] = None           # AM-25: mandatory per §7.7; set by grammar directly
    body_items:  List           = field(default_factory=list)  # raw; P9 splits

    # Populated by object processor P9:
    roles:                List = field(default_factory=list)  # List[Role] (AM-26)
    role_fillers:         List = field(default_factory=list)  # AM-114: List[RoleFillerRef]
    shared_objectives:    List = field(default_factory=list)  # List[str]
    members:              List = field(default_factory=list)  # List[MemberRef] (AM-26)
    policy_refs:          List = field(default_factory=list)  # List[PolicyRef]
    invariants:           List = field(default_factory=list)  # List[Invariant]
    events:               List = field(default_factory=list)  # AM-25: List[EventDecl]
    normative_policies:   List = field(default_factory=list)  # List[NormativePolicy] (AM-28)
    withdrawal_behaviour: Optional[str] = None
    conflict_resolution:  Optional[ConflictResolution] = None
    lifecycle:            Optional[object] = None              # AM-33: → Lifecycle


# ---------------------------------------------------------------------------
# Group I — Accountability speech acts
# ---------------------------------------------------------------------------

@dataclass
class Commitment(_ELParentable):
    """§6.6.2, §7.10.3 — speech act creating an obligation.

    Grammar rule: CommitmentDecl
    The created burden is the root anchor for delegation chain tracing.
    V-10: actor must be a party.
    V-15: every delegation obligation must trace to a root commitment.
    """
    name:        str            = ""
    actor:       Optional[object] = None   # → EnterpriseObject (party)
    obligation:  str            = ""
    burden:      Optional[object] = None   # → DeonticToken (burden)
    principals:  List           = field(default_factory=list)  # List[EnterpriseObject]
    description: Optional[str] = None


@dataclass
class Delegation(_ELParentable):
    """§6.6.6, §7.10.1 — speech act transferring obligation to an agent.

    Grammar rule: DelegationDecl
    Key construct for accountability chain reasoning.
    """
    name:                    str            = ""
    delegator:               Optional[object] = None   # → EnterpriseObject
    delegate:                Optional[object] = None   # → EnterpriseObject
    obligation:              str            = ""
    burden:                  Optional[object] = None   # → DeonticToken
    token_group:             Optional[object] = None   # → TokenGroup
    creates_reporting_burden: bool          = False
    duration:                Optional[str] = None
    conditions:              Optional[str] = None
    sub_delegation_allowed:  bool          = False
    revocable:               bool          = False
    description:             Optional[str] = None


@dataclass
class Authorization(_ELParentable):
    """§6.6.4, §7.10.2, §7.8.8.4 — speech act granting a permission.

    Grammar rule: AuthorizationDecl
    An empowerment (unlike mere permission): authority grants a permit
    AND undertakes a burden to facilitate.
    """
    name:                  str            = ""
    authority:             Optional[object] = None   # → EnterpriseObject
    authorized_agent:      Optional[object] = None   # → EnterpriseObject
    authorized_role:       Optional[str]   = None    # role label, alt. to authorized_agent
    # The community part of a written `Community.role`, else None. The
    # parser keeps only the label in authorized_role. Read by the validator only.
    authorized_role_community: Optional[str] = None
    permit:                Optional[object] = None   # → DeonticToken (permit)
    auth_burden:           Optional[object] = None   # → DeonticToken (burden)
    duration:              Optional[str]   = None
    conditions:            Optional[str]   = None
    sub_delegation_allowed: bool           = False
    revocable:             bool            = False
    on_revocation_embargo: Optional[str]   = None    # AM-31: plain ID → DeonticToken (embargo)
    normative_basis:       Optional[object] = None   # AM-31: → NormativePolicy
    domain_scope:          Optional[str]   = None
    description:           Optional[str]   = None


@dataclass
class Prescription(_ELParentable):
    """§6.6.3, §7.10.5 — speech act establishing a rule.

    Grammar rule: PrescriptionDecl
    Actor must be a party by nature, or delegated the permit to prescribe.
    """
    name:                    str            = ""
    actor:                   Optional[object] = None   # → EnterpriseObject
    rule_text:               str            = ""
    permit:                  Optional[object] = None   # → DeonticToken
    creates_oversight_burden: bool          = False
    description:             Optional[str] = None


@dataclass
class Declaration(_ELParentable):
    """§6.6.5, §7.10.4 — speech act establishing a state of affairs.

    Grammar rule: DeclarationDecl
    Requires a permit; effective only after an interaction.
    """
    name:                   str            = ""
    actor:                  Optional[object] = None   # → EnterpriseObject
    state_of_affairs:       str            = ""
    permit:                 Optional[object] = None   # → DeonticToken
    effective_on_interaction: bool         = False
    description:            Optional[str] = None


@dataclass
class Evaluation(_ELParentable):
    """§6.6.7 — assessment of value or system state.

    Grammar rule: EvaluationDecl

    Extended (AM-60 — see DN_003): of_target may
    reference a [DeonticToken] directly (target_token, resolved via
    process_evaluation P12) instead of only free text; result may be
    the structured accept/reject AcceptabilityResult (result_code)
    instead of only free text. target/result remain populated as
    flat strings for backward compatibility with any existing
    free-text consumer — target_token/result_code are None unless the
    structured form was used, and are what the engine's claim logic
    (el_engine.py) actually checks.
    """
    name:         str            = ""
    evaluator:    Optional[object] = None   # → EnterpriseObject
    target:       str            = ""       # flat string form, either branch
    target_token: Optional[object] = None   # → DeonticToken, only if structured form used
    result:       str            = ""       # flat string form, either branch
    result_code:  Optional[str] = None      # 'accept' | 'reject', only if structured form used
    description:  Optional[str] = None


@dataclass
class ViolationResponse(_ELParentable):
    """§6.3.8, §7.8.6, §7.8.6 NOTE 2 — prescribed obligation upon violation.

    Grammar rule: ViolationResponseDecl (AM-17)

    §7.8.6 NOTE 2: "A rule prescribing types of actions to be taken by
    an object in the event of certain types of violations. That rule is
    an obligation, which applies to that object."

    The violation response is itself a burden on the responding actor.
    violated_burden names the token whose violation fires it: a burden
    (its token 'violated'), or, 2.3.0-4, a permit or embargo (a
    ViolationRecord naming it, el_engine.declare_breach()). The attribute
    keeps its name. V-NEW-15 (burden only) was never registered and no
    longer applies.
    V-NEW-16: if response_kind is escalate, escalate_to must be a party.
    (AM-104: implemented as warning [W-23], not an error.)
    AM-104: el_engine.fire_violation_responses() reads response_kind.
    AM-115: burden_role (creates_burden_for_role) and revokes; V-NEW-23.
    2.5.0: suspends and expires, lists of Authorizations like revokes.
    """
    name:             str            = ""
    violated_burden:  Optional[object] = None   # → DeonticToken (burden)
    responding_actor: Optional[object] = None   # → EnterpriseObject
    response_kind:    str            = ""        # ViolationResponseKind
    creates_burden:   Optional[object] = None   # → DeonticToken
    burden_role:      Optional[object] = None   # AM-115: → Role (creates_burden_for_role)
    escalate_to:      Optional[object] = None   # → EnterpriseObject (party)
    revokes:          List = field(default_factory=list)  # AM-115: List[Authorization] (P13 unwraps RevokesItem)
    suspends:         List = field(default_factory=list)  # 2.5.0: List[Authorization] (P13 unwraps SuspendsItem)
    expires:          List = field(default_factory=list)  # 2.5.0: List[Authorization] (P13 unwraps ExpiresItem)
    also_on_refused_attempts: bool   = False    # 2.3.0-4: fire on refused_attempt records too
    description:      Optional[str]   = None


@dataclass
class RevokesItem(_ELParentable):
    """AM-115, §6.6.4 — `revokes: <Authorization>` in a ViolationResponse.
    Object processor P13 unwraps each into ViolationResponse.revokes."""
    authorization: Optional[object] = None   # → Authorization ref


@dataclass
class SuspendsItem(_ELParentable):
    """2.5.0 — `suspends: <Authorization>` in a ViolationResponse.
    Object processor P13 unwraps each into ViolationResponse.suspends."""
    authorization: Optional[object] = None   # → Authorization ref


@dataclass
class ExpiresItem(_ELParentable):
    """2.5.0 — `expires: <Authorization>` in a ViolationResponse.
    Object processor P13 unwraps each into ViolationResponse.expires."""
    authorization: Optional[object] = None   # → Authorization ref


# ---------------------------------------------------------------------------
# Group J — Viewpoint correspondences
# ---------------------------------------------------------------------------

@dataclass
class Correspondence(_ELParentable):
    """§11.2–11.5 — correspondence between enterprise and other viewpoints.

    Grammar rule: CorrespondenceDecl
    enterprise_concept is a plain ID — known design debt (could be cross-ref).
    """
    enterprise_concept: str            = ""
    viewpoint:          str            = ""    # ViewpointName
    viewpoint_concept:  str            = ""
    description:        Optional[str] = None


# ---------------------------------------------------------------------------
# Class registry for textX registration (Step 3)
# ---------------------------------------------------------------------------

# All classes that textX needs to instantiate during parsing.
# Pass this list as: metamodel_from_file(grammar_path, classes=DOMAIN_CLASSES)
#
# Order does not matter for textX — it matches by class name against grammar
# rule names. The grammar rule name must equal the class name exactly, with
# one exception: EnterpriseObject is registered against EnterpriseObjectDecl
# (handled via textX obj_class parameter or renaming — confirm with Igor
# before Step 3).

DOMAIN_CLASSES = [
    # A
    EnterpriseSpec,
    # B
    EnterpriseObject, ObjectBody, DelegatedFrom, PrincipalOf, HoldsToken,
    # C
    DeonticToken, TokenGroup, TokenGroupMember,
    # D
    Policy, PolicyRule, AffectedElement, SettingBehaviour, Enforcement,
    PolicyRef,
    NormativePolicy, NormativePolicyRef,  # AM-28
    NormativePolicyEnforcement,  # AM-42
    Duration, NumberInterval, EnvelopeRule, PolicyEnvelope,  # AM-23
    CompareDuration,  # 2.2.0-4
    OptionSet,  # 2.2.0-10
    Instant, Date, Percentage, Amount,  # 2.1.0-1
    Comparison,  # 2.1.0-11
    # E
    Community, EventDecl, SatisfactionCondition, SatisfactionArg, Objective, SubObjective, SubObjectiveRef, Invariant,
    AssignmentPolicy, RequiresCapabilityRule, ExcludesRoleRule,
    RequiresTokenRule, RequiresRelationRule,
    JoinLeaveEffect, CommunityInteraction,
    # F
    Role, InlineToken, Action, EmitsDecl, DeclaresViolationItem, ConditionalAction, Process, Step,
    InstancesDecl, InstanceUpper,
    DeonticRequirement, DeonticEffect, RoleFillEffect, PreconditionDecl,
    DescriptionAttr, ActorRef, ArtefactRef, ResourceRef,
    RequiresPermitItem, InhibitedByItem, FavouredByItem,
    SatisfiesObjective,
    # G
    Lifecycle, Establishing, EmbeddedCommitment, Changes, Terminating,
    # H
    CommunityObject,
    Domain, DomainControllingObj, DomainControlledObj,
    DomainControllingRole, DomainControlledRole, DomainRoleFiller, RoleFiller,
    Federation, FedSharedObjective, MemberRef, WithdrawalBehaviour,
    ConflictResolution,
    # I
    Commitment, Delegation, Authorization, Prescription, Declaration,
    Evaluation, ViolationResponse, RevokesItem, SuspendsItem, ExpiresItem,
    # J
    Correspondence,
]
