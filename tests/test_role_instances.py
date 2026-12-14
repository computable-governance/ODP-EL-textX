"""
Role types: the `instances:` line of a role body, and the validator's role
counts. Static only: the engine, runtime and verifier do not read the line.

Errors:
  [instances-repeated-line]     two lines in one role;
  [instances-min-above-max]     minimum above maximum;
  [instances-zero-maximum]      0 or 0..0;
  [instances-too-many-fillers]  more distinct fillers than the maximum;
  [instances-duplicate-filler]  one filler named twice for one role;
  [role-name-duplicate]         two roles with one name in one element.
Warnings:
  [W-isa-not-read]              `isa` on a community or a role;
  [W-instances-not-modelled]    a community or federation role whose
                                maximum is above 1.
"""
import contextlib
import io
from pathlib import Path

import pytest

from el_parser import parse, parse_string

_REPO = Path(__file__).resolve().parent.parent

_TAGS = (
    "[instances-repeated-line]",
    "[instances-min-above-max]",
    "[instances-zero-maximum]",
    "[instances-too-many-fillers]",
    "[instances-duplicate-filler]",
    "[role-name-duplicate]",
    "[W-isa-not-read]",
    "[W-instances-not-modelled]",
)

_END = "(clause to be confirmed)"

_HEAD = """
enterprise specification RoleProbe
party a
party b
party c
party d
"""


def _quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


def _result(body, validate=True):
    result = _quiet(parse_string, _HEAD + body, validate=validate)
    assert result.model is not None, result.errors
    return result


def _community(body):
    return 'community C { objective: "o"\n%s\n}\n' % body


def _messages(body):
    """The role-type messages of a specification, errors then warnings."""
    result = _result(body)
    return [m for m in result.errors + result.warnings if m.startswith(_TAGS)]


def _of(messages, tag):
    return [m for m in messages if m.startswith(tag)]


def _bounds(body):
    """{role name: (min, max)} over every role of the specification."""
    found = {}
    for el in _result(body, validate=False).model.elements:
        for attr in ("roles", "controlling_roles", "controlled_roles"):
            for role in getattr(el, attr, []) or []:
                found[role.name] = (role.min_instances, role.max_instances)
    return found


# ── Parsing ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("line, bounds", [
    ("instances: 3", (3, 3)),
    ("instances: 10", (10, 10)),
    ("instances: 1..10", (1, 10)),
    ("instances: 0..1", (0, 1)),
    ("instances: 0..*", (0, None)),
    ("", (1, 1)),
])
def test_each_form_parses_to_its_bounds(line, bounds):
    assert _bounds(_community("role r { %s }" % line)) == {"r": bounds}


@pytest.mark.parametrize("items", [
    ("instances: 2", "holds p", "action x { actor: r }"),
    ("holds p", "instances: 2", "action x { actor: r }"),
    ("holds p", "action x { actor: r }", "instances: 2"),
])
def test_the_line_may_stand_anywhere_in_the_role_body(items):
    body = ('permit p { for_action: "x" state: active }\n'
            + _community("role r { %s }" % " ".join(items)))
    result = _result(body, validate=False)
    (role,) = [e for e in result.model.elements if type(e).__name__ == "Community"][0].roles
    assert (role.min_instances, role.max_instances) == (2, 2)
    assert [t.name for t in role.holds_tokens] == ["p"]
    assert [x.name for x in role.actions] == ["x"]


def test_instances_is_not_a_reserved_word():
    body = ("party instances\n"
            + _community("instances fills r\nrole r { }\nrole instances2 { }"))
    assert _bounds(body) == {"r": (1, 1), "instances2": (1, 1)}
    assert _bounds(_community("a fills instances\nrole instances { instances: 2 }")) == {
        "instances": (2, 2)}


# ── Bounds ───────────────────────────────────────────────────────────────────

def test_minimum_above_maximum():
    assert _messages(_community("role r { instances: 5..2 }")) == [
        "[instances-min-above-max] Community 'C': role 'r' has instances 5..2, with its "
        "minimum above its maximum. " + _END]
    # also where the maximum is 0: one fault, one message
    (only,) = _messages(_community("a fills r\nrole r { instances: 5..0 }"))
    assert only.startswith("[instances-min-above-max]")


