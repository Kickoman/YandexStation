"""Parse a bounded Saturn buzzer sequence before any network activity."""

import math
import re
from typing import NamedTuple

from .hub_buzzer import (
    MAX_DURATION_MS, MAX_MESSAGE_BYTES, MAX_PITCH, MIN_PITCH, TICK_MS,
    Note, sequence_command,
)

MAX_REPEAT = 20
MAX_STEPS = 64
SOUND_ID = re.compile(r"[a-z][a-z0-9_]{0,47}")
_TOKEN = re.compile(r"(?:(\d{1,4}(?:\.\d{1,3})?):(\d{1,4})|\+(\d{1,4}))")


class Sequence(NamedTuple):
    notes: tuple[Note, ...]
    trailing_ms: int

    def expand(self, repeat=1) -> tuple[Note, ...]:
        """Place trailing silence between cycles, never after the final tone."""
        if type(repeat) is not int or not 1 <= repeat <= MAX_REPEAT:
            raise ValueError(f"Число воспроизведений должно быть от 1 до {MAX_REPEAT}.")
        total = sum(n.duration_ms + n.gap_ms for n in self.notes)
        if total * repeat + self.trailing_ms * (repeat - 1) > MAX_DURATION_MS:
            raise ValueError(f"Звук с паузами и повторами длиннее {MAX_DURATION_MS} мс.")
        first = self.notes[0]
        cycle = (first._replace(gap_ms=first.gap_ms + self.trailing_ms), *self.notes[1:])
        notes = self.notes + cycle * (repeat - 1)
        try:
            sequence_command(notes)
        except ValueError as exc:
            raise ValueError(
                f"Команда превышает {MAX_MESSAGE_BYTES} байт. Уменьшите число тонов или повторов."
            ) from exc
        return notes


def _milliseconds(value):
    if (type(value) is not int or not 0 < value <= MAX_DURATION_MS
            or value % TICK_MS):
        raise ValueError(
            f"Длительность должна быть от {TICK_MS} до {MAX_DURATION_MS} мс с шагом {TICK_MS} мс."
        )
    return value


def _token(text):
    if not (match := _TOKEN.fullmatch(text)):
        raise ValueError("Ожидается частота:длительность или +пауза, например 660:120 +150 880:120.")
    hz, duration, pause = match.groups()
    if pause:
        return {"pause": int(pause)}
    return {"hz": float(hz), "ms": int(duration)}


def _pitch(step):
    if step.keys() == {"hz", "ms"}:
        hz = step["hz"]
        if type(hz) not in (int, float) or not 220 <= hz <= 3520:
            raise ValueError("Укажите частоту от 220 до 3520 Гц.")
        return round(69 + 12 * math.log2(hz / 440))
    if step.keys() == {"midi", "ms"}:
        pitch = step["midi"]
        if type(pitch) is not int or not MIN_PITCH <= pitch <= MAX_PITCH:
            raise ValueError(f"Укажите целую MIDI-ноту от {MIN_PITCH} до {MAX_PITCH}.")
        return pitch
    raise ValueError("Нужны поля hz и ms, midi и ms или только pause.")


def parse_sequence(value) -> Sequence:
    compact = isinstance(value, str)
    if compact:
        if len(value) > 1024:
            raise ValueError("Строка длиннее 1024 символов.")
        value = value.split()
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_STEPS:
        raise ValueError(f"Ожидается от 1 до {MAX_STEPS} шагов.")
    notes = []
    gap = 0
    for index, step in enumerate(value, 1):
        try:
            if compact:
                step = _token(step)
            if not isinstance(step, dict):
                raise ValueError("Задайте поля тона или паузы.")
            if step.keys() == {"pause"}:
                gap += _milliseconds(step["pause"])
                continue
            notes.append(Note(_pitch(step), _milliseconds(step["ms"]), gap))
            gap = 0
        except ValueError as exc:
            raise ValueError(f"Шаг {index}. {exc}") from exc
    if not notes:
        raise ValueError("Добавьте хотя бы один тон.")
    return Sequence(tuple(notes), gap)
