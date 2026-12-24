"""A6: чисті правила статусів, повтори та різний порядок подій без БД."""

import json
from dataclasses import FrozenInstanceError, asdict
from itertools import permutations

import pytest

from app.status import (
    FAILURE_REASONS,
    Event,
    RequestState,
    Status,
    TransitionNotAllowed,
    apply_event,
    cancel_request,
    close_request,
    create_request,
)

ROLES = ("client", "master", "dispatcher")


def state_at(status, *, attempt=2):
    return RequestState(status=status, attempt=attempt, order_received=status != Status.NEW)


def deliver(state, event, *, attempt=2, failure_reason="no_candidates"):
    return apply_event(
        state, event, attempt=attempt,
        failure_reason=failure_reason if event == Event.FAILED else None,
    )


def assert_ignored(result, original):
    assert result.ignored and result.reason == "ignored"
    assert result.state is original
    assert not result.clear_assignment and not result.copy_assignment


def test_client_creates_initial_new_request():
    result = create_request(role="client")
    assert result.state == RequestState()
    assert result.reason == "created" and not result.ignored
    assert not result.clear_assignment and not result.copy_assignment


@pytest.mark.parametrize("role", ["master", "dispatcher", "unknown", ""])
def test_other_roles_cannot_create_request(role):
    with pytest.raises(TransitionNotAllowed):
        create_request(role=role)


@pytest.mark.parametrize("status", list(Status))
@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("is_owner", [False, True])
def test_cancel_all_status_role_and_ownership_combinations(status, role, is_owner):
    state = state_at(status)
    allowed = (
        role == "dispatcher" and status in {Status.NEW, Status.ASSIGNED, Status.IN_PROGRESS}
        or role == "client" and is_owner and status in {Status.NEW, Status.ASSIGNED}
    )
    if not allowed:
        with pytest.raises(TransitionNotAllowed):
            cancel_request(state, role=role, is_owner=is_owner)
        return
    result = cancel_request(state, role=role, is_owner=is_owner)
    assert result.state.status == Status.CANCELLED and result.reason == "cancelled"
    assert result.state.attempt == state.attempt
    assert result.state.order_received == state.order_received
    assert state.status == status


@pytest.mark.parametrize("status", list(Status))
@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("is_assigned_master", [False, True])
def test_close_all_status_role_and_assignment_combinations(status, role, is_assigned_master):
    state = state_at(status)
    if status != Status.IN_PROGRESS or role != "master" or not is_assigned_master:
        with pytest.raises(TransitionNotAllowed):
            close_request(state, role=role, is_assigned_master=is_assigned_master)
        return
    result = close_request(state, role=role, is_assigned_master=True)
    assert result.state.status == Status.CLOSED and result.reason == "closed"
    assert result.state.attempt == state.attempt
    assert state.status == Status.IN_PROGRESS


# Явна матриця поточної спроби: None означає ігнорування без зміни заявки.
SAME_ATTEMPT = {
    Status.NEW: (Status.ASSIGNED, Status.IN_PROGRESS, Status.NEW, Status.NEW, Status.NEW),
    Status.ASSIGNED: (None, Status.IN_PROGRESS, Status.NEW, Status.NEW, Status.NEW),
    Status.IN_PROGRESS: (None, None, None, None, None),
    Status.CLOSED: (None, None, None, None, None),
    Status.CANCELLED: (None, None, None, None, None),
}
EVENT_REASONS = ("order_issued", "accepted", "rejected", "expired", "escalated")


@pytest.mark.parametrize(("status", "event", "expected", "reason"), [
    (status, event, expected, reason)
    for status, outcomes in SAME_ATTEMPT.items()
    for event, expected, reason in zip(Event, outcomes, EVENT_REASONS)
])
def test_event_matrix_for_current_attempt(status, event, expected, reason):
    state = state_at(status)
    result = deliver(state, event)
    if expected is None:
        assert_ignored(result, state)
        return
    assert result.state.status == expected
    assert result.state.attempt == 2 and result.reason == reason
    assert not result.ignored
    if event in {Event.REJECTED, Event.EXPIRED}:
        assert result.state.attempt_finished and result.clear_assignment
        assert not result.state.order_received
    elif event == Event.ORDER_ISSUED:
        assert result.copy_assignment and result.state.order_received
    elif event == Event.FAILED:
        assert result.state.escalated and result.state.escalation_reason == "no_candidates"


@pytest.mark.parametrize("status", list(Status))
@pytest.mark.parametrize("event", list(Event))
def test_older_attempt_never_changes_any_state(status, event):
    state = state_at(status, attempt=2)
    assert_ignored(deliver(state, event, attempt=1), state)


@pytest.mark.parametrize("status", [Status.CLOSED, Status.CANCELLED])
@pytest.mark.parametrize("event", list(Event))
@pytest.mark.parametrize("attempt", [2, 3, 100])
def test_terminal_states_ignore_current_and_future_attempts(status, event, attempt):
    state = state_at(status)
    assert_ignored(deliver(state, event, attempt=attempt), state)


