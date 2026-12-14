"""
Role labels: looked up per community, the qualified form `Community.role`,
and the words `each` / `one`. Static only: the engine, runtime and verifier
do not change and still compare labels.

A role is a placeholder for behaviour defined in its community, and its name
is only a label, so A.dev and B.dev are different roles. Role cross-references
are looked up per community (the enclosing element's own role, else the one
role with that label anywhere, else an error naming each choice). Until the
run time can tell two roles with one label apart, any use of a shared label
is an error.

Errors:
  [role-label-shared-used]       a label two or more communities declare, and
                                 something names it;
  [role-label-ambiguous]         a bare shared label on a plain-name role
                                 field, written outside all of them;
  [role-qualifier-unknown]       Community.role on a plain-name role field, and
                                 the community or the role is not declared;
  [effect-role-needs-each-one]   a bare `to` / `from` on a role that allows
                                 other than one occurrence.
Warning:
  [W-role-label-shared]          a shared label that nothing names.
"""
import contextlib
import io
from pathlib import Path

import pytest

from el_parser import _enclosing_role_holder, parse, parse_string

_REPO = Path(__file__).resolve().parent.parent

_TAGS = (
    "[role-label-shared-used]",
    "[role-label-ambiguous]",
    "[role-qualifier-unknown]",
    "[effect-role-needs-each-one]",
    "[W-role-label-shared]",
)

_END = "(clause to be confirmed)"

_HEAD = """
enterprise specification LabelProbe
party ann
party bo
party cy
burden duty { state: active discharge_mode: eventual }
permit pass { for_action: "x" state: active }
"""


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


def _result(body, validate=True):
    result = _quiet(parse_string, _HEAD + body, validate=validate)
    assert result.model is not None, result.errors
    return result


def _messages(body):
    """The role-label messages of a specification, errors then warnings."""
    result = _result(body)
    return [m for m in result.errors + result.warnings if m.startswith(_TAGS)]


def _of(messages, tag):
    return [m for m in messages if m.startswith(tag)]


def _element(model, name):
    return next(e for e in model.elements if getattr(e, "name", None) == name)


def _owner(role):
    """The name of the Community, Federation or Domain that declares role."""
    return _enclosing_role_holder(role).name


def _shared(a_head="", other_body="", objective_tail="", top=""):
    """Communities A and B both declare `dev`; A also declares `other`.
    a_head goes before A's roles, other_body inside A's role `other`."""
    return (
        'community A { objective: "o"%s\n%s\nrole dev { }\nrole other { %s }\n}\n'
        % (objective_tail, a_head, other_body)
        + 'community B { objective: "o"\nrole dev { } }\n'
        + top
    )


# A third community that uses a role of A or B from outside both.
_USES = {
    "fills": ('community C { objective: "o"\nann fills {R}\nrole mine { } }\n',
              lambda m: _element(m, "C").role_fillers[0].role),
    "domain fill": ('domain D { controlling_role role cr { } controlled_role role cd { }\n'
                    'ann fills {R} }\n',
                    lambda m: _element(m, "D").role_fillers[0].role),
    "member line": ('community C { objective: "o" }\n'
                    'federation F { objective: "o"\nmember: C fills {R} }\n',
                    lambda m: _element(m, "F").members[0].fills),
    "effect fill": ('community C { objective: "o"\nrole mine { action z { actor: mine\n'
                    'effect fill {R} with ann } } }\n',
                    lambda m: _element(m, "C").roles[0].actions[0].role_fills[0].role),
    "isa": ('community C { objective: "o"\nrole mine isa {R} { } }\n',
            lambda m: _element(m, "C").roles[0].type_ref),
    "response": ('violation_response vr { on_violation_of: duty obligates: ann\n'
                 'response_kind: escalate creates_burden: duty\n'
                 'creates_burden_for_role: {R} }\n',
                 lambda m: _element(m, "vr").burden_role),
}


# ── 1. Local first ───────────────────────────────────────────────────────────

_LOCAL = """
community A { objective: "o"
  ann fills dev
  role dev { action x { actor: dev
    effect fill dev with bo } }
  role sub isa dev { }
}
community B { objective: "o"
  bo fills dev
  role dev { }
}
federation F { objective: "o"
  role dev { }
  cy fills dev
  member: A fills dev
}
domain D { controlling_role role dev { } controlled_role role cd { }
  ann fills dev
}
"""


