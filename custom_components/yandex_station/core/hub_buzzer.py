"""Finite, monophonic Saturn signals for authenticated Glagol connections."""

import base64
from collections.abc import Iterable
import struct
from typing import NamedTuple

from .protobuf import append_varint

# Integration limits for one transmission, not claimed firmware limits.
TICK_MS = 5
MAX_DURATION_MS = 5000
MAX_MESSAGE_BYTES = 256  # ExternalCommandMessage before base64 encoding
MIN_PITCH, MAX_PITCH = 57, 105  # A3 to A7


class Note(NamedTuple):
    """A MIDI pitch with a duration and an optional preceding silence."""

    pitch: int
    duration_ms: int
    gap_ms: int = 0


LOCAL_SOUNDS = {
    # Notifications and feedback
    "local-double": (Note(76, 120), Note(81, 120, 150)),
    "local-beep": (Note(76, 200),),
    "local-triple": (Note(81, 120), Note(81, 120, 100), Note(81, 120, 100)),
    "local-low": (Note(62, 260),),
    "local-success": (Note(72, 120), Note(79, 250, 45)),
    "local-error": (Note(68, 220), Note(62, 400, 75)),
    "local-attention": (Note(86, 150), Note(86, 150, 100), Note(86, 350, 280)),
    # Doors and access
    "local-door-open": (Note(65, 160), Note(74, 160, 90)),
    "local-door-close": (Note(74, 160), Note(65, 160, 90)),
    "local-doorbell": (Note(79, 360), Note(74, 850, 130)),
    "local-arm": (Note(88, 140),),
    "local-disarm": (Note(88, 140), Note(88, 140, 180)),
    "local-countdown": (
        Note(76, 150), Note(76, 150, 850), Note(76, 150, 850), Note(88, 400, 850),
    ),
    # Warnings and finite alarm segments. Repetition must be controlled by HA.
    "local-warning": (Note(81, 200),) + (Note(81, 200, 300),) * 4,
    "local-rapid": (Note(91, 115),) + (Note(91, 115, 65),) * 5,
    "local-alert": (Note(84, 240), Note(76, 240, 20)) * 3,
    "local-rising": tuple(Note(key, 125) for key in range(69, 94, 3)),
    "local-pulse": (Note(86, 400), Note(86, 400, 180), Note(86, 400, 180)),
    "local-steady": (Note(81, 2000),),
}


# One fragment per second. Trailing silence is the gap before the next send.
# "beep" allows a short, intermittent pattern for checking the siren.
SIREN_TONES = {
    "alert": (Note(84, 240), Note(76, 240, 20)) * 2,
    "pulse": (Note(86, 330), Note(86, 330, 170)),
    "rising": tuple(Note(key, 120) for key in range(69, 93, 3)),
    "steady": (Note(81, 1000),),
    "beep": LOCAL_SOUNDS["local-beep"],
}
MAX_SIREN_SECONDS = 300


def _delta(ms: int) -> bytes:
    """MIDI VLQ uses most significant group first, unlike protobuf varints."""
    ticks = ms // TICK_MS
    if ticks < 128:
        return bytes([ticks])
    # At most 1000 ticks under the duration bound.
    return bytes([0x80 | (ticks >> 7), ticks & 0x7F])


def encode_midi(notes: Iterable[Note], *, silent=False) -> bytes:
    """Validate a complete signal and encode one format-0 MIDI track."""
    track = bytearray.fromhex("00 ff 51 03 07 a1 20")  # 120 BPM
    total_ms = 0
    for note in notes:
        if not isinstance(note, Note) or any(type(v) is not int for v in note):
            raise ValueError("Expected integer pitch, duration and gap")
        pitch, duration, gap = note
        if not MIN_PITCH <= pitch <= MAX_PITCH:
            raise ValueError("MIDI pitch outside the supported range")
        if duration <= 0 or gap < 0 or duration % TICK_MS or gap % TICK_MS:
            raise ValueError("Invalid duration or gap, expected 5 ms increments")
        total_ms += gap + duration
        if total_ms > MAX_DURATION_MS:
            raise ValueError("Signal exceeds the time limit")
        track.extend(_delta(gap))
        track.extend((0x90, pitch, 0 if silent else 64))
        track.extend(_delta(duration))
        track.extend((0x80, pitch, 0))
    if not total_ms:
        raise ValueError("Empty signal")
    track.extend(b"\x00\xff\x2f\x00")
    header = struct.pack(">4sIHHH4sI", b"MThd", 6, 0, 1, 100, b"MTrk", len(track))
    return header + track


def _field(number, data):
    """Length-delimited protobuf bytes. The existing JSON encoder takes strings."""
    prefix = bytearray()
    append_varint(prefix, number << 3 | 2)
    append_varint(prefix, len(data))
    return bytes(prefix) + data


def sequence_command(notes: Iterable[Note], *, silent=False) -> dict:
    # v3rt3p/quasar-protos @43e8c44, endpoint/capabilities/buzzer/capability.proto
    # TPlayDirective.Sound.Midi and Name, then ExternalCommandMessage in
    # yandex_io/protos/model_objects.proto with is_route_locally and payload_raw.
    name = b"buzzer_play_directive"
    midi = encode_midi(notes, silent=silent)
    directive = _field(1, _field(1, midi)) + _field(1000, name)
    message = _field(1, name) + b"\x50\x01" + _field(12, directive)
    if len(message) > MAX_MESSAGE_BYTES:
        raise ValueError("Buzzer command exceeds the message size limit")
    return {
        "command": "externalCommandBypass",
        "data": base64.b64encode(message).decode("ascii"),
    }


def buzzer_command(sound: str) -> dict:
    return sequence_command(LOCAL_SOUNDS[sound])


def siren_command(tone: str | None) -> dict:
    """Replace current playback with a segment or the tested silent note."""
    if tone is None:
        return sequence_command((Note(69, 50),), silent=True)
    return sequence_command(SIREN_TONES[tone])
