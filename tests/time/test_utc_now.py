from datetime import UTC, datetime


def test_utc_now_returns_timezone_aware_utc():
    from sa_home_node.time import utc_now

    now = utc_now()

    assert isinstance(now, datetime)
    assert now.tzinfo is not None
    assert now.tzinfo == UTC


def test_utc_now_matches_datetime_now_utc():
    from sa_home_node.time import utc_now

    before = datetime.now(UTC)
    now = utc_now()
    after = datetime.now(UTC)

    assert before <= now <= after


def test_utc_now_is_not_naive():
    from sa_home_node.time import utc_now

    now = utc_now()

    assert now.tzinfo is not None
    assert now.utcoffset() is not None