@pytest.mark.parametrize("kind, find", [
    ("community fills", lambda m: _element(m, "A").role_fillers[0].role),
    ("federation fills", lambda m: _element(m, "F").role_fillers[0].role),
    ("member line", lambda m: _element(m, "F").members[0].fills),
    ("domain fills", lambda m: _element(m, "D").role_fillers[0].role),
    ("effect fill", lambda m: _element(m, "A").roles[0].actions[0].role_fills[0].role),
    ("isa", lambda m: _element(m, "A").roles[1].type_ref),
])
def test_a_reference_inside_a_community_resolves_to_that_communitys_role(kind, find):
    model = _result(_LOCAL, validate=False).model
    expected = {"community fills": "A", "federation fills": "F", "member line": "F",
                "domain fills": "D", "effect fill": "A", "isa": "A"}[kind]
    role = find(model)
    assert role.name == "dev"
    assert _owner(role) == expected


def test_local_lookup_gives_the_decision_error_not_a_parse_error():
    # four elements declare `dev` and the statements name it: loads, one error
    result = _result(_LOCAL)
    shared = _of(result.errors, "[role-label-shared-used]")
    assert len(shared) == 1
    assert "'dev' is declared in A, B, F and D" in shared[0]


# ── 2. Single match ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("kind", sorted(_USES))
def test_a_unique_label_resolves_from_another_community_or_the_top_level(kind):
    template, find = _USES[kind]
    body = ('community A { objective: "o"\nrole uniqueRole { } }\n'
            + template.replace("{R}", "uniqueRole"))
    model = _result(body, validate=False).model
    role = find(model)
    assert (role.name, _owner(role)) == ("uniqueRole", "A")


@pytest.mark.parametrize("path, label", [
    ("scenarios/gp_referral/gp_referral_scenario.el", "specialistRole"),
    ("scenarios/referral/referral_scenario.el", "referredToRole"),
    ("scenarios/referral/referral_scenario.el", "gpPracticeOversightRole"),
])
def test_the_tracked_cross_community_effect_create_still_works(path, label):
    # validation is off: the superseded gp_referral specification has had a
    # validator error since before this change; the lookup is what is tested
    result = _quiet(parse, str(_REPO / path), validate=False)
    assert result.model is not None, result.errors
    targets = [
        eff.to_role
        for el in result.model.elements
        for role in getattr(el, "roles", []) or []
        for action in role.actions
        for eff in action.deontic_effects
        if eff.operation == "create"
    ]
    assert label in targets


# ── 3. Ambiguity and the qualified form ──────────────────────────────────────

@pytest.mark.parametrize("kind", sorted(_USES))
def test_a_bare_shared_label_from_outside_fails_naming_both_choices(kind):
    template, _ = _USES[kind]
    result = _quiet(parse_string, _HEAD + _shared() + template.replace("{R}", "dev"))
    assert result.model is None
    (error,) = result.errors
    assert error.startswith("[SEMANTIC]")
    assert "name dev is not unique: write one of A.dev, B.dev." in error


@pytest.mark.parametrize("kind", sorted(_USES))
@pytest.mark.parametrize("pick", ["A", "B"])
def test_the_qualified_form_selects_the_right_role(kind, pick):
    template, find = _USES[kind]
    model = _result(_shared() + template.replace("{R}", f"{pick}.dev"), validate=False).model
    role = find(model)
    assert (role.name, _owner(role)) == ("dev", pick)


def test_a_qualified_cross_reference_to_a_missing_community_or_role_fails_to_load():
    template, _ = _USES["fills"]
    for written, why in (("Z.dev", "no community, federation or domain named Z"),
                         ("A.nope", "A declares no role named nope")):
        result = _quiet(parse_string, _HEAD + _shared() + template.replace("{R}", written))
        assert result.model is None
        assert why in result.errors[0]


# ── 4. Fallback ──────────────────────────────────────────────────────────────

def test_a_fills_naming_a_role_declared_only_elsewhere_keeps_todays_error():
    body = ('community A { objective: "o"\nann fills bOnly\nrole mine { } }\n'
            'community B { objective: "o"\nrole bOnly { } }\n')
    result = _result(body)
    (error,) = result.errors
    assert "Community 'A': 'ann fills bOnly' names a role not declared in 'A'" in error
    assert "Unknown object" not in error


