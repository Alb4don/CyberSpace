from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import Enum

from .models import Observation


class MessageKind(str, Enum):
    survey = "survey"
    award = "award"
    challenge = "challenge"
    confirm = "confirm"
    dismiss = "dismiss"
    distrust = "distrust"
    propose = "propose"
    withdraw = "withdraw"


@dataclass(frozen=True, slots=True)
class Message:
    kind: MessageKind
    step: int
    sender: int
    subject: str
    detail: str = ""
    observations: tuple[Observation, ...] = field(default=())

    def summary(self) -> dict[str, object]:
        return {"kind": self.kind.value, "sender": self.sender, "subject": self.subject, "detail": self.detail}


class MessageBus:
    def __init__(self) -> None:
        self._subscribers: list[Callable[[Message], None]] = []
        self._step: list[Message] = []
        self.totals: Counter[str] = Counter()

    def subscribe(self, receiver: Callable[[Message], None]) -> None:
        self._subscribers.append(receiver)

    def begin_step(self) -> None:
        self._step = []

    def publish(self, message: Message) -> None:
        self._step.append(message)
        self.totals[message.kind.value] += 1
        for receiver in self._subscribers:
            receiver(message)

    def current(self) -> list[Message]:
        return list(self._step)
