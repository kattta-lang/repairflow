"""Чиста статусна модель A6: без БД, HTTP, годинника й надсилання подій.

Результат описує стан та ефекти для майбутніх обробників A3: очистити
попереднє призначення або скопіювати дані order.issued. Самих даних
майстра й слота цей модуль не читає і не змінює.
"""

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Literal


class Status(StrEnum):
    NEW = "new"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class Event(StrEnum):
    ORDER_ISSUED = "order.issued"
    ACCEPTED = "assignment.accepted"
    REJECTED = "assignment.rejected"
    EXPIRED = "assignment.expired"
    FAILED = "assignment.failed"


FAILURE_REASONS = frozenset({
    "no_candidates", "no_free_slot", "attempts_exhausted", "insufficient_stock", "unknown_material",
})
TERMINAL = frozenset({Status.CLOSED, Status.CANCELLED})
HistoryReason = Literal["created", "order_issued", "accepted", "rejected", "expired", "escalated", "closed", "cancelled", "ignored"]


def _check_attempt(attempt: int, minimum: int) -> None:
    if type(attempt) is not int or attempt < minimum:
        raise ValueError(f"Номер спроби має бути цілим числом не меншим за {minimum}")


@dataclass(frozen=True)
class RequestState:
    status: Status = Status.NEW
    attempt: int = 0
    # Ознака належить поточному attempt і зберігається після повернення в new.
    attempt_finished: bool = False
    # Дозволяє один раз доповнити картку, коли accepted випередив order.issued.
    order_received: bool = False
    escalated: bool = False
    escalation_reason: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "status", Status(self.status))
        _check_attempt(self.attempt, 0)
        if self.escalation_reason is not None and self.escalation_reason not in FAILURE_REASONS:
            raise ValueError("Невідома причина ескалації")
        if self.escalated != (self.escalation_reason is not None):
            raise ValueError("Ескалація повинна мати причину, відсутність ескалації — не повинна")


@dataclass(frozen=True)
class Transition:
    state: RequestState
    reason: HistoryReason
    clear_assignment: bool = False
    copy_assignment: bool = False

    @property
    def ignored(self) -> bool:
        return self.reason == "ignored"


class TransitionNotAllowed(ValueError):
    """Дія користувача не дозволена для цього статусу або виконавця."""


def _ignored(state: RequestState) -> Transition:
    return Transition(state, "ignored")


def _result(
    previous: RequestState,
    state: RequestState,
    reason: HistoryReason,
    *,
    clear_assignment: bool = False,
    copy_assignment: bool = False,
) -> Transition:
    if state == previous:
        return _ignored(previous)
    return Transition(state, reason, clear_assignment, copy_assignment)


def create_request(*, role: str) -> Transition:
    """Створити початковий стан; збереження заявки належить майбутній A2."""
    if role != "client":
        raise TransitionNotAllowed("Створювати заявку може лише клієнт")
    return Transition(RequestState(), "created")


def cancel_request(state: RequestState, *, role: str, is_owner: bool = False) -> Transition:
    """Чисте правило скасування; перевірку власника за ID виконає код A4."""
    allowed = (
        role == "dispatcher" and state.status not in TERMINAL
        or role == "client" and is_owner and state.status in {Status.NEW, Status.ASSIGNED}
    )
    if not allowed:
        raise TransitionNotAllowed("Скасування заявки не дозволено")
    return Transition(replace(state, status=Status.CANCELLED), "cancelled")


def close_request(state: RequestState, *, role: str, is_assigned_master: bool = False) -> Transition:
    """Закрити може лише майстер цієї заявки зі статусом in_progress."""
    if role != "master" or not is_assigned_master or state.status != Status.IN_PROGRESS:
        raise TransitionNotAllowed("Закрити роботу може лише призначений майстер заявки в роботі")
    return Transition(replace(state, status=Status.CLOSED), "closed")


def apply_event(
    state: RequestState,
    event: Event | str,
    *,
    attempt: int,
    failure_reason: str | None = None,
) -> Transition:
    """Застосувати подію Призначення без побічних ефектів.

    Для assignment.failed аргумент attempt — значення поля attempts
    з контракту; назви полів повідомлень цей модуль не змінює.
    Дублікати за message_id відкидає каркас, повтор застосованого переходу
    тут також не змінює стан. reason='ignored' дозволяє A3 записати аудит.
    """
    event = Event(event)
    _check_attempt(attempt, 0 if event == Event.FAILED else 1)
    if event == Event.FAILED and failure_reason not in FAILURE_REASONS:
        raise ValueError("Для assignment.failed потрібна причина з контракту")

    if state.status in TERMINAL or attempt < state.attempt:
        return _ignored(state)

    newer = attempt > state.attempt
    # Новіша спроба не успадковує завершеність, копію наряду чи ескалацію старої.
    current = RequestState(attempt=attempt) if newer else state
    if current.escalated or (current.attempt_finished and event != Event.FAILED):
        return _ignored(state)

    if event == Event.ORDER_ISSUED:
        if current.order_received:
            return _ignored(state)
        # Раніше отримане accepted має пріоритет: статус назад не рухається.
        status = Status.IN_PROGRESS if current.status == Status.IN_PROGRESS else Status.ASSIGNED
        updated = replace(current, status=status, order_received=True, escalated=False, escalation_reason=None)
        return _result(state, updated, "order_issued", clear_assignment=newer, copy_assignment=True)

    if event == Event.ACCEPTED:
        if current.status == Status.IN_PROGRESS:
            return _ignored(state)
        updated = replace(current, status=Status.IN_PROGRESS, escalated=False, escalation_reason=None)
        return _result(state, updated, "accepted", clear_assignment=newer)

    if event in {Event.REJECTED, Event.EXPIRED}:
        # Пізня відмова поточної спроби не скасовує вже прийняту роботу.
        if current.status == Status.IN_PROGRESS:
            return _ignored(state)
        updated = replace(current, status=Status.NEW, attempt_finished=True, order_received=False)
        reason = "rejected" if event == Event.REJECTED else "expired"
        return _result(state, updated, reason, clear_assignment=True)

    # Ескалація завершує спробу, навіть якщо випередила rejected/expired.
    # Вже прийняту роботу тієї самої спроби не відкочуємо.
    if current.status == Status.IN_PROGRESS:
        return _ignored(state)
    updated = RequestState(attempt=attempt, attempt_finished=True, escalated=True, escalation_reason=failure_reason)
    return _result(state, updated, "escalated", clear_assignment=True)