def test_two_roles_with_one_label_in_one_community_still_fail_when_named():
    body = 'community A { objective: "o"\nann fills dev\nrole dev { }\nrole dev { } }\n'
    result = _quiet(parse_string, _HEAD + body)
    assert result.model is None
    assert "name dev is not unique." in result.errors[0]


# ── 5. Qualified plain names ─────────────────────────────────────────────────

_PLAIN = """
community A { objective: "o"
  role dev { }
  role giver { action give { actor: giver
    effect transfer duty from A.dev to B.taker } }
}
community B { objective: "o"
  role taker { }
}
authorization au { authority: ann to_role: A.dev grants_permit: pass }
"""


def test_a_qualified_effect_role_and_to_role_store_only_the_label():
    model = _result(_PLAIN, validate=False).model
    (eff,) = _element(model, "A").roles[1].actions[0].deontic_effects
    assert (eff.from_role, eff.from_community) == ("dev", "A")
    assert (eff.to_role, eff.to_community) == ("taker", "B")
    auth = _element(model, "au")
    assert (auth.authorized_role, auth.authorized_role_community) == ("dev", "A")


def test_a_bare_effect_role_has_no_community():
    model = _result(_PLAIN.replace("A.dev", "dev").replace("B.taker", "taker"),
                    validate=False).model
    (eff,) = _element(model, "A").roles[1].actions[0].deontic_effects
    assert (eff.from_community, eff.to_community) == (None, None)
    assert (eff.from_spread, eff.to_spread) == (None, None)


def test_a_correct_qualifier_gives_no_message():
    assert _messages(_PLAIN) == []


@pytest.mark.parametrize("old, new, where, why", [
    ("to B.taker", "to Z.taker",
     "Community 'A': effect transfer duty to Z.taker",
     "no community, federation or domain named 'Z'"),
    ("to B.taker", "to B.dev",
     "Community 'A': effect transfer duty to B.dev",
     "Community 'B' declares no role 'dev'"),
    ("from A.dev", "from Z.dev",
     "Community 'A': effect transfer duty from Z.dev",
     "no community, federation or domain named 'Z'"),
    ("to_role: A.dev", "to_role: Z.dev",
     "Authorization 'au': to_role Z.dev",
     "no community, federation or domain named 'Z'"),
    ("to_role: A.dev", "to_role: B.dev",
     "Authorization 'au': to_role B.dev",
     "Community 'B' declares no role 'dev'"),
])
def test_an_unknown_qualifier_gives_the_error(old, new, where, why):
    assert _messages(_PLAIN.replace(old, new)) == [
        f"[role-qualifier-unknown] {where}: {why}. {_END}"]


# ── 6. A label that two or more communities declare ──────────────────────────

def test_a_shared_label_nothing_names_gives_the_warning_and_no_error():
    result = _result(_shared())
    assert _of(result.errors, "[role-label-shared-used]") == []
    assert result.errors == []
    assert _of(result.warnings, "[W-role-label-shared]") == [
        "[W-role-label-shared] Role label 'dev' is declared in A and B; the run time "
        "does not yet tell these roles apart. " + _END]


def test_three_communities_are_named_in_a_list():
    body = _shared() + 'community C { objective: "o"\nrole dev { } }\n'
    (warning,) = _of(_result(body).warnings, "[W-role-label-shared]")
    assert "declared in A, B and C;" in warning


def test_a_label_repeated_inside_one_community_is_not_shared():
    body = 'community A { objective: "o"\nrole dev { }\nrole dev { } }\n'
    assert _messages(body) == []   # [role-name-duplicate] is the other rule's


def test_a_roles_own_actor_line_is_part_of_its_declaration():
    body = ('community A { objective: "o"\nrole dev { action x { actor: dev } } }\n'
            'community B { objective: "o"\nrole dev { action y { actor: dev } } }\n')
    (only,) = _messages(body)
    assert only.startswith("[W-role-label-shared]")


