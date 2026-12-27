"""Finite Saturn buzzer signals for an authenticated Glagol session."""

import base64
import struct

from .protobuf import append_varint

# Monophonic notes with durations and preceding gaps in 5 ms ticks.
# Each delta is below 128 ticks and fits in a single MIDI VLQ byte.
LOCAL_SOUNDS = {
    "local-beep": ((0, 76, 40),),
    "local-double": ((0, 76, 24), (30, 81, 24)),
    "local-alert": ((0, 84, 48), (4, 76, 48)) * 3,
}


def _midi(notes):
    # Format 0, 100 ticks per quarter, 120 BPM. Always send explicit note-offs.
    track = bytearray.fromhex("00 ff 51 03 07 a1 20")
    for gap, pitch, duration in notes:
        track.extend((gap, 0x90, pitch, 64, duration, 0x80, pitch, 0))
    track.extend(b"\x00\xff\x2f\x00")
    header = struct.pack(">4sIHHH4sI", b"MThd", 6, 0, 1, 100, b"MTrk", len(track))
    return header + track


def _field(number, data):
    """Length-delimited protobuf bytes. The existing JSON encoder takes strings."""
    prefix = bytearray()
    append_varint(prefix, number << 3 | 2)
    append_varint(prefix, len(data))
    return bytes(prefix) + data


def buzzer_command(sound):
    # v3rt3p/quasar-protos @43e8c44, endpoint/capabilities/buzzer/capability.proto
    # TPlayDirective.Sound.Midi and Name, then ExternalCommandMessage in
    # yandex_io/protos/model_objects.proto with is_route_locally and payload_raw.
    name = b"buzzer_play_directive"
    midi = _midi(LOCAL_SOUNDS[sound])
    directive = _field(1, _field(1, midi)) + _field(1000, name)
    message = _field(1, name) + b"\x50\x01" + _field(12, directive)
    return {
        "command": "externalCommandBypass",
        "data": base64.b64encode(message).decode("ascii"),
    }