def test_equal_minimum_and_maximum_is_accepted():
    assert _messages(_community("role r { instances: 1..1 }")) == []


@pytest.mark.parametrize("written", ["0", "0..0"])
def test_zero_maximum(written):
    # a filler of such a role adds no second message
    assert _messages(_community("a fills r\nrole r { instances: %s }" % written)) == [
        "[instances-zero-maximum] Community 'C': role 'r' has instances %s, which allows no "
        "occurrences; remove the role, or give a maximum above 0. %s" % (written, _END)]


def test_zero_minimum_with_a_maximum_is_accepted():
    assert _messages(_community("role r { instances: 0..1 }")) == []


def test_repeated_instances_line():
    # reported alone: nothing is measured against either line
    assert _messages(_community("a fills r\nb fills r\nrole r { instances: 1 instances: 5..2 }")) == [
        "[instances-repeated-line] Community 'C': role 'r' has more than one instances line; "
        "keep one. " + _END]
    (only,) = _messages(_community("role r { instances: 0 instances: 0 }"))
    assert only.startswith("[instances-repeated-line]")


def test_fewer_fillers_than_the_minimum_says_nothing():
    messages = _messages(_community("a fills r\nrole r { instances: 3..5 }\nrole empty { }"))
    assert _of(messages, "[instances-too-many-fillers]") == []
    assert [m.split("]")[0] for m in messages] == ["[W-instances-not-modelled"]


# ── Too many fillers ─────────────────────────────────────────────────────────

def test_exactly_the_maximum_is_accepted():
    messages = _messages(_community("a fills r\nb fills r\nrole r { instances: 2 }"))
    assert _of(messages, "[instances-too-many-fillers]") == []
    assert _messages(_community("a fills r\nrole r { }")) == []


def test_one_more_than_the_maximum():
    messages = _messages(_community("a fills r\nb fills r\nc fills r\nrole r { instances: 2 }"))
    assert _of(messages, "[instances-too-many-fillers]") == [
        "[instances-too-many-fillers] Community 'C': role 'r' is filled by 3 objects "
        "(a, b, c); its instances allow at most 2. " + _END]


def test_two_fillers_of_a_role_with_no_line():
    assert _messages(_community("a fills r\nb fills r\nrole r { }")) == [
        "[instances-too-many-fillers] Community 'C': role 'r' is filled by 2 objects (a, b); "
        "with no instances line it allows at most 1. " + _END]


def test_no_maximum_takes_any_number():
    messages = _messages(_community(
        "a fills r\nb fills r\nc fills r\nd fills r\nrole r { instances: 0..* }"))
    assert _of(messages, "[instances-too-many-fillers]") == []


def test_counting_is_per_role_declaration():
    body = (_community("a fills r\nrole r { }")
            + 'community C2 { objective: "o"\nb fills s\nrole s { } }\n')
    assert _messages(body) == []


@pytest.mark.parametrize("kind", ["community", "federation"])
def test_a_fill_naming_a_role_not_declared_there_gives_one_message(kind):
    body = (_community("a fills r\nrole r { }")
            + '%s Other { objective: "o"\nb fills r }\n' % kind)
    result = _result(body)
    (only,) = result.errors
    assert "%s 'Other': 'b fills r' names a role not declared in 'Other'" % kind.title() in only
    assert result.warnings == []


def test_a_domain_fill_naming_an_outside_role_is_still_counted():
    # nothing else reports such a line, so the count is its only message
    body = (_community("a fills r\nrole r { }")
            + "domain D { controlling_object: c controlled_object: d\nb fills r }\n")
    (only,) = _result(body).errors
    assert only.startswith("[instances-too-many-fillers] Community 'C': role 'r' is filled "
                           "by 2 objects (a, b)")


# ── Duplicate fill ───────────────────────────────────────────────────────────

def test_the_same_fills_line_twice():
    assert _messages(_community("a fills r\na fills r\nrole r { }")) == [
        "[instances-duplicate-filler] Community 'C': 'a' fills role 'r' more than once; one "
        "object fills at most one occurrence of a role. " + _END]


def test_a_duplicate_counts_once():
    messages = _messages(_community(
        "a fills r\na fills r\nb fills r\nrole r { instances: 2 }"))
    assert _of(messages, "[instances-too-many-fillers]") == []
    assert len(_of(messages, "[instances-duplicate-filler]")) == 1


