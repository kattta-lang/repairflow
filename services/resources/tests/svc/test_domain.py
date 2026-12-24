"""M7: час усіх кандидатів, локальний графік, межі броней і повний дефіцит."""

from datetime import datetime, time, timedelta, timezone
from uuid import uuid4

import pytest

from app.domain import Candidate, quantities, slot_options, stock_shortage

START = datetime(2026, 12, 1, 6, tzinfo=timezone.utc)  # 08:00 Europe/Kyiv


def candidate(start=8, end=18, active=True, bookings=()):
    return Candidate(uuid4(), active, {2: (time(start), time(end))}, bookings)


def test_earliest_across_all_candidates_before_rank():
    first, second = candidate(start=10), candidate(start=8)
    options = slot_options([first, second], START, START + timedelta(hours=6), 120)
    assert options[0][2] == second.id and options[0][0] == START


def test_equal_time_uses_candidate_order():
    first, second = candidate(), candidate()
    options = slot_options([first, second], START, START + timedelta(hours=2), 120)
    assert [o[2] for o in options] == [first.id, second.id]


@pytest.mark.parametrize("busy_start,busy_end,expected", [(0, 2, 2), (2, 4, 0), (-2, 0, 0), (0.5, 1.5, 1.5)])
def test_overlap_and_adjacent_half_open_intervals(busy_start, busy_end, expected):
    master = candidate(bookings=((START + timedelta(hours=busy_start), START + timedelta(hours=busy_end)),))
    options = slot_options([master], START, START + timedelta(hours=6), 120)
    assert options[0][0] == START + timedelta(hours=expected)


@pytest.mark.parametrize("masters", [[], [candidate(active=False)], [candidate(start=17)], [Candidate(uuid4(), True, {})]])
def test_unavailable_candidates(masters):
    assert slot_options(masters, START, START + timedelta(hours=3), 120) == []


def test_search_is_limited_to_first_14_days_of_window():
    # Команда з вікном на роки не повинна перебирати його повністю.
    options = slot_options([candidate()], START, START + timedelta(days=3650), 120)
    assert {o[0].date().isoformat() for o in options} == {"2026-12-01", "2026-12-08"}


def test_grid_starts_at_window_not_clock_hour():
    start = START + timedelta(minutes=17)
    options = slot_options([candidate()], start, START + timedelta(hours=3), 120)
    assert [o[0].minute for o in options] == [17, 47]


def test_summer_timezone_and_weekday():
    start = datetime(2027, 7, 6, 5, tzinfo=timezone.utc)  # вівторок 08:00
    assert slot_options([candidate()], start, start + timedelta(hours=2), 120)[0][0] == start


def test_interval_crossing_midnight_cannot_fit_single_workday():
    master = Candidate(uuid4(), True, {2: (time(0), time(23, 59)), 3: (time(0), time(23, 59))})
    start = datetime(2026, 12, 1, 21, tzinfo=timezone.utc)
    assert slot_options([master], start, start + timedelta(hours=2), 120) == []


@pytest.mark.parametrize("duration", [0, -1])
def test_invalid_duration(duration):
    with pytest.raises(ValueError):
        slot_options([], START, START + timedelta(hours=2), duration)


def test_duplicate_items_are_aggregated_and_stock_not_mutated():
    one, two = uuid4(), uuid4()
    wanted = quantities([{"material_id": one, "quantity": 2}, {"material_id": one, "quantity": 3}, {"material_id": two, "quantity": 4}])
    stock = {one: (5, 1), two: (4, 2)}
    original = stock.copy()
    reason, missing = stock_shortage(wanted, stock)
    assert wanted[one] == 5 and reason == "insufficient_stock" and len(missing) == 2
    assert stock == original


@pytest.mark.parametrize("quantity", [-1, 0, True, 1.5])
def test_invalid_quantity(quantity):
    with pytest.raises(ValueError):
        quantities([{"material_id": uuid4(), "quantity": quantity}])


def test_unknown_material_and_exact_available():
    key = uuid4()
    assert stock_shortage({key: 2}, {key: (3, 1)}) == (None, [])
    assert stock_shortage({key: 2}, {}) == ("unknown_material", [{"material_id": str(key), "requested": 2, "available": 0}])


@pytest.mark.parametrize("passed, expected", [
    (timedelta(minutes=-5), START), (timedelta(minutes=10), START + timedelta(minutes=30)),
    (timedelta(minutes=30), START + timedelta(minutes=30))])
def test_slot_never_starts_in_the_past(passed, expected):
    options = slot_options([candidate()], START, START + timedelta(hours=6), 120, earliest=START + passed)
    assert options[0][0] == expected


def test_expired_window_has_no_slots():
    end = START + timedelta(hours=6)
    assert slot_options([candidate()], START, end, 120, earliest=end + timedelta(days=1)) == []