@pytest.mark.parametrize("status", [Status.NEW, Status.ASSIGNED, Status.IN_PROGRESS])
@pytest.mark.parametrize(("event", "expected"), [
    (Event.ORDER_ISSUED, Status.ASSIGNED), (Event.ACCEPTED, Status.IN_PROGRESS),
    (Event.REJECTED, Status.NEW), (Event.EXPIRED, Status.NEW), (Event.FAILED, Status.NEW),
])
def test_newer_attempt_resets_previous_assignment_state(status, event, expected):
    state = state_at(status, attempt=2)
    result = deliver(state, event, attempt=3)
    assert result.state.status == expected and result.state.attempt == 3
    assert result.clear_assignment and not result.ignored
    assert result.state.attempt_finished == (event in {Event.REJECTED, Event.EXPIRED, Event.FAILED})
    assert result.state.order_received == (event == Event.ORDER_ISSUED)
    assert result.state.escalated == (event == Event.FAILED)


@pytest.mark.parametrize("event", list(Event))
def test_repeated_event_is_idempotent(event):
    first = deliver(RequestState(), event, attempt=1)
    repeated = deliver(first.state, event, attempt=1)
    assert_ignored(repeated, first.state)


@pytest.mark.parametrize("sequence", list(permutations([Event.ORDER_ISSUED, Event.ACCEPTED])))
def test_issue_and_accept_in_either_order_finish_in_progress(sequence):
    state = RequestState()
    for event in sequence:
        state = deliver(state, event, attempt=1).state
    assert state == RequestState(status=Status.IN_PROGRESS, attempt=1, order_received=True)


def test_late_order_after_acceptance_only_requests_copying_assignment_data_once():
    accepted = deliver(RequestState(), Event.ACCEPTED, attempt=1)
    assert accepted.state.status == Status.IN_PROGRESS
    assert not accepted.state.order_received and not accepted.copy_assignment
    order = deliver(accepted.state, Event.ORDER_ISSUED, attempt=1)
    assert order.state.status == Status.IN_PROGRESS
    assert order.copy_assignment and not order.clear_assignment
    assert order.reason == "order_issued" and order.state.order_received
    assert_ignored(deliver(order.state, Event.ORDER_ISSUED, attempt=1), order.state)


@pytest.mark.parametrize("ending", [Event.REJECTED, Event.EXPIRED])
@pytest.mark.parametrize("issue_first", [False, True])
def test_rejection_and_expiry_finish_attempt_even_before_order(ending, issue_first):
    state = RequestState()
    if issue_first:
        state = deliver(state, Event.ORDER_ISSUED, attempt=1).state
    ended = deliver(state, ending, attempt=1)
    assert ended.state == RequestState(attempt=1, attempt_finished=True)
    assert ended.clear_assignment
    for event in (Event.ORDER_ISSUED, Event.ACCEPTED, Event.REJECTED, Event.EXPIRED):
        assert_ignored(deliver(ended.state, event, attempt=1), ended.state)


@pytest.mark.parametrize("ending", [Event.REJECTED, Event.EXPIRED])
@pytest.mark.parametrize("sequence", list(permutations(["order", "accept", "end"])))
def test_all_orders_of_issue_acceptance_and_attempt_ending(ending, sequence):
    events = {"order": Event.ORDER_ISSUED, "accept": Event.ACCEPTED, "end": ending}
    state = RequestState()
    for step in sequence:
        state = deliver(state, events[step], attempt=1).state
    if sequence.index("accept") < sequence.index("end"):
        # Уже прийнята робота не відкочується пізньою відмовою.
        assert state == RequestState(status=Status.IN_PROGRESS, attempt=1, order_received=True)
    else:
        # Завершена до прийняття спроба не відновлюється ні нарядом, ні accepted.
        assert state == RequestState(attempt=1, attempt_finished=True)
    for event in events.values():
        assert_ignored(deliver(state, event, attempt=1), state)


@pytest.mark.parametrize("ending", [Event.REJECTED, Event.EXPIRED])
@pytest.mark.parametrize("next_event", [Event.ORDER_ISSUED, Event.ACCEPTED])
def test_new_attempt_can_start_after_finished_attempt(ending, next_event):
    ended = deliver(RequestState(), ending, attempt=2).state
    fresh = deliver(ended, next_event, attempt=3)
    expected = Status.ASSIGNED if next_event == Event.ORDER_ISSUED else Status.IN_PROGRESS
    assert fresh.state.status == expected and fresh.state.attempt == 3
    assert not fresh.state.attempt_finished and fresh.clear_assignment
    assert_ignored(deliver(fresh.state, ending, attempt=2), fresh.state)


@pytest.mark.parametrize("ending", [Event.REJECTED, Event.EXPIRED])
def test_late_rejection_of_accepted_attempt_does_not_block_later_order(ending):
    state = deliver(RequestState(), Event.ACCEPTED, attempt=1).state
    assert_ignored(deliver(state, ending, attempt=1), state)
    enriched = deliver(state, Event.ORDER_ISSUED, attempt=1)
    assert enriched.copy_assignment and enriched.state.status == Status.IN_PROGRESS
    assert not enriched.state.attempt_finished