_MEMBERS = """
community M1 { objective: "o" }
community M2 { objective: "o" }
community_object M1Obj { abstracts: M1 }
federation F {
    objective: "o"
    %s
    role seat { %s }
}
"""


def test_the_same_member_line_twice():
    line = "member: M1 represented_by M1Obj fills seat\n"
    assert _messages(_MEMBERS % (line + line, "")) == [
        "[instances-duplicate-filler] Federation 'F': 'M1Obj' fills role 'seat' more than once "
        "(member M1, member M1); one object fills at most one occurrence of a role. " + _END]


_DOMAIN = """
federation F1 { objective: "o" }
federation F2 { objective: "o" }
domain D {
    controlling_role role boss { %s }
    controlled_role role worker { %s }
    %s
}
"""


def test_two_via_lines_for_one_domain_role():
    body = _DOMAIN % ("", "", "a fills boss via F1\na fills boss via F2\nb fills worker")
    assert _messages(body) == [
        "[instances-duplicate-filler] Domain 'D': 'a' fills role 'boss' more than once "
        "(fills via F1, fills via F2); one object fills at most one occurrence of a role. "
        + _END]


# ── Member fills ─────────────────────────────────────────────────────────────

def test_member_fills_count_the_represented_by_object_or_the_community():
    members = ("member: M1 represented_by M1Obj fills seat\n"
               "member: M2 fills seat\n")
    assert _messages(_MEMBERS % (members, "")) == [
        "[instances-too-many-fillers] Federation 'F': role 'seat' is filled by 2 objects "
        "(M1Obj, M2); with no instances line it allows at most 1. " + _END]


def test_a_member_line_and_a_plain_fill_count_together():
    messages = _messages(_MEMBERS % ("a fills seat\nmember: M2 fills seat\n", ""))
    (only,) = messages
    assert only.startswith("[instances-too-many-fillers]") and "(a, M2)" in only


def test_a_member_line_without_fills_counts_for_nothing():
    members = "member: M1\nmember: M2 fills seat\n"
    assert _messages(_MEMBERS % (members, "")) == []


# ── Domain defaults ──────────────────────────────────────────────────────────

def test_domain_role_defaults():
    assert _bounds(_DOMAIN % ("", "", "")) == {"boss": (1, 1), "worker": (0, None)}
    assert _bounds(_DOMAIN % ("instances: 0..3", "instances: 1", "")) == {
        "boss": (0, 3), "worker": (1, 1)}


def test_two_controlled_fillers_by_default():
    body = _DOMAIN % ("", "", "a fills boss\nb fills worker\nc fills worker")
    assert _messages(body) == []


def test_two_controlling_fillers():
    body = _DOMAIN % ("", "", "a fills boss\nb fills boss\nc fills worker")
    assert _messages(body) == [
        "[instances-too-many-fillers] Domain 'D': role 'boss' is filled by 2 objects (a, b); "
        "with no instances line it allows at most 1. " + _END]


def test_two_controlled_fillers_where_the_role_says_one():
    body = _DOMAIN % ("", "instances: 1",
                      "a fills boss\nb fills worker via F1\nc fills worker")
    assert _messages(body) == [
        "[instances-too-many-fillers] Domain 'D': role 'worker' is filled by 2 objects "
        "(b via F1, c); its instances allow at most 1. " + _END]


def test_a_domain_role_is_not_warned_for_a_high_maximum():
    body = _DOMAIN % ("instances: 3", "instances: 0..*", "a fills boss\nb fills worker")
    assert _messages(body) == []


# ── Role names ───────────────────────────────────────────────────────────────

def test_two_roles_with_one_name_in_a_community():
    assert _messages(_community("role r { }\nrole r { }\nrole r { }")) == [
        "[role-name-duplicate] Community 'C' declares more than one role named 'r'; role names "
        "must be unique within a community. " + _END]


def test_two_roles_with_one_name_in_a_federation_and_a_domain():
    federation = 'federation F { objective: "o" role r { } role r { } }\n'
    domain = ("domain D { controlling_role role s { } controlled_role role s { }\n"
              "controlling_object: a controlled_object: b }\n")
    assert [m.split(" declares")[0] for m in _messages(federation + domain)] == [
        "[role-name-duplicate] Federation 'F'", "[role-name-duplicate] Domain 'D'"]