@pytest.mark.parametrize("kind, kwargs", [
    ("fills", dict(a_head="ann fills dev")),
    ("member line", dict(top='federation F { objective: "o"\nmember: A fills A.dev }\n')),
    ("domain fills", dict(top='domain D { controlling_role role cr { } '
                              'controlled_role role cd { }\nann fills A.dev }\n')),
    ("effect to", dict(other_body="action z { actor: other\neffect create duty to dev }")),
    ("effect from", dict(other_body="action z { actor: other\neffect transfer duty from dev }")),
    ("effect fill", dict(other_body="action z { actor: other\neffect fill dev with ann }")),
    ("actor", dict(other_body="action z { actor: dev }")),
    ("isa", dict(other_body="", top='community C { objective: "o"\nrole sub isa A.dev { } }\n')),
    ("response", dict(top='violation_response vr { on_violation_of: duty obligates: ann\n'
                          'response_kind: escalate creates_burden: duty\n'
                          'creates_burden_for_role: A.dev }\n')),
    ("to_role", dict(top="authorization au { authority: ann to_role: dev grants_permit: pass }\n")),
    ("assignment policy", dict(a_head='assignment_policy for dev { requires_capability: "c" }')),
    ("excludes_role", dict(a_head='assignment_policy for other { excludes_role dev }')),
    ("on_join", dict(a_head="on_join dev transfer duty")),
    ("requirement for", dict(other_body="action z { actor: other\nrequires_permit pass for dev }")),
    ("sub-objective", dict(objective_tail='\nsub_objective s: "d" assigned_to role dev')),
])
def test_any_use_of_a_shared_label_is_an_error(kind, kwargs):
    messages = _messages(_shared(**kwargs))
    used = _of(messages, "[role-label-shared-used]")
    assert len(used) == 1, messages
    assert used[0].startswith(
        "[role-label-shared-used] Role label 'dev' is declared in A and B and is used (")
    assert used[0].endswith("; the run time cannot tell these roles apart yet, so rename "
                            "one. " + _END)
    assert _of(messages, "[W-role-label-shared]") == []


def test_the_error_names_the_first_use_in_the_suggested_form():
    body = (_shared().replace("community B { objective: \"o\"",
                              'community B { objective: "o"\nbo fills dev'))
    assert _of(_messages(body), "[role-label-shared-used]") == [
        "[role-label-shared-used] Role label 'dev' is declared in A and B and is used "
        "(B: 'bo fills dev'); the run time cannot tell these roles apart yet, so rename "
        "one. " + _END]


def test_a_use_in_a_plain_name_field_is_named_in_the_same_short_form():
    effect = _shared(other_body="action z { actor: other\neffect create duty to dev }")
    assert _of(_messages(effect), "[role-label-shared-used]") == [
        "[role-label-shared-used] Role label 'dev' is declared in A and B and is used "
        "(A: 'effect create duty to dev'); the run time cannot tell these roles apart "
        "yet, so rename one. " + _END]
    auth = _shared(top="authorization au { authority: ann to_role: B.dev "
                       "grants_permit: pass }\n")
    assert "is used (Authorization 'au': 'to_role: B.dev');" in _of(
        _messages(auth), "[role-label-shared-used]")[0]


def test_with_several_uses_the_error_names_the_first_found():
    # fills statements are looked at before effects, whatever the order written
    body = _shared(a_head="ann fills dev",
                   other_body="action z { actor: other\neffect create duty to dev }")
    (message,) = _of(_messages(body), "[role-label-shared-used]")
    assert "is used (A: 'ann fills dev');" in message


def test_one_error_per_label_not_one_per_use():
    body = _shared(a_head="ann fills dev",
                   other_body="action z { actor: other\neffect create duty to dev }")
    assert len(_of(_messages(body), "[role-label-shared-used]")) == 1
    two = (body + 'community A2 { objective: "o"\nrole sig { } }\n'
           'community B2 { objective: "o"\nann fills sig\nrole sig { } }\n')
    errors = _of(_messages(two), "[role-label-shared-used]")
    assert sorted(m.split("'")[1] for m in errors) == ["dev", "sig"]


def test_a_bare_shared_label_on_a_plain_name_field_outside_both_is_ambiguous():
    body = _shared(top='community C { objective: "o"\nrole mine { action z { actor: mine\n'
                       'effect create duty to dev } } }\n')
    assert _of(_messages(body), "[role-label-ambiguous]") == [
        "[role-label-ambiguous] Community 'C': effect create duty to dev: 'dev' is "
        "declared in A and B; write A.dev or B.dev. " + _END]


