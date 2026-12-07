"""Read character summaries from an immutable copy of a PC Elden Ring save.

This module accepts bytes only and has no filesystem or write operations.  It
implements the documented BND4/USER_DATA layout independently; it does not
execute or include any third-party save editor.  Format references:

* https://github.com/ClayAmore/EldenRingSaveTemplate/blob/master/SL2.bt
* https://github.com/arfipod/eldenring-savegame-analyzer/blob/main/src/lib/save-parser.ts

The format is unofficial and may change with the game. Unsupported layouts,
inconsistent character records, and failed checksums are rejected rather than
returning guessed data. A slot number is not a permanent character identifier.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import hmac
import struct
import unicodedata


class SaveFormatError(ValueError):
    """A save is incomplete, damaged, inconsistent, or unsupported."""


_HEADER_SIZE = 0x300
_ENTRY_COUNT = 12
_ENTRY_HEADER_START = 0x40
_ENTRY_HEADER_SIZE = 0x20
_CHECKSUM_SIZE = 0x10
_SLOT_SIZE = 0x280000
_SUMMARY_SIZE = 0x60000
_REGULATION_SIZE = 0x240010
_MAX_SLOT_VERSION = 262  # Latest community-documented layout, not game version.
_PROFILE_SIZE = 0x24C
_PROFILE_COUNT = 10
_PROFILE_LEVEL_OFFSET = 0x22
_PROFILE_PLAYED_OFFSET = 0x26
_PROFILE_ARCHETYPE_OFFSET = 0x243
_PLAYER_LEVEL_OFFSET = 0x60
_PLAYER_NAME_OFFSET = 0x94
_PLAYER_ARCHETYPE_OFFSET = 0xB7
_PLAYER_DATA_SIZE = 0x1B0
_CLASS_KEYS = ('vagabond', 'warrior', 'hero', 'bandit', 'astrologer',
               'prophet', 'confessor', 'samurai', 'prisoner', 'wretch',
               'idus_knight')


@dataclass(frozen=True)
class CharacterSummary:
    """A validated slot; ``main_weapon`` is a raw equipped item ID if known."""
    slot_index: int
    name: str = field(repr=False)
    level: int
    starting_class: str | None
    seconds_played: int
    main_weapon: int | None = None
    # Keep a mismatch available for an explicit, pair-specific confirmation;
    # never include an additional character name in diagnostic repr output.
    summary_name: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class SaveSummary:
    """The save's owning Steam account and active character summaries."""
    steam_id: int = field(repr=False)
    characters: tuple[CharacterSummary, ...]


