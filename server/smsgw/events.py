"""Event sink: decouples producers (doorbell, jobs) from consumers (webhooks, UI)."""
from typing import Protocol


class EventSink(Protocol):
    def on_event(self, event: str, payload: dict) -> None: ...


class NullEventSink:
    def on_event(self, event: str, payload: dict) -> None:
        return None