@pytest.mark.parametrize("failure_reason", sorted(FAILURE_REASONS))
def test_failure_escalates_new_request_for_each_contract_reason(failure_reason):
    # У контракті це attempts: перетворення назви виконає майбутній обробник A3.
    payload = {"attempts": 2, "reason": failure_reason}
    result = apply_event(
        RequestState(), Event.FAILED, attempt=payload["attempts"], failure_reason=payload["reason"]
    )
    assert result.state == RequestState(attempt=2, attempt_finished=True, escalated=True, escalation_reason=failure_reason)
    assert result.reason == "escalated" and result.clear_assignment


@pytest.mark.parametrize("ending", [Event.REJECTED, Event.EXPIRED])
@pytest.mark.parametrize("sequence", list(permutations(["order", "end", "failed"])))
def test_final_failure_wins_in_any_delivery_order(ending, sequence):
    events = {"order": Event.ORDER_ISSUED, "end": ending, "failed": Event.FAILED}
    state = RequestState()
    for step in sequence:
        state = deliver(state, events[step], attempt=1).state
    assert state == RequestState(attempt=1, attempt_finished=True, escalated=True, escalation_reason="no_candidates")


def test_failure_with_zero_attempts_is_representable():
    result = deliver(RequestState(), Event.FAILED, attempt=0)
    assert result.state.attempt == 0 and result.state.escalated


@pytest.mark.parametrize("ending", [Event.REJECTED, Event.EXPIRED])
def test_escalation_after_attempt_ending_does_not_reopen_it(ending):
    ended = deliver(RequestState(), ending, attempt=1).state
    failed = deliver(ended, Event.FAILED, attempt=1, failure_reason="attempts_exhausted")
    assert failed.state.status == Status.NEW and failed.state.attempt_finished
    assert failed.state.escalated and failed.state.escalation_reason == "attempts_exhausted"
    assert_ignored(deliver(failed.state, Event.ORDER_ISSUED, attempt=1), failed.state)
    assert_ignored(deliver(failed.state, Event.ACCEPTED, attempt=1), failed.state)
    assert_ignored(deliver(failed.state, Event.FAILED, attempt=1, failure_reason="attempts_exhausted"), failed.state)


@pytest.mark.parametrize("event", [Event.ORDER_ISSUED, Event.ACCEPTED])
def test_new_attempt_clears_previous_escalation(event):
    failed = deliver(RequestState(), Event.FAILED, attempt=1).state
    fresh = deliver(failed, event, attempt=2)
    assert not fresh.state.escalated and fresh.state.escalation_reason is None
    assert fresh.state.attempt == 2 and fresh.clear_assignment


def test_finished_attempt_survives_snapshot_serialization():
    state = deliver(RequestState(), Event.REJECTED, attempt=1).state
    restored = RequestState(**json.loads(json.dumps(asdict(state))))
    assert restored == state and restored.attempt_finished
    assert_ignored(deliver(restored, Event.ORDER_ISSUED, attempt=1), restored)
    assert_ignored(deliver(restored, Event.ACCEPTED, attempt=1), restored)


def test_model_is_deterministic_and_does_not_mutate_its_input():
    state = RequestState()
    assert deliver(state, Event.ORDER_ISSUED, attempt=1) == deliver(state, Event.ORDER_ISSUED, attempt=1)
    assert state == RequestState()
    with pytest.raises(FrozenInstanceError):
        state.attempt_finished = True


@pytest.mark.parametrize("attempt", [-1, True, "1", 1.5, None])
def test_invalid_state_attempt_is_rejected(attempt):
    with pytest.raises(ValueError):
        RequestState(attempt=attempt)


@pytest.mark.parametrize("event", list(Event))
@pytest.mark.parametrize("attempt", [-1, True, "1", None])
def test_invalid_event_attempt_is_rejected(event, attempt):
    with pytest.raises(ValueError):
        deliver(RequestState(), event, attempt=attempt)


@pytest.mark.parametrize("event", [Event.ORDER_ISSUED, Event.ACCEPTED, Event.REJECTED, Event.EXPIRED])
def test_assignment_events_require_positive_attempt(event):
    with pytest.raises(ValueError):
        deliver(RequestState(), event, attempt=0)


@pytest.mark.parametrize("failure_reason", [None, "unknown", ""])
def test_failure_requires_known_reason(failure_reason):
    with pytest.raises(ValueError):
        apply_event(RequestState(), Event.FAILED, attempt=1, failure_reason=failure_reason)


def test_unknown_status_and_event_are_rejected_without_new_transitions():
    with pytest.raises(ValueError):
        RequestState(status="pending")
    with pytest.raises(ValueError):
        apply_event(RequestState(), "request.reopened", attempt=1)


@pytest.mark.parametrize(("escalated", "reason"), [(True, None), (False, "no_candidates"), (True, "unknown")])
def test_invalid_escalation_snapshot_is_rejected(escalated, reason):
    with pytest.raises(ValueError):
        RequestState(escalated=escalated, escalation_reason=reason)