def test_a_local_or_qualified_plain_name_is_not_ambiguous():
    local = _shared(other_body="action z { actor: other\neffect create duty to dev }")
    qualified = _shared(top="authorization au { authority: ann to_role: B.dev "
                            "grants_permit: pass }\n")
    assert _of(_messages(local), "[role-label-ambiguous]") == []
    assert _of(_messages(qualified), "[role-label-ambiguous]") == []
    # both are still uses of a shared label
    assert len(_of(_messages(local), "[role-label-shared-used]")) == 1
    assert len(_of(_messages(qualified), "[role-label-shared-used]")) == 1


def test_a_top_level_authorization_to_role_is_ambiguous():
    body = _shared(top="authorization au { authority: ann to_role: dev grants_permit: pass }\n")
    assert _of(_messages(body), "[role-label-ambiguous]") == [
        "[role-label-ambiguous] Authorization 'au': to_role dev: 'dev' is declared in A "
        "and B; write A.dev or B.dev. " + _END]


# ── 7. The referral scenario ─────────────────────────────────────────────────

def test_referral_gains_exactly_one_message_the_shared_label_warning():
    result = _quiet(parse, str(_REPO / "scenarios/referral/referral_scenario.el"),
                    validate=True)
    assert result.ok, result.errors
    assert [m for m in result.errors + result.warnings if m.startswith(_TAGS)] == [
        "[W-role-label-shared] Role label 'patientRole' is declared in "
        "GPPracticeCommunity and SpecialistPracticeCommunity; the run time does not yet "
        "tell these roles apart. " + _END]


# ── 8. each / one ────────────────────────────────────────────────────────────

_MANY = """
community C { objective: "o"
  role many { instances: 3 }
  role single { }
  role worker { action x { actor: worker
    %s
  } }
}
"""


def _effects(body, **kwargs):
    """The deontic effects of worker's action x."""
    model = _result(body, **kwargs).model
    return _element(model, "C").roles[2].actions[0].deontic_effects


def _each_one(effect_line):
    return _of(_messages(_MANY % effect_line), "[effect-role-needs-each-one]")


def test_each_and_one_parse_and_are_stored_on_the_effect():
    effects = _effects(_MANY % "effect create duty to each many\n"
                               "effect transfer duty from one many to one single",
                       validate=False)
    assert [(e.from_spread, e.from_role, e.to_spread, e.to_role) for e in effects] == [
        (None, None, "each", "many"),
        ("one", "many", "one", "single"),
    ]


@pytest.mark.parametrize("role", ["oneDesk", "eachDesk", "one", "each", "oneness", "each2"])
def test_a_role_whose_name_starts_or_is_each_or_one_reads_as_before(role):
    body = ('community C { objective: "o"\nrole %s { }\nrole worker { action x { actor: worker\n'
            'effect create duty to %s\n} } }\n' % (role, role))
    (eff,) = _element(_result(body, validate=False).model, "C").roles[1].actions[0].deontic_effects
    assert (eff.to_spread, eff.to_role) == (None, role)


def test_a_role_named_one_at_the_end_of_a_line_followed_by_a_next_effect():
    body = ('community C { objective: "o"\nrole one { }\nrole worker { action x { actor: worker\n'
            'effect create duty to one\neffect create duty to each one\n} } }\n')
    effects = _element(_result(body, validate=False).model, "C").roles[1].actions[0].deontic_effects
    assert [(e.to_spread, e.to_role) for e in effects] == [(None, "one"), ("each", "one")]


@pytest.mark.parametrize("line, side", [
    ("effect create duty to many", "to"),
    ("effect transfer duty to many", "to"),
    ("effect transfer duty from many", "from"),
])
def test_a_bare_role_that_allows_several_occurrences_is_an_error(line, side):
    assert _each_one(line) == [
        f"[effect-role-needs-each-one] Community 'C': {line.replace('effect ', 'effect ', 1)}: "
        f"'many' allows up to 3 occurrences; write '{side} each many' "
        f"or '{side} one many'. The run time does not yet read either word; each means "
        f"every occurrence {'gets one' if side == 'to' else 'gives one'}, and one means one "
        f"of them, {'to be claimed' if side == 'to' else 'to be chosen'}. {_END}"
    ]


