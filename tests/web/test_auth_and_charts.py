from datetime import date, timedelta

from web.auth import (
    clear_failures,
    hash_password,
    password_problem,
    record_failure,
    safe_next,
    throttled,
    verify_password,
)
from web.charts import activity_chart
from web.queries import Day, _family


def test_password_hashing() -> None:
    stored = hash_password("correct horse battery")
    assert stored.startswith("scrypt$")
    assert verify_password("correct horse battery", stored)
    assert not verify_password("wrong password!", stored)
    assert not verify_password("anything", "not-a-hash")
    assert hash_password("same") != hash_password("same")  # salted


def test_password_rules() -> None:
    assert password_problem("short") is not None
    assert password_problem("long enough 1", "different 12") is not None
    assert password_problem("long enough 1", "long enough 1") is None


def test_safe_next_blocks_other_sites() -> None:
    assert safe_next("/faturas/3?fila=1") == "/faturas/3?fila=1"
    assert safe_next("https://evil.example") == "/painel"
    assert safe_next("//evil.example") == "/painel"
    assert safe_next(None) == "/painel"


def test_sign_in_throttling() -> None:
    key = "throttle-test@example.pt"
    clear_failures(key)
    for _ in range(4):
        record_failure(key)
    assert not throttled(key)
    record_failure(key)
    assert throttled(key)
    clear_failures(key)
    assert not throttled(key)


def test_check_families() -> None:
    assert _family("arith.line_amount[3]") == "arith.line_amount"
    assert _family("qr.vat_rate.PT.normal") == "qr.vat_rate"
    assert _family("cross.atcud") == "cross.atcud"


def _days(values: list[tuple[int, int, int]]) -> list[Day]:
    start = date(2026, 11, 1)
    return [
        Day(start + timedelta(days=i), automatic=a, reviewed=r, waiting=w, other=0)
        for i, (a, r, w) in enumerate(values)
    ]


def test_activity_chart_geometry() -> None:
    chart = activity_chart(_days([(0, 0, 0), (3, 1, 2), (7, 0, 0)]))
    assert not chart.empty
    assert [t.value for t in chart.ticks] == [0, 2, 4, 6, 8]
    empty_day, mixed, tall = chart.columns
    assert empty_day.segments == []
    assert [s.key for s in mixed.segments] == ["automatic", "reviewed", "waiting"]
    # only the top segment of a stack gets the rounded end
    assert "Q" in mixed.segments[-1].path
    assert "Q" not in mixed.segments[0].path
    assert tall.segments[0].key == "automatic"


def test_activity_chart_labels_do_not_collide() -> None:
    chart = activity_chart(_days([(1, 0, 0)] * 30))
    labelled = [i for i, c in enumerate(chart.columns) if c.label]
    assert labelled == [0, 7, 14, 21, 29]  # day 28 would touch the last label
    assert chart.columns[29].label == "30/11"


def test_activity_chart_empty() -> None:
    assert activity_chart(_days([(0, 0, 0)] * 30)).empty
