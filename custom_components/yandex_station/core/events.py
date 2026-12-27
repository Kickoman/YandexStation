"""Distinguish activations from cached event-property states."""

from datetime import datetime, timezone


def parse_event_timestamp(value: str | None) -> datetime | None:
    if isinstance(value, str):
        try:
            timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if timestamp.tzinfo is not None:
            return timestamp.astimezone(timezone.utc)
    return None


def _event_properties(device: dict):
    for prop in device.get("properties", []):
        if prop.get("type") == "devices.properties.event":
            state = prop.get("state") or {}
            instance = prop.get("parameters", {}).get("instance") or state.get("instance")
            if instance:
                yield instance, prop, state


class YandexEventTracker:
    def __init__(self):
        self._seen: dict[tuple[str, str], tuple[datetime | None, set[str]]] = {}
        self._button_updates: dict[str, datetime] = {}

    def update(self, device: dict, *, live: bool = False) -> list[dict]:
        events = []
        for instance, prop, state in _event_properties(device):
            event = self._record_activation(
                device["id"],
                instance,
                prop.get("last_activated"),
                state.get("value"),
                live=live and device.get("state") != "offline",
            )
            if event is not None:
                events.append(event)
        return events

    def button_history_candidate(
        self, device: dict, *, live: bool = False
    ) -> datetime | None:
        """Find a live button update that needs confirmation from device history."""
        for instance, prop, _ in _event_properties(device):
            if instance != "button":
                continue
            updated = parse_event_timestamp(prop.get("last_updated"))
            previous = self._button_updates.get(device["id"])
            if updated is None or (previous is not None and updated <= previous):
                return None
            self._button_updates[device["id"]] = updated
            activated = parse_event_timestamp(prop.get("last_activated"))
            if (
                live
                and previous is not None
                and device.get("state") != "offline"
                and activated is not None
                and updated > activated
            ):
                return updated
            break
        return None

    def confirm_button(
        self, device_id: str, activated: str, value: str | None
    ) -> dict | None:
        return self._record_activation(device_id, "button", activated, value, live=True)

    def _record_activation(self, device_id, instance, activated, value, *, live):
        key = (device_id, instance)
        known = key in self._seen
        previous, values = self._seen.get(key, (None, set()))
        timestamp = parse_event_timestamp(activated)
        if timestamp is None:
            self._seen.setdefault(key, (None, set()))
            return None
        if not isinstance(value, str) or (
            previous is not None
            and (timestamp < previous or (timestamp == previous and value in values))
        ):
            return None

        values = values | {value} if timestamp == previous else {value}
        self._seen[key] = (timestamp, values)
        # Initial, reconnect, and unknown properties establish a baseline.
        if live and known:
            return {
                "device_id": device_id,
                "instance": instance,
                "value": value,
                "last_activated": activated,
            }
        return None