def test_the_suggested_message():
    body = ('community C { objective: "o"\nrole developer { instances: 10 }\n'
            'role worker { action x { actor: worker\neffect create reviewDuty to developer\n'
            '} } }\nburden reviewDuty { state: active }\n')
    (message,) = _of(_messages(body), "[effect-role-needs-each-one]")
    assert message.endswith(
        "effect create reviewDuty to developer: 'developer' allows up to 10 occurrences; "
        "write 'to each developer' or 'to one developer'. The run time does not yet read "
        "either word; each means every occurrence gets one, and one means one of them, "
        "to be claimed. " + _END)


@pytest.mark.parametrize("line", [
    "effect create duty to each many",
    "effect create duty to one many",
    "effect transfer duty from each many to each many",
    "effect transfer duty from one many to one many",
])
def test_each_and_one_remove_the_error(line):
    assert _each_one(line) == []


def test_a_bare_from_is_checked_on_transfer_only():
    assert _each_one("effect create duty from many to single") == []
    assert len(_each_one("effect transfer duty from many to single")) == 1


@pytest.mark.parametrize("op", ["clone", "activate", "pend", "destroy"])
def test_other_operations_are_not_checked(op):
    assert _each_one(f"effect {op} duty to many") == []


def test_the_words_are_accepted_on_a_role_with_a_maximum_of_one():
    assert _each_one("effect create duty to each single\n"
                     "effect create duty to one single") == []
    assert _each_one("effect create duty to single") == []


def test_a_role_with_faulty_bounds_gets_its_own_message_only():
    # `instances: 0` is reported by the bounds rule; no second message here
    body = _MANY.replace("instances: 3", "instances: 0") % "effect create duty to many"
    assert _each_one("effect create duty to nobodyAtAll") == []
    result = _result(body)
    assert _of(result.errors, "[effect-role-needs-each-one]") == []
    assert len(_of(result.errors, "[instances-zero-maximum]")) == 1


def test_a_name_that_is_no_role_is_not_checked():
    assert _each_one("effect create duty to nobodyAtAll") == []


def test_an_unbounded_role_needs_the_word_too():
    body = _MANY.replace("instances: 3", "instances: 0..*") % "effect create duty to many"
    (message,) = _of(_messages(body), "[effect-role-needs-each-one]")
    assert "'many' allows any number of occurrences" in message


def test_a_domain_controlled_role_with_no_instances_line_counts_as_many():
    body = ('domain D { controlling_role role boss { } controlled_role role member { }\n'
            'ann fills boss\nbo fills member }\n'
            'community C { objective: "o"\nrole worker { action x { actor: worker\n'
            'effect create duty to member\neffect create duty to boss\n} } }\n')
    (message,) = _of(_messages(body), "[effect-role-needs-each-one]")
    assert "to member: 'member' allows any number of occurrences" in message


def test_the_label_is_looked_up_as_in_a_reference_qualified_then_local_then_single():
    # A's own `many` allows one; B's allows three. Written bare inside A it
    # is A's (no error); `B.many` is B's (error); from a third community the
    # single match is... none, because two declare it, so only the qualified
    # form can be checked.
    body = ('community A { objective: "o"\nrole many { }\nrole worker { action x { actor: worker\n'
            'effect create duty to many\neffect create duty to B.many\n} } }\n'
            'community B { objective: "o"\nrole many { instances: 3 } }\n')
    (message,) = _of(_messages(body), "[effect-role-needs-each-one]")
    assert "effect create duty to B.many: 'many' allows up to 3 occurrences" in message
    assert "write 'to each B.many'" in message


def test_a_unique_label_in_another_community_is_found_by_the_single_match():
    body = ('community A { objective: "o"\nrole worker { action x { actor: worker\n'
            'effect create duty to many\n} } }\n'
            'community B { objective: "o"\nrole many { instances: 2 } }\n')
    assert len(_of(_messages(body), "[effect-role-needs-each-one]")) == 1


def test_each_one_is_checked_for_an_effect_in_a_domain_roles_action():
    # a domain's role keeps its actions like a community's; the rule reaches them
    body = ('domain D { controlling_role role boss { action x { actor: boss\n'
            'effect create duty to member\neffect create duty to each member } }\n'
            'controlled_role role member { }\nann fills boss\nbo fills member }\n')
    assert _of(_messages(body), "[effect-role-needs-each-one]") == [
        "[effect-role-needs-each-one] Domain 'D': effect create duty to member: 'member' "
        "allows any number of occurrences; write 'to each member' or 'to one member'. The "
        "run time does not yet read either word; each means every occurrence gets one, and "
        "one means one of them, to be claimed. " + _END]


