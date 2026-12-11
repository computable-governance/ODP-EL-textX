"""
el_parser.py
============
Core parsing entry-point for DSL-EL.

Loads el_grammar.tx via textX, creates a metamodel, and exposes
a clean parse() function that returns a validated, typed model.

Usage
-----
    from el_parser import parse, ParseResult

    result = parse("my_spec.el")
    if result.ok:
        spec = result.model
        for warning in result.warnings:   # advisory only; does not affect .ok
            print(warning)
    else:
        for err in result.errors:
            print(err)

Dependencies
------------
    pip install textX
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, List, Optional

try:
    from textx import metamodel_from_file
    from textx.exceptions import TextXError, TextXSemanticError, TextXSyntaxError
except ImportError as exc:
    raise ImportError(
        "textX is required: pip install textX"
    ) from exc

# textX get_model() walks via hasattr(p, 'parent'); root objects must not
# declare parent — use _ELNode for roots, _ELParentable for contained objects.
# See el_domain.py base class hierarchy and Igor Dejanovic's recommendation (June 2026).

from el_domain import DOMAIN_CLASSES, RoleFillerRef

# ── Path resolution ──────────────────────────────────────────────────────────

_HERE = Path(__file__).parent
GRAMMAR_PATH = _HERE.parent / "grammar" / "v2" / "el_grammar.tx"


# ── Result type ──────────────────────────────────────────────────────────────

@dataclass
class ParseResult:
    """Holds a parsed model, a list of error strings, and a list of
    advisory warning strings.

    AM-89: warnings (validator messages prefixed "[W-", e.g. "[W-16b]")
    never affect .ok and are never mixed into .errors — see parse()'s
    validation step below for where the split happens. Before this
    amendment, a spec with only a warning and no genuine error still made
    .ok False, which is wrong: every consumer that gates on .ok (this
    module's own __main__, el_reasoner.py's and fhir_mapper.py's CLIs, and
    134 test-suite call sites of the "assert result.ok, result.errors"
    pattern) would refuse a spec that actually loaded and validated fine
    apart from an advisory note."""
    model: Optional[Any] = None
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


# ── Object processors ────────────────────────────────────────────────────────

def _inject_token_defaults(token):
    """Shared default injection for DeonticToken and InlineToken."""
    if not token.discharge_mode:
        token.discharge_mode = 'eventual'
    if not token.priority:
        token.priority = 'normal'
    # AM-22: triggered_by / discharged_by default to None (already set by
    # dataclass, but explicit here for documentation and future processors).
    if not hasattr(token, 'triggered_by'):
        token.triggered_by = None
    if not hasattr(token, 'discharged_by'):
        token.discharged_by = None


def process_deontic_token(token):
    """P1: inject discharge_mode and priority defaults when absent.
    2.1.0-16: `standing` becomes a bool (the grammar matches the keyword)."""
    _inject_token_defaults(token)
    token.standing = token.standing == 'standing'



def process_inline_token(token):
    """P1b: same defaults as P1 for role-scoped InlineToken (AM-24)."""
    _inject_token_defaults(token)


def process_enterprise_object(obj):
    """P2: flatten ObjectBody fields into EnterpriseObject; discard wrapper."""
    if obj.body:
        obj.holds_tokens = [ht.token for ht in obj.body.holds_tokens]
        # AM-93: entries are kept as DelegatedFrom records (.delegator +
        # .duration together), not dissolved to bare refs like principal_of.
        obj.delegated_from = list(obj.body.delegated_from)
        obj.principal_of = [po.agent for po in obj.body.principal_of]
        obj.body = None


def process_role(role):
    """P3: split role.items into typed sublists, and set the role's
    occurrence bounds from its first `instances:` line, if it has one."""
    for item in role.items:
        cls = type(item).__name__
        if cls == 'HoldsToken':
            role.holds_tokens.append(item.token)
        elif cls == 'InlineToken':
            # AM-24: InlineToken is the token itself (not a wrapper around a ref)
            role.holds_tokens.append(item)
        elif cls == 'PolicyRef':
            role.policy_refs.append(item)
        elif cls == 'SubObjectiveRef':
            role.satisfies_objectives.append(item.objective)
        elif cls == 'Action':
            role.actions.append(item)
        elif cls == 'ConditionalAction':
            role.conditional_actions.append(item)
        elif cls == 'InstancesDecl':
            role.instance_decls.append(item)
    role.items = []
    if role.instance_decls:
        decl = role.instance_decls[0]
        role.min_instances = decl.minimum
        if decl.upper is None:
            role.max_instances = decl.minimum
        elif decl.upper.unbounded:
            role.max_instances = None
        else:
            role.max_instances = decl.upper.maximum


def process_action(action):
    """P4: unwrap description; split items into typed sublists."""
    if action.description:
        action.description = action.description.value
    for item in action.items:
        cls = type(item).__name__
        if cls == 'ActorRef':
            action.actors.append(item.role_name)
        elif cls == 'ArtefactRef':
            action.artefacts.append(item.ref_name)
        elif cls == 'ResourceRef':
            action.resources.append(item)
        elif cls == 'PreconditionDecl':
            # 2.1.0-11: a Comparison, or the plain fact string as before
            action.preconditions.append(
                item.comparison if item.comparison is not None else item.description)
        elif cls == 'DeonticRequirement':
            action.deontic_requirements.append(item)
        elif cls == 'DeonticEffect':
            action.deontic_effects.append(item)
        elif cls == 'RoleFillEffect':  # 2.4.0-2: kept apart from deontic_effects
            action.role_fills.append(item)
        elif cls == 'FavouredByItem':
            action.favoured_by.append(item.token)
        elif cls == 'EmitsDecl':
            # AM-22: last EmitsDecl wins if multiple appear (grammar allows only one)
            action.emits = item.event
        elif cls == 'DeclaresViolationItem':  # AM-115
            action.declares_violation_of.append(item.burden)
    action.items = []


def process_conditional_action(ca):
    """P5: unwrap description; split items into typed sublists."""
    if ca.description:
        ca.description = ca.description.value
    for item in ca.items:
        cls = type(item).__name__
        if cls == 'RequiresPermitItem':
            ca.requires_permits.append(item.token)
        elif cls == 'InhibitedByItem':
            ca.inhibited_by.append(item.token)
        elif cls == 'FavouredByItem':
            ca.favoured_by.append(item.token)
        elif cls == 'ActorRef':
            ca.actors.append(item.role_name)
        elif cls == 'DeonticEffect':
            ca.deontic_effects.append(item)
    ca.items = []


def process_step(step):
    """P6: split items; extract nested Steps as sub_steps."""
    for item in step.items:
        cls = type(item).__name__
        if cls == 'DescriptionAttr':
            step.description = item.value
        elif cls == 'ActorRef':
            step.actors.append(item.role_name)
        elif cls == 'ArtefactRef':
            step.artefacts.append(item.ref_name)
        elif cls == 'ResourceRef':
            step.resources.append(item)
        elif cls == 'PreconditionDecl':
            # 2.1.0-11: a Comparison, or the plain fact string as before
            step.preconditions.append(
                item.comparison if item.comparison is not None else item.description)
        elif cls == 'DeonticRequirement':
            step.deontic_requirements.append(item)
        elif cls == 'DeonticEffect':
            step.deontic_effects.append(item)
        elif cls == 'Step':
            step.sub_steps.append(item)
    step.items = []


def process_process(proc):
    """P7: unwrap SatisfiesObjective wrappers to direct SubObjective refs."""
    proc.satisfies_objectives = [s.objective for s in proc.satisfies_objectives]


def process_community(community):
    """P11: resolve NormativePolicyRef wrappers to NormativePolicy (AM-41).

    Community's grammar rule types normative_policies directly
    (normative_policies+=NormativePolicyRef), unlike Domain/Federation's
    body_items catch-all — so textX populates the field with raw
    NormativePolicyRef wrappers, not resolved policies. This processor
    unwraps them, matching the resolved-policy convention already used by
    process_domain (P8) and process_federation (P9).
    """
    community.normative_policies = [
        ref.policy for ref in community.normative_policies
    ]
    # AM-114: `obj fills role` statements, as Domain's (P8) RoleFillerRef.
    community.role_fillers = [
        RoleFillerRef(obj=rf.obj, role=rf.role) for rf in community.role_fillers
    ]


def process_domain(domain):
    """P8: split body_items into typed sublists.

    AM-33: Lifecycle item (if present) assigned to domain.lifecycle
    (field itself inherited from Community).
    AM-40 (proposed): role-based controlling_role/controlled_role/fills
    syntax populated alongside the existing object-reference syntax.
    Both may be used; neither is required by this processor.
    A controlled role with no `instances:` line takes any number of
    fillers (minimum 0, no maximum); P3 has already run on each role, so
    a written line is kept.
    """
    for item in domain.body_items:
        cls = type(item).__name__
        if cls == 'DomainControllingObj':
            domain.controlling_objects.append(item.obj)
        elif cls == 'DomainControlledObj':
            domain.controlled_objects.append(item.obj)
        elif cls == 'DomainControllingRole':
            domain.controlling_roles.append(item.role)
        elif cls == 'DomainControlledRole':
            if not item.role.instance_decls:
                item.role.min_instances = 0
                item.role.max_instances = None
            domain.controlled_roles.append(item.role)
        elif cls == 'DomainRoleFiller':
            domain.role_fillers.append(RoleFillerRef(
                obj=item.obj, role=item.role, via=item.via,
            ))
        elif cls == 'PolicyRef':
            domain.policy_refs.append(item)
        elif cls == 'NormativePolicyRef':     # AM-28
            domain.normative_policies.append(item.policy)
        elif cls == 'Lifecycle':              # AM-33
            domain.lifecycle = item
    domain.body_items = []


def process_token_group(group):
    """P10: unwrap TokenGroupMember wrappers into TokenGroup.tokens (AM-26)."""
    for m in group.members:
        if m.token is not None:
            group.tokens.append(m.token)
    group.members = []


def process_evaluation(ev):
    """P12: flatten the structured EvaluationTarget/EvaluationResult match
    rules (AM-60 grammar extension — see DN_003)
    into flat Evaluation fields. Backward compatible: the pre-existing
    free-text form (STRING/STRING) still populates target/result as
    plain strings exactly as before, with target_token/result_code left
    None so the engine's claim logic correctly treats it as inert,
    matching current behaviour for any existing credit-rating-style
    evaluation.
    """
    raw_target = ev.target
    if getattr(raw_target, "target_token", None) is not None:
        ev.target_token = raw_target.target_token
        ev.target = getattr(raw_target.target_token, "name", str(raw_target.target_token))
    else:
        ev.target = getattr(raw_target, "target_text", "") or ""
        ev.target_token = None

    raw_result = ev.result
    result_code = getattr(raw_result, "result_code", None)
    if result_code:
        ev.result_code = result_code
        ev.result = result_code
    else:
        ev.result = getattr(raw_result, "result_text", "") or ""
        ev.result_code = None


def process_violation_response(vr):
    """P13 (AM-115): unwrap each RevokesItem into the Authorization it
    names, so ViolationResponse.revokes is a List[Authorization].
    2.5.0: SuspendsItem and ExpiresItem are unwrapped the same way into
    ViolationResponse.suspends and ViolationResponse.expires."""
    vr.revokes = [item.authorization for item in vr.revokes]
    vr.suspends = [item.authorization for item in vr.suspends]
    vr.expires = [item.authorization for item in vr.expires]


def _split_role_label(label):
    """('A', 'dev') for a written 'A.dev'; (None, 'dev') for 'dev'. A
    missing label stays as it is, so an absent field reads as before."""
    if label and "." in label:
        community, _, plain = label.partition(".")
        return community, plain
    return None, label


def process_deontic_effect(eff):
    """P14: a written `Community.role` on `from` / `to` is split. The
    stored from_role / to_role keep only the label, so the engine and the
    verifier compare the strings they always compared; the community part
    goes to from_community / to_community for the validator. An absent
    `each` / `one` word is stored as None."""
    eff.from_community, eff.from_role = _split_role_label(eff.from_role)
    eff.to_community, eff.to_role = _split_role_label(eff.to_role)
    eff.from_spread = eff.from_spread or None
    eff.to_spread = eff.to_spread or None


def process_authorization(auth):
    """P15: a written `Community.role` on `to_role` is split, as P14."""
    auth.authorized_role_community, auth.authorized_role = _split_role_label(
        auth.authorized_role)


# ── Role labels: looked up per community ──────────────────────────────────────
#
# A role is a placeholder for behaviour defined in its community, and its
# name is only a label: A.dev and B.dev are different roles. textX's default
# search takes every role with a label from the whole specification, and
# refuses a label that two communities declare. These providers look a role
# reference up per community instead (see RoleLabel in the grammar):
#   1. a qualified Community.role names that community's role;
#   2. else the enclosing community, federation or domain's own role with
#      that label;
#   3. else the one role with that label anywhere in the specification;
#   4. else, with two or more, an error that names each as Community.role.
# A reference with no enclosing body (a violation response) goes straight
# to 3 and 4. The run time still compares labels only.

_ROLE_HOLDERS = ("Community", "Federation", "Domain")


def _enclosing_role_holder(obj):
    """The Community, Federation or Domain that contains obj, else None."""
    node = obj
    while node is not None:
        if type(node).__name__ in _ROLE_HOLDERS:
            return node
        node = getattr(node, "parent", None)
    return None


def _roles_declared_by(element):
    """The roles a Community, Federation or Domain declares, whether or not
    the object processors have already moved them out of the raw body."""
    roles = list(getattr(element, "roles", None) or [])
    roles += list(getattr(element, "controlling_roles", None) or [])
    roles += list(getattr(element, "controlled_roles", None) or [])
    for item in getattr(element, "body_items", None) or []:
        kind = type(item).__name__
        if kind == "Role":
            roles.append(item)
        elif kind in ("DomainControllingRole", "DomainControlledRole"):
            roles.append(item.role)
    seen, unique = set(), []
    for role in roles:
        if id(role) not in seen:
            seen.add(id(role))
            unique.append(role)
    return unique


def _role_scope(obj, attr, obj_ref):
    """Scope provider for the six role cross-references."""
    from textx import get_children, get_model, textx_isinstance
    from textx.exceptions import TextXSemanticError
    from textx.scoping.tools import get_parser

    model = get_model(obj)

    def _fail(text):
        line, col = get_parser(obj).pos_to_linecol(obj_ref.position)
        raise TextXSemanticError(
            text, line=line, col=col, filename=getattr(model, "_tx_filename", None))

    label = obj_ref.obj_name
    community, _, plain = label.rpartition(".")
    if community:
        holders = [e for e in model.elements
                   if type(e).__name__ in _ROLE_HOLDERS and e.name == community]
        if not holders:
            _fail(f"Role {label}: no community, federation or domain named "
                  f"{community}.")
        found = [r for h in holders for r in _roles_declared_by(h) if r.name == plain]
        if not found:
            _fail(f"Role {label}: {community} declares no role named {plain}.")
        return found[0]

    holder = _enclosing_role_holder(obj)
    if holder is not None:
        local = [r for r in _roles_declared_by(holder) if r.name == label]
        if len(local) == 1:
            return local[0]
        if len(local) > 1:
            _fail(f"name {label} is not unique.")

    anywhere = get_children(
        lambda x: hasattr(x, "name") and x.name == label
        and textx_isinstance(x, obj_ref.cls),
        model)
    if len(anywhere) == 1:
        return anywhere[0]
    if len(anywhere) > 1:
        choices = ", ".join(
            f"{getattr(_enclosing_role_holder(r), 'name', '?')}.{label}"
            for r in anywhere)
        _fail(f"name {label} is not unique: write one of {choices}.")
    return None


_ROLE_REFERENCES = (
    "RoleFiller.role", "DomainRoleFiller.role", "MemberRef.fills",
    "RoleFillEffect.role", "ViolationResponse.burden_role", "Role.type_ref",
)


def process_federation(fed):
    """P9: split body_items into typed sublists; unwrap thin wrappers.

    AM-25: objective is set directly by textX (direct grammar attribute, not in
    body_items). EventDecl items are now collected into fed.events.
    AM-26: Role items collected into fed.roles; MemberRef stored whole (not
    dissolved) so represented_by and fills attributes are preserved.
    AM-33: Lifecycle item (if present) assigned to fed.lifecycle.
    """
    for item in fed.body_items:
        cls = type(item).__name__
        if cls == 'FedSharedObjective':
            fed.shared_objectives.append(item.description)
        elif cls == 'Role':                   # AM-26: federation role
            fed.roles.append(item)
        elif cls == 'RoleFiller':             # AM-114: `obj fills role`
            fed.role_fillers.append(RoleFillerRef(obj=item.obj, role=item.role))
        elif cls == 'MemberRef':              # AM-26: store whole ref, not item.community
            fed.members.append(item)
        elif cls == 'PolicyRef':
            fed.policy_refs.append(item)
        elif cls == 'Invariant':
            fed.invariants.append(item)
        elif cls == 'WithdrawalBehaviour':
            fed.withdrawal_behaviour = item.description
        elif cls == 'ConflictResolution':
            fed.conflict_resolution = item
        elif cls == 'EventDecl':              # AM-25
            fed.events.append(item)
        elif cls == 'NormativePolicyRef':     # AM-28
            fed.normative_policies.append(item.policy)
        elif cls == 'Lifecycle':              # AM-33
            fed.lifecycle = item
    fed.body_items = []


# ── Metamodel builder ─────────────────────────────────────────────────────────

def _build_metamodel():
    """
    Build the textX metamodel from the grammar file.

    textX options used:
      auto_init_obj  — textX pre-populates list attributes to []
                        so validators never see None for empty lists.
      global_model_params — exposed to custom obj processors if needed.
    """
    mm = metamodel_from_file(str(GRAMMAR_PATH), classes=DOMAIN_CLASSES)
    mm.register_obj_processors({
        'DeonticToken':       process_deontic_token,       # P1
        'InlineToken':        process_inline_token,        # P1b (AM-24)
        'EnterpriseObject':   process_enterprise_object,   # P2
        'Role':               process_role,                # P3
        'Action':             process_action,              # P4
        'ConditionalAction':  process_conditional_action,  # P5
        'Step':               process_step,                # P6
        'Process':            process_process,             # P7
        'Domain':             process_domain,              # P8
        'Federation':         process_federation,          # P9
        'TokenGroup':         process_token_group,         # P10 (AM-26)
        'Community':          process_community,           # P11 (AM-41)
        'Evaluation':         process_evaluation,          # P12 (AM-60)
        'ViolationResponse':  process_violation_response,  # P13 (AM-115)
        'DeonticEffect':      process_deontic_effect,      # P14: Community.role, each/one
        'Authorization':      process_authorization,       # P15: Community.role
        # 2.1.0-1: match-rule converters. A decimal is held as written
        # (Decimal('4.50'), never a binary float); an integer as int.
        'DecimalNumber':      Decimal,
        'IntegerNumber':      int,
        'DurationCount':      int,   # 2.2.0-4: a comparison's duration count
        'InstanceCount':      int,   # a role's `instances:` bound
    })
    # Role labels are looked up per community (see _role_scope).
    mm.register_scope_providers({ref: _role_scope for ref in _ROLE_REFERENCES})
    return mm


_METAMODEL = None   # lazy singleton


def _get_metamodel():
    global _METAMODEL
    if _METAMODEL is None:
        _METAMODEL = _build_metamodel()
    return _METAMODEL


# ── Public API ────────────────────────────────────────────────────────────────

def parse(source: str | Path, *, validate: bool = True) -> ParseResult:
    """
    Parse a DSL-EL specification file.

    Parameters
    ----------
    source   : path to a .el file OR a raw string containing EL text.
    validate : run semantic validation after parsing (recommended).

    Returns
    -------
    ParseResult with .model (EnterpriseSpec) on success, or .errors list.
    """
    mm = _get_metamodel()
    result = ParseResult()

    try:
        if isinstance(source, (str, Path)) and os.path.isfile(str(source)):
            model = mm.model_from_file(str(source))
        else:
            model = mm.model_from_str(str(source))
    except TextXSyntaxError as exc:
        result.errors.append(f"[SYNTAX] {exc}")
        return result
    except TextXSemanticError as exc:
        result.errors.append(f"[SEMANTIC] {exc}")
        return result
    except TextXError as exc:
        result.errors.append(f"[PARSE ERROR] {exc}")
        return result

    result.model = model

    if validate:
        from el_validator import validate_spec
        semantic_messages = validate_spec(model)
        # AM-89: validate_spec() itself is untouched — it still returns one
        # flat list mixing "[V-...]"/"[V-NEW-...]" errors with "[W-...]"
        # warnings, same as always. The split into result.errors vs.
        # result.warnings happens here, and only here, by prefix — the
        # same "[W-" convention _validate_satisfaction_singleton() (V-16b)
        # already used before any caller actually honoured it.
        result.errors.extend(m for m in semantic_messages if not m.startswith("[W-"))
        result.warnings.extend(m for m in semantic_messages if m.startswith("[W-"))

    return result


def parse_string(text: str, *, validate: bool = True) -> ParseResult:
    """Convenience wrapper for in-memory EL text."""
    return parse(text, validate=validate)


# ── Model introspection helpers ───────────────────────────────────────────────

def collect(model, cls_name: str) -> List[Any]:
    """
    Collect all objects of a given class name from the flat element list.

    Works on an EnterpriseSpec model returned by parse().
    """
    return [
        e for e in model.elements
        if type(e).__name__ == cls_name
    ]


def find_by_name(model, cls_name: str, name: str) -> Optional[Any]:
    """Return the first element of cls_name whose .name == name."""
    for e in collect(model, cls_name):
        if getattr(e, "name", None) == name:
            return e
    return None


# ── CLI entry-point ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    import sys, json

    if len(sys.argv) < 2:
        print("Usage: python el_parser.py <spec.el>")
        sys.exit(1)

    result = parse(sys.argv[1])
    if result.ok:
        spec = result.model
        print(f"✓ Parsed '{spec.name}' successfully.")
        print(f"  Elements: {len(spec.elements)}")
        counts = {}
        for e in spec.elements:
            t = type(e).__name__
            counts[t] = counts.get(t, 0) + 1
        for t, n in sorted(counts.items()):
            print(f"    {t}: {n}")
    else:
        print("✗ Parse/validation errors:")
        for err in result.errors:
            print(f"  {err}")
        sys.exit(1)