def test_one_name_in_two_communities_says_nothing():
    body = _community("role r { }") + 'community C2 { objective: "o" role r { } }\n'
    assert _messages(body) == []


# ── isa ──────────────────────────────────────────────────────────────────────

def test_isa_on_a_role_and_on_a_community():
    body = ('community Base { objective: "o" role s { } }\n'
            'community C isa Base { objective: "o" role r isa s { } }\n')
    assert _messages(body) == [
        "[W-isa-not-read] Community 'C' isa 'Base': isa carries nothing yet; nothing is "
        "inherited. " + _END,
        "[W-isa-not-read] Community 'C': role 'r' isa 's': isa carries nothing yet; nothing is "
        "inherited. " + _END]


def test_isa_on_an_enterprise_object_says_nothing():
    assert _messages("party e isa a\n" + _community("role r { }")) == []


# ── The maximum above 1 warning ──────────────────────────────────────────────

@pytest.mark.parametrize("written, allowed", [
    ("2", "up to 2"), ("1..10", "up to 10"), ("0..*", "any number of")])
def test_a_maximum_above_one_is_warned(written, allowed):
    result = _result(_community("role r { instances: %s }" % written))
    assert result.errors == []
    assert _of(result.warnings, "[W-instances-not-modelled]") == [
        "[W-instances-not-modelled] Community 'C': role 'r' allows %s occurrences; the run "
        "time and verifier treat it as one role until occurrences are supported. %s"
        % (allowed, _END)]


@pytest.mark.parametrize("written", ["1", "0..1"])
def test_a_maximum_of_one_is_not_warned(written):
    assert _messages(_community("role r { instances: %s }" % written)) == []


def test_a_federation_role_is_warned_too():
    (only,) = _messages('federation F { objective: "o" role r { instances: 2 } }\n')
    assert only.startswith("[W-instances-not-modelled] Federation 'F': role 'r'")


# ── Nothing changes without the line ─────────────────────────────────────────

def test_a_spec_with_one_filler_per_role_gets_no_new_message():
    body = (_community("a fills r\nb fills s\nrole r { }\nrole s { }")
            + _MEMBERS % ("member: M1 represented_by M1Obj fills seat\n", "")
            + "domain D { controlling_role role boss { } controlled_role role worker { }\n"
              "c fills boss\nd fills worker }\n")
    result = _result(body)
    assert result.errors == []
    assert result.warnings == []


def test_the_tracked_probe_with_a_controlled_role_gives_the_same_messages():
    result = _quiet(parse, _REPO / "scenarios" / "vendor" / "ai_vendor_probe.el", validate=True)
    # today it has none: its controlled role takes any number of fillers
    assert result.errors == []
    assert result.warnings == []


# ── The run time does not read the line ──────────────────────────────────────

_FILL_ACT = """
enterprise specification FillProbe
permit awardPermit { state: active }
party Buyer { holds awardPermit }
party SupplierA
party SupplierB
community C {
    objective: "probe"
    Buyer fills buyerRole
    SupplierA fills contractorRole
    role buyerRole {
        action award {
            actor: buyerRole
            requires_permit awardPermit
            effect fill contractorRole with SupplierB
        }
    }
    role contractorRole { instances: %s }
}
"""


@pytest.mark.parametrize("written", ["3", "0..*"])
def test_effect_fill_is_refused_where_the_line_allows_several_fillers(written):
    from el_runtime import Runtime

    result = _quiet(parse_string, _FILL_ACT % written, validate=True)
    assert result.model is not None, result.errors
    # the specification is valid, and the validator says the line is not modelled
    assert result.errors == []
    assert [w for w in result.warnings if w.startswith("[W-instances-not-modelled]")]

    runtime = Runtime.build_from_spec(result.model)
    before = runtime.current_state()
    record = runtime.advance("award", "Buyer")
    assert record.outcome == "blocked"
    assert "role 'contractorRole' is already filled by 'SupplierA'" in record.reason
    after = runtime.current_state()
    assert after.tick == before.tick
    assert [a.actor_name for a in after.actors if a.role_name == "contractorRole"] == ["SupplierA"]
