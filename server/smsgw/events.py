"""Event sink: decouples producers (doorbell, jobs) from consumers (webhooks, UI)."""
import logging
from typing import Protocol


class EventSink(Protocol):
    def on_event(self, event: str, payload: dict) -> None: ...


class NullEventSink:
    def on_event(self, event: str, payload: dict) -> None:
        return None


class CompositeEventSink:
    """Fans an event out to several sinks; one failing sink never affects the others or the caller."""

    def __init__(self, *sinks: EventSink):
        self._sinks = sinks

    def on_event(self, event: str, payload: dict) -> None:
        for s in self._sinks:
            try:
                s.on_event(event, payload)
            except Exception as e:  # noqa: BLE001
                logging.getLogger(__name__).error("event sink %s failed: %s",
                                                  type(s).__name__, e.__class__.__name__)