# ── Effects outside a role's action ──────────────────────────────────────────

_STEP = ('community A { objective: "o"\nrole dev { }\nprocess p { initiates: "i" '
         'terminates: "t"\nstep s { actor: dev\neffect create duty to %s } } }\n')
_COND = ('community A { objective: "o"\nrole dev { conditional_action c { actor: dev\n'
         'effect create duty to %s } } }\n')


@pytest.mark.parametrize("template", [_STEP, _COND], ids=["step", "conditional action"])
def test_a_qualified_role_in_a_step_or_conditional_action(template):
    # a correct qualifier: stored as the label, no message
    assert _messages(template % "A.dev") == []
    community = _element(_result(template % "A.dev", validate=False).model, "A")
    node = (community.roles[0].conditional_actions[0] if template is _COND
            else community.processes[0].steps[0])
    (eff,) = node.deontic_effects
    assert (eff.to_role, eff.to_community) == ("dev", "A")
    # a community that is not declared: the error
    assert _messages(template % "Z.dev") == [
        "[role-qualifier-unknown] Community 'A': effect create duty to Z.dev: "
        "no community, federation or domain named 'Z'. " + _END]


# ── 9. The engine sees the same strings ──────────────────────────────────────

_ENGINE = """
community A { objective: "o"
  ann fills giver
  role giver { action give { actor: giver
    effect create duty to %s } }
}
community B { objective: "o"
  bo fills taker
  role taker { }
}
authorization au { authority: ann to_role: %s grants_permit: pass }
"""


def _engine_variant(to, to_role):
    return _ENGINE % (to, to_role)


def test_the_stored_strings_equal_those_of_the_bare_form():
    bare = _result(_engine_variant("taker", "taker"), validate=False).model
    qualified = _result(_engine_variant("B.taker", "B.taker"), validate=False).model

    def strings(model):
        (eff,) = _element(model, "A").roles[0].actions[0].deontic_effects
        return (eff.operation, eff.from_role, eff.to_role,
                _element(model, "au").authorized_role)

    assert strings(qualified) == strings(bare) == ("create", None, "taker", "taker")


def test_one_engine_step_gives_the_same_result_for_the_qualified_form():
    from el_runtime import Runtime

    def run(to, to_role):
        result = _result(_engine_variant(to, to_role))
        assert result.errors == []
        runtime = Runtime.build_from_spec(result.model)
        record = runtime.advance("give", "ann", {})
        holders = sorted((t.token_name, t.holder) for t in runtime._state.tokens)
        return record.outcome, record.effects, holders

    bare = run("taker", "taker")
    assert bare[0] == "ok"
    assert run("B.taker", "B.taker") == bare
    assert ("duty", "bo") in bare[2]


# ── 10. The run time still compares labels ───────────────────────────────────

_SHARED_RUN = """
community A { objective: "o"
  ann fills dev
  role dev { }
}
community B { objective: "o"
  bo fills dev
  role dev { }
}
community C { objective: "o"
  cy fills giver
  role giver { action give { actor: giver
    effect create duty to B.dev } }
}
"""


def test_effect_create_to_a_shared_label_reaches_the_holders_in_both_communities():
    from el_runtime import Runtime

    result = _result(_SHARED_RUN)
    # why a used shared label is an error
    assert _of(_messages(_SHARED_RUN), "[role-label-shared-used]")

    runtime = Runtime.build_from_spec(result.model)
    record = runtime.advance("give", "cy", {})
    assert record.outcome == "ok", record.reason
    holders = sorted(t.holder for t in runtime._state.tokens if t.token_name == "duty")
    assert holders == ["ann", "bo"]


def test_a_shared_label_gives_the_other_communitys_role_actions_and_on_join_tokens():
    from el_runtime import Runtime

    body = """
burden joined { state: pending discharge_mode: eventual }
community A { objective: "o"
  ann fills dev
  role dev { }
}
community B { objective: "o"
  on_join dev transfer joined
  bo fills dev
  role dev { action only_b { actor: dev } }
}
"""
    result = _result(body)
    runtime = Runtime.build_from_spec(result.model)
    held = sorted((t.token_name, t.holder) for t in runtime._state.tokens if t.token_name == "joined")
    assert held == [("joined", "ann"), ("joined", "bo")]
    assert runtime.advance("only_b", "ann", {}).outcome == "ok"
