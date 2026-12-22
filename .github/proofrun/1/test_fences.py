"""Issue #1. These checks belong to the reviewer and run against both commits."""

from proofrun.criteria import _criteria


def test_shorter_marker():
    issue = "~~~~\n~~~\n## Acceptance criteria\n- Hidden\n~~~~\n## Acceptance criteria\n- Real"
    assert _criteria(issue) == (["Real"], [])


def test_trailing_text():
    issue = "~~~\n~~~example\n## Acceptance criteria\n- Hidden\n~~~\n## Acceptance criteria\n- Real"
    assert _criteria(issue) == (["Real"], [])


def test_longer_closer():
    issue = "~~~\n## Acceptance criteria\n- Hidden\n~~~~\n## Acceptance criteria\n- Real"
    assert _criteria(issue) == (["Real"], [])


def test_checked_item():
    assert _criteria("## Acceptance criteria\n- [x] Done") == (["Done"], [])
