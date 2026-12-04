"""
[W-embargo-deadline].

An embargo's `deadline` is recorded and not enforced. The validator says so and
nothing else changes: the prohibition is still in force after that time is up.
"""
import pytest

from el_parser import parse_string
from el_runtime import Runtime


_SPEC = """
enterprise specification EmbargoDeadlineProbe

policy QuietPeriod : duration { initial_value: 90 days }

party Worker {
    HOLDS
}

community ProbeCommunity
    description: "One action inhibited by an embargo"
    {
        objective: "Exercise an embargo's deadline"

        Worker fills workerRole

        role workerRole
            description: "Performs the inhibited action"
            {
                ROLE_TOKEN
                action useData {
                    actor: workerRole
                    INHIBITION
                }
            }
    }

TOP_TOKEN
"""

_NINETY_DAYS_IN_TICKS = 90 * 24 * 60


def _token(kind, deadline=""):
    return f"""{kind} dataToken {{
    for_action: "useData"
    state: active
    {deadline}
}}"""


def _parse(top="", role="", holds=True, inhibited=True):
    text = (_SPEC
            .replace("HOLDS", "holds dataToken" if top and holds else "")
            .replace("INHIBITION",
                     "inhibited_by_embargo dataToken" if top and inhibited else "")
            .replace("ROLE_TOKEN", role)
            .replace("TOP_TOKEN", top))
    result = parse_string(text, validate=True)
    assert result.ok, result.errors
    return result


def _embargo_warnings(result):
    return [w for w in result.warnings if w.startswith("[W-embargo-deadline]")]


def _expected(deadline):
    return [
        f"[W-embargo-deadline] Embargo 'dataToken' has deadline '{deadline}': "
        "the deadline is recorded and not enforced, so the prohibition is not "
        "lifted when that time is up. (clause to be confirmed)"
    ]


@pytest.mark.parametrize("written, shown", [
    ('deadline: "90 days"', "90 days"),
    ('deadline: "by 2026-11-30"', "by 2026-11-30"),
    ("deadline: QuietPeriod", "QuietPeriod"),
], ids=["duration", "date", "policy-name"])
def test_a_top_level_embargo_with_a_deadline_warns(written, shown):
    result = _parse(top=_token("embargo", written))
    assert _embargo_warnings(result) == _expected(shown)


@pytest.mark.parametrize("written, shown", [
    ('deadline: "90 days"', "90 days"),
    ("deadline: QuietPeriod", "QuietPeriod"),
], ids=["duration", "policy-name"])
def test_a_role_scoped_embargo_with_a_deadline_warns(written, shown):
    result = _parse(role=_token("embargo", written))
    assert _embargo_warnings(result) == _expected(shown)


def test_an_embargo_without_a_deadline_is_silent():
    assert _embargo_warnings(_parse(top=_token("embargo"))) == []
    assert _embargo_warnings(_parse(role=_token("embargo"))) == []


@pytest.mark.parametrize("kind", ["permit", "burden"])
def test_a_permit_or_burden_with_a_deadline_is_silent(kind):
    token = _token(kind, 'deadline: "90 days"')
    assert _embargo_warnings(_parse(top=token, inhibited=False)) == []
    assert _embargo_warnings(_parse(role=token)) == []


def test_a_timed_embargo_is_still_active_after_the_deadline_has_passed():
    result = _parse(top=_token("embargo", 'deadline: "90 days"'))
    # The embargo reaches Worker through `party Worker { holds dataToken }` in the spec text.
    rt = Runtime.build_from_spec(result.model)
    rt.advance_clock(_NINETY_DAYS_IN_TICKS * 10)
    rt.check_live_violations()
    assert [t.state for t in rt.current_state().tokens if t.token_name == "dataToken"] == ["active"]
    assert rt.advance("useData", "Worker").outcome == "blocked"