def _u32(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise SaveFormatError('Incomplete save data')
    return struct.unpack_from('<I', data, offset)[0]


def _read_name(data: bytes, offset: int, size: int) -> str:
    if offset < 0 or offset + size > len(data):
        raise SaveFormatError('Incomplete character name')
    raw = data[offset:offset + size]
    terminator = next((i for i in range(0, size, 2) if raw[i:i + 2] == b'\0\0'), size)
    try:
        result = raw[:terminator].decode('utf-16-le', errors='strict')
    except UnicodeDecodeError as exc:
        raise SaveFormatError('Invalid character name') from exc
    if not result.strip() or any(unicodedata.category(char) == 'Cc' for char in result):
        raise SaveFormatError('Invalid character name')
    return result


def _name_at(data: bytes, offset: int) -> str:
    if offset < _ENTRY_HEADER_START + _ENTRY_COUNT * _ENTRY_HEADER_SIZE or offset >= _HEADER_SIZE:
        raise SaveFormatError('Invalid entry name')
    return _read_name(data, offset, min(32, _HEADER_SIZE - offset) & ~1)


def _entries(data: bytes) -> tuple[tuple[int, int], ...]:
    if (len(data) < _HEADER_SIZE or data[:4] != b'BND4' or data[8] != 0 or
            _u32(data, 0x0C) != _ENTRY_COUNT or
            struct.unpack_from('<Q', data, 0x10)[0] != _ENTRY_HEADER_START or
            struct.unpack_from('<Q', data, 0x20)[0] != _ENTRY_HEADER_SIZE or
            struct.unpack_from('<Q', data, 0x28)[0] != _HEADER_SIZE or data[0x30] != 1):
        raise SaveFormatError('Unsupported save container')

    entries = []
    end_previous = _HEADER_SIZE
    for index in range(_ENTRY_COUNT):
        pos = _ENTRY_HEADER_START + index * _ENTRY_HEADER_SIZE
        flags, _reserved, size, offset, name_offset, _unused = struct.unpack_from('<IIQIIQ', data, pos)
        expected_size = (_SLOT_SIZE if index < 10 else _SUMMARY_SIZE if index == 10 else _REGULATION_SIZE) + _CHECKSUM_SIZE
        if (flags != 0x50 or size != expected_size or offset != end_previous or
                offset + size > len(data) or _name_at(data, name_offset) != f'USER_DATA{index:03}'):
            raise SaveFormatError('Unsupported save entry')
        entries.append((offset, size))
        end_previous = offset + size
    if end_previous != len(data):
        raise SaveFormatError('Unsupported save length')
    return tuple(entries)


def _checked_body(data: bytes, entry: tuple[int, int]) -> bytes:
    offset, size = entry
    digest = data[offset:offset + _CHECKSUM_SIZE]
    body = data[offset + _CHECKSUM_SIZE:offset + size]
    if len(body) != size - _CHECKSUM_SIZE or not hmac.compare_digest(digest, hashlib.md5(body).digest()):
        raise SaveFormatError('Save entry checksum mismatch')
    return body


def _player_data_start(slot: bytes, weapon_handles=None) -> int:
    version = _u32(slot, 0)
    if version == 0 or version > _MAX_SLOT_VERSION:
        raise SaveFormatError('Unsupported character version')
    position = 0x20
    for _ in range(0x13FE if version <= 81 else 0x1400):
        if position + 8 > len(slot):
            raise SaveFormatError('Incomplete item table')
        handle = _u32(slot, position)
        kind = handle & 0xF0000000
        if kind not in (0, 0x80000000, 0x90000000, 0xC0000000):
            raise SaveFormatError('Unsupported item table')
        if weapon_handles is not None and handle and kind == 0x80000000:
            # GaItem weapons map the equipment handle to its complete item ID.
            # Duplicate handles are ambiguous and cannot prove an identity.
            item_id = _u32(slot, position + 4)
            weapon_handles[handle] = item_id if handle not in weapon_handles else None
        position += 8 + (13 if handle and kind == 0x80000000 else 8 if handle and kind == 0x90000000 else 0)
    if position + _PLAYER_DATA_SIZE > len(slot):
        raise SaveFormatError('Incomplete character data')
    return position


def _equipped_main_weapon(slot: bytes, player: int, weapon_handles: dict[int, int | None]) -> int | None:
    """Resolve the active armament only when both equipment records agree.

    The record following PlayerGameData stores effect records, equipment
    indices, the active hand slots, item ID mirrors and finally GaItem handles.
    A left-handed two-hand stance uses the selected left slot; one-handed and
    right-handed two-hand stances use the selected right slot. Ambiguous,
    invalid or empty equipment remains unavailable rather than being guessed.
    """
    try:
        style = _u32(slot, player + 0x2D8)
        if style not in (1, 2, 3):
            return None
        left = style == 2
        index = _u32(slot, player + (0x2DC if left else 0x2E0))
        if index > 2:
            return None
        mirror = _u32(slot, player + (0x2F4 if left else 0x2F8) + 8 * index)
        handle = _u32(slot, player + (0x34C if left else 0x350) + 8 * index)
        if not 0 < mirror < 0x10000000 or handle & 0xF0000000 != 0x80000000:
            return None
        return mirror if weapon_handles.get(handle) == mirror else None
    except SaveFormatError:
        return None


def parse_character_summaries(data: bytes) -> SaveSummary:
    """Parse validated summaries from an immutable copy; never read a path.

    No assertion is made that a slot still represents the same character in a
    later save. Equipment is read from the active hand and cross-checked with
    its GaItem handle; the raw ID still needs a separate name lookup.
    """
    if not isinstance(data, bytes):
        raise TypeError('An immutable bytes copy is required')
    entries = _entries(data)
    summary = _checked_body(data, entries[10])
    steam_id = struct.unpack_from('<Q', summary, 4)[0]

    # MenuSystemSaveLoad consists of a 4-byte prefix, a u32 length and data.
    menu_offset = 4 + 8 + 0x140
    menu_size = _u32(summary, menu_offset + 4)
    flags_offset = menu_offset + 8 + menu_size
    profiles_offset = flags_offset + _PROFILE_COUNT
    if profiles_offset + _PROFILE_COUNT * _PROFILE_SIZE > len(summary):
        raise SaveFormatError('Invalid profile table')
    flags = summary[flags_offset:profiles_offset]
    if any(flag not in (0, 1) for flag in flags):
        raise SaveFormatError('Invalid active-slot flags')

    characters = []
    for index, active in enumerate(flags):
        if not active:
            continue
        start = profiles_offset + index * _PROFILE_SIZE
        # The menu summary can retain the previous name after a character is
        # renamed in-game. Validate both names, but use the one stored in the
        # character's own checked slot. A name mismatch is not identity proof;
        # profile association is handled separately by the selection service.
        summary_name = _read_name(summary, start, 32)
        level = _u32(summary, start + _PROFILE_LEVEL_OFFSET)
        seconds = _u32(summary, start + _PROFILE_PLAYED_OFFSET)
        class_id = summary[start + _PROFILE_ARCHETYPE_OFFSET]
        slot = _checked_body(data, entries[index])
        weapon_handles = {}
        player = _player_data_start(slot, weapon_handles)
        player_name = _read_name(slot, player + _PLAYER_NAME_OFFSET, 32)
        player_level = _u32(slot, player + _PLAYER_LEVEL_OFFSET)
        player_class = slot[player + _PLAYER_ARCHETYPE_OFFSET]
        if not 1 <= level <= 713 or level != player_level or class_id != player_class:
            raise SaveFormatError('Inconsistent character summary')
        starting_class = _CLASS_KEYS[class_id] if class_id < len(_CLASS_KEYS) else None
        characters.append(CharacterSummary(index, player_name, level, starting_class, seconds,
                                           _equipped_main_weapon(slot, player, weapon_handles),
                                           summary_name if summary_name != player_name else None))
    return SaveSummary(steam_id, tuple(characters))
