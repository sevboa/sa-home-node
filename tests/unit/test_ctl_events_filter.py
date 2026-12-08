from __future__ import annotations

import pytest


@pytest.mark.parametrize(
    ("payload", "event_type", "session", "level", "expected"),
    [
        ({"event": "service_start", "data": {}}, None, None, None, True),
        ({"event": "service_start", "data": {}}, "service_start", None, None, True),
        ({"event": "service_start", "data": {}}, "service_stop", None, None, False),
        ({"event": "service_start", "data": {"session": "abc"}}, None, "abc", None, True),
        ({"event": "service_start", "data": {"session": "abc"}}, None, "xyz", None, False),
        ({"event": "service_start", "data": {"level": "low"}}, None, None, "low", True),
        ({"event": "service_start", "data": {"level": "high"}}, None, None, "high", True),
        ({"event": "service_start", "data": {}}, None, None, "high", True),
        ({"event": "service_start", "data": {}}, None, None, "low", False),
        ({"event": "service_start", "data": {"level": "low"}}, None, None, "high", True),
        ({"event": "service_start", "data": {"level": "low"}}, "service_start", None, None, True),
        ({"event": "service_start", "data": {"level": "low"}}, "service_stop", None, None, False),
        ({"event": "service_start", "data": {"session": "s1", "level": "low"}}, None, "s1", "low", True),
        ({"event": "service_start", "data": {"session": "s1", "level": "low"}}, None, "s1", "high", True),
        ({"event": "service_start", "data": {"session": "s1", "level": "low"}}, "service_start", "s1", "low", True),
    ],
)
def test_event_matches(payload, event_type, session, level, expected):
    from sa_home_node.ctl.cli import event_matches
    assert event_matches(payload, event_type=event_type, session=session, level=level) == expected


@pytest.mark.parametrize(
    ("argv", "expected_type", "expected_session", "expected_level"),
    [
        (["events"], None, None, None),
        (["events", "--type", "service_start"], "service_start", None, None),
        (["events", "--session", "abc"], None, "abc", None),
        (["events", "--level", "low"], None, None, "low"),
        (["events", "--level", "high"], None, None, "high"),
        (["events", "--type", "t", "--session", "s", "--level", "high"], "t", "s", "high"),
    ],
)
def test_events_parser(argv, expected_type, expected_session, expected_level):
    from sa_home_node.ctl.cli import build_parser
    parser = build_parser("nodectl")
    args = parser.parse_args(argv)
    assert args.command == "events"
    assert args.type == expected_type
    assert args.session == expected_session
    assert args.level == expected_level
