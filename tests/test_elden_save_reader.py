"""Exercise the read-only save parser with entirely synthetic data."""
import hashlib
import struct
import unittest

from application.elden_save_reader import (SaveFormatError, parse_character_summaries,
                                          _equipped_main_weapon, _player_data_start)


HEADER = 0x300
SLOT_SIZE = 0x280000
SUMMARY_SIZE = 0x60000
REGULATION_SIZE = 0x240010
PROFILE_SIZE = 0x24C
MENU_SIZE = 0x1800
SUMMARY_PREFIX = 4 + 8 + 0x140 + 8 + MENU_SIZE
SLOT_STRIDE = SLOT_SIZE + 16
GLOBAL_OFFSET = HEADER + 10 * SLOT_STRIDE
FILE_SIZE = GLOBAL_OFFSET + 16 + SUMMARY_SIZE + 16 + REGULATION_SIZE
FAKE_STEAM_ID = 76561197960265728


def _name(buffer, offset, text):
    raw = text.encode('utf-16-le')
    if len(raw) > 32:
        raise ValueError('fixture name too long')
    buffer[offset:offset + 32] = raw.ljust(32, b'\0')


def _digest(buffer, offset, body_size):
    body = memoryview(buffer)[offset + 16:offset + 16 + body_size]
    buffer[offset:offset + 16] = hashlib.md5(body).digest()


def synthetic_save():
    data = bytearray(FILE_SIZE)
    data[:4] = b'BND4'
    struct.pack_into('<I', data, 0x0C, 12)
    struct.pack_into('<Q', data, 0x10, 0x40)
    struct.pack_into('<Q', data, 0x20, 0x20)
    struct.pack_into('<Q', data, 0x28, HEADER)
    data[0x30] = 1
    next_offset = HEADER
    next_name = 0x1C0
    for index in range(12):
        size = (SLOT_SIZE if index < 10 else SUMMARY_SIZE if index == 10 else REGULATION_SIZE) + 16
        name = f'USER_DATA{index:03}'.encode('utf-16-le') + b'\0\0'
        struct.pack_into('<IIQIIQ', data, 0x40 + index * 0x20, 0x50, 0xffffffff, size, next_offset, next_name, 0)
        data[next_name:next_name + len(name)] = name
        next_offset += size
        next_name += len(name)

    summary = GLOBAL_OFFSET + 16
    struct.pack_into('<I', data, summary, 262)
    struct.pack_into('<Q', data, summary + 4, FAKE_STEAM_ID)
    struct.pack_into('<I', data, summary + 4 + 8 + 0x140 + 4, MENU_SIZE)
    for slot, name, level, class_id, seconds in ((0, 'Aurore', 713, 7, 250), (3, 'Ωmega', 42, 1, 300), (9, 'Test', 1, 9, 3)):
        data[summary + SUMMARY_PREFIX + slot] = 1
        profile = summary + SUMMARY_PREFIX + 10 + slot * PROFILE_SIZE
        _name(data, profile, name)
        struct.pack_into('<I', data, profile + 0x22, level)
        struct.pack_into('<I', data, profile + 0x26, seconds)
        data[profile + 0x243] = class_id

        block = HEADER + slot * SLOT_STRIDE
        body = block + 16
        struct.pack_into('<I', data, body, 262)
        player = body + 0x20 + 0x1400 * 8
        _name(data, player + 0x94, name)
        struct.pack_into('<I', data, player + 0x60, level)
        data[player + 0xB7] = class_id
        _digest(data, block, SLOT_SIZE)
    _digest(data, GLOBAL_OFFSET, SUMMARY_SIZE)
    return bytes(data)


class EldenSaveReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = synthetic_save()

    def test_only_active_slots_and_summary_fields(self):
        result = parse_character_summaries(self.fixture)
        self.assertEqual(result.steam_id, FAKE_STEAM_ID)
        self.assertEqual([(c.slot_index, c.name, c.level, c.starting_class, c.seconds_played, c.main_weapon)
                          for c in result.characters],
                         [(0, 'Aurore', 713, 'samurai', 250, None),
                          (3, 'Ωmega', 42, 'warrior', 300, None),
                          (9, 'Test', 1, 'wretch', 3, None)])

    def test_active_hand_selects_equipment_slot_and_checks_both_records(self):
        # Synthetic IDs and handles model all six equipment positions.
        slot = bytearray(0x500)
        player = 0
        handles = {}
        for index in range(3):
            for left in (True, False):
                handle = 0x80000100 + 2 * index + int(not left)
                item = 1000000 + 20000 * index + int(not left) * 10000
                handles[handle] = item
                struct.pack_into('<I', slot, (0x2f4 if left else 0x2f8) + 8 * index, item)
                struct.pack_into('<I', slot, (0x34c if left else 0x350) + 8 * index, handle)
        for style, left in ((1, False), (2, True), (3, False)):
            for index in range(3):
                struct.pack_into('<III', slot, 0x2d8, style, index, index)
                expected = 1000000 + 20000 * index + int(not left) * 10000
                with self.subTest(style=style, slot=index):
                    self.assertEqual(_equipped_main_weapon(bytes(slot), player, handles), expected)

        for style, index in ((0, 0), (4, 0), (1, 3), (2, 0xffffffff)):
            struct.pack_into('<III', slot, 0x2d8, style, index, index)
            with self.subTest(style=style, slot=index):
                self.assertIsNone(_equipped_main_weapon(bytes(slot), player, handles))
        struct.pack_into('<III', slot, 0x2d8, 1, 0, 0)
        self.assertIsNone(_equipped_main_weapon(bytes(slot), player, {}))
        struct.pack_into('<I', slot, 0x2f8, 0xffffffff)
        self.assertIsNone(_equipped_main_weapon(bytes(slot), player, handles))
        struct.pack_into('<I', slot, 0x2f8, 9999999)
        self.assertIsNone(_equipped_main_weapon(bytes(slot), player, handles))
        self.assertIsNone(_equipped_main_weapon(bytes(slot[:0x350]), player, handles))

    def test_duplicate_weapon_handles_do_not_resolve(self):
        slot = bytearray(0xb000)
        struct.pack_into('<I', slot, 0, 262)
        handle = 0x80000023
        struct.pack_into('<II', slot, 0x20, handle, 1230000)
        struct.pack_into('<II', slot, 0x20 + 21, handle, 1230000)
        handles = {}
        player = _player_data_start(bytes(slot), handles)
        self.assertIsNone(handles[handle])
        struct.pack_into('<III', slot, player + 0x2d8, 1, 0, 0)
        struct.pack_into('<I', slot, player + 0x2f8, 1230000)
        struct.pack_into('<I', slot, player + 0x350, handle)
        self.assertIsNone(_equipped_main_weapon(bytes(slot), player, handles))

    def test_hand_equipment_categories_in_mixed_item_table(self):
        # Known IDs from the local catalogue, including Shadow of the Erdtree.
        # The reader must pass IDs through independent of the item category.
        items = (41000000, 31130000, 24000000, 33090000, 66500000, 60500000)
        slot = bytearray(0xb000)
        struct.pack_into('<I', slot, 0, 262)
        position = 0x20
        # Ash of War and armour have different record lengths and must not
        # displace the subsequent weapon records or resolve as hand weapons.
        struct.pack_into('<II', slot, position, 0xc0000001, 0x80000001)
        position += 8
        struct.pack_into('<II', slot, position, 0x90000001, 0x10000001)
        position += 16
        handles = []
        for index, item_id in enumerate(items):
            handle = 0x80000010 + index
            handles.append(handle)
            struct.pack_into('<II', slot, position, handle, item_id)
            position += 21

        item_table = {}
        player = _player_data_start(bytes(slot), item_table)
        for index, (item_id, handle) in enumerate(zip(items, handles)):
            left = index >= 3
            hand_index = index % 3
            style = 2 if left else 1
            struct.pack_into('<III', slot, player + 0x2d8, style, hand_index, hand_index)
            struct.pack_into('<I', slot, player + (0x2f4 if left else 0x2f8) + 8 * hand_index, item_id)
            struct.pack_into('<I', slot, player + (0x34c if left else 0x350) + 8 * hand_index, handle)
            with self.subTest(item_id=item_id, left=left):
                self.assertEqual(_equipped_main_weapon(bytes(slot), player, item_table), item_id)

        struct.pack_into('<III', slot, player + 0x2d8, 1, 0, 0)
        struct.pack_into('<I', slot, player + 0x350, 0x90000001)
        self.assertIsNone(_equipped_main_weapon(bytes(slot), player, item_table))

    def test_realistic_weapon_record_resolves_from_the_selected_hand(self):
        data = bytearray(self.fixture)
        body = HEADER + 16
        # One synthetic GaItem weapon extends the variable-length table by 13.
        handle, item_id = 0x80000023, 6011125
        struct.pack_into('<II', data, body + 0x20, handle, item_id)
        player = body + 0x20 + 0x1400 * 8 + 13
        _name(data, player + 0x94, 'Aurore')
        struct.pack_into('<I', data, player + 0x60, 713)
        data[player + 0xb7] = 7
        struct.pack_into('<III', data, player + 0x2d8, 1, 0, 1)
        struct.pack_into('<I', data, player + 0x300, item_id)
        struct.pack_into('<I', data, player + 0x358, handle)
        _digest(data, HEADER, SLOT_SIZE)
        character = parse_character_summaries(bytes(data)).characters[0]
        self.assertEqual(character.main_weapon, item_id)

        # A mismatched mirror must not turn an inventory entry into a guess.
        struct.pack_into('<I', data, player + 0x300, item_id + 1)
        _digest(data, HEADER, SLOT_SIZE)
        self.assertIsNone(parse_character_summaries(bytes(data)).characters[0].main_weapon)

    def test_does_not_accept_mutable_bytes_or_paths(self):
        for value in ('ER0000.sl2', bytearray(self.fixture)):
            with self.subTest(type=type(value)), self.assertRaises(TypeError):
                parse_character_summaries(value)

    def test_rejects_incomplete_and_unknown_containers(self):
        with self.assertRaises(SaveFormatError):
            parse_character_summaries(self.fixture[:-1])
        damaged = bytearray(self.fixture)
        damaged[:4] = b'NOPE'
        with self.assertRaises(SaveFormatError):
            parse_character_summaries(bytes(damaged))

    def test_rejects_bad_entry_bounds_and_names(self):
        damaged = bytearray(self.fixture)
        struct.pack_into('<I', damaged, 0x40 + 0x10, HEADER + 1)
        with self.assertRaises(SaveFormatError):
            parse_character_summaries(bytes(damaged))
        damaged = bytearray(self.fixture)
        damaged[0x1C0] = ord('X')
        with self.assertRaises(SaveFormatError):
            parse_character_summaries(bytes(damaged))

    def test_rejects_checksum_mismatch_for_active_slot_and_summary(self):
        for offset in (HEADER + 16 + 100, GLOBAL_OFFSET + 16 + 100):
            damaged = bytearray(self.fixture)
            damaged[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(SaveFormatError):
                parse_character_summaries(bytes(damaged))

    def test_rejects_mismatch_between_summary_and_character(self):
        for field in ('level', 'class'):
            with self.subTest(field=field):
                damaged = bytearray(self.fixture)
                profile = GLOBAL_OFFSET + 16 + SUMMARY_PREFIX + 10
                if field == 'level':
                    struct.pack_into('<I', damaged, profile + 0x22, 712)
                else:
                    damaged[profile + 0x243] = 1
                _digest(damaged, GLOBAL_OFFSET, SUMMARY_SIZE)
                with self.assertRaises(SaveFormatError):
                    parse_character_summaries(bytes(damaged))

    def test_renamed_character_uses_checked_slot_name_when_menu_is_stale(self):
        data = bytearray(self.fixture)
        player = HEADER + 16 + 0x20 + 0x1400 * 8
        _name(data, player + 0x94, 'Renamed')
        _digest(data, HEADER, SLOT_SIZE)
        characters = parse_character_summaries(bytes(data)).characters
        self.assertEqual(characters[0].name, 'Renamed')
        self.assertEqual(characters[0].slot_index, 0)
        self.assertEqual(characters[0].summary_name, 'Aurore')
        self.assertNotIn('Aurore', repr(characters[0]))
        self.assertIsNone(characters[1].summary_name)
        self.assertEqual(characters[1].name, 'Ωmega')

    def test_rejects_invalid_name_in_either_checked_record(self):
        profile = GLOBAL_OFFSET + 16 + SUMMARY_PREFIX + 10
        player = HEADER + 16 + 0x20 + 0x1400 * 8
        for offset, block, size in ((profile, GLOBAL_OFFSET, SUMMARY_SIZE),
                                    (player + 0x94, HEADER, SLOT_SIZE)):
            with self.subTest(offset=offset):
                damaged = bytearray(self.fixture)
                _name(damaged, offset, '')
                _digest(damaged, block, size)
                with self.assertRaises(SaveFormatError):
                    parse_character_summaries(bytes(damaged))

    def test_item_table_handles_variable_entries_and_older_slot_layout(self):
        for version in (81, 262):
            data = bytearray(self.fixture)
            body = HEADER + 16
            count = 0x13FE if version <= 81 else 0x1400
            struct.pack_into('<I', data, body, version)
            # A weapon entry adds 13 bytes, armor adds eight.
            struct.pack_into('<I', data, body + 0x20, 0x80000001)
            struct.pack_into('<I', data, body + 0x20 + 21, 0x90000002)
            player = body + 0x20 + count * 8 + 21
            _name(data, player + 0x94, 'Aurore')
            struct.pack_into('<I', data, player + 0x60, 713)
            data[player + 0xB7] = 7
            _digest(data, HEADER, SLOT_SIZE)
            with self.subTest(version=version):
                self.assertEqual(parse_character_summaries(bytes(data)).characters[0].name, 'Aurore')

    def test_inactive_slot_is_not_restored_from_stale_data(self):
        data = bytearray(self.fixture)
        data[GLOBAL_OFFSET + 16 + SUMMARY_PREFIX + 3] = 0
        _digest(data, GLOBAL_OFFSET, SUMMARY_SIZE)
        self.assertEqual([c.slot_index for c in parse_character_summaries(bytes(data)).characters], [0, 9])

    def test_empty_save_is_not_an_error(self):
        data = bytearray(self.fixture)
        start = GLOBAL_OFFSET + 16 + SUMMARY_PREFIX
        data[start:start + 10] = bytes(10)
        _digest(data, GLOBAL_OFFSET, SUMMARY_SIZE)
        self.assertEqual(parse_character_summaries(bytes(data)).characters, ())

    def test_repr_does_not_include_private_account_or_character_name(self):
        result = parse_character_summaries(self.fixture)
        self.assertNotIn(str(FAKE_STEAM_ID), repr(result))
        self.assertNotIn('Aurore', repr(result))

    def test_rejects_unknown_version_and_invalid_flags(self):
        damaged = bytearray(self.fixture)
        struct.pack_into('<I', damaged, HEADER + 16, 263)
        _digest(damaged, HEADER, SLOT_SIZE)
        with self.assertRaises(SaveFormatError):
            parse_character_summaries(bytes(damaged))
        damaged = bytearray(self.fixture)
        damaged[GLOBAL_OFFSET + 16 + SUMMARY_PREFIX] = 3
        _digest(damaged, GLOBAL_OFFSET, SUMMARY_SIZE)
        with self.assertRaises(SaveFormatError):
            parse_character_summaries(bytes(damaged))

    def test_unknown_class_is_not_guessed(self):
        damaged = bytearray(self.fixture)
        profile = GLOBAL_OFFSET + 16 + SUMMARY_PREFIX + 10
        damaged[profile + 0x243] = 42
        _digest(damaged, GLOBAL_OFFSET, SUMMARY_SIZE)
        player = HEADER + 16 + 0x20 + 0x1400 * 8
        damaged[player + 0xB7] = 42
        _digest(damaged, HEADER, SLOT_SIZE)
        self.assertIsNone(parse_character_summaries(bytes(damaged)).characters[0].starting_class)

    def test_tarnished_pack_idus_class_is_read_from_both_records(self):
        data = bytearray(self.fixture)
        profile = GLOBAL_OFFSET + 16 + SUMMARY_PREFIX + 10
        player = HEADER + 16 + 0x20 + 0x1400 * 8
        data[profile + 0x243] = 10
        data[player + 0xB7] = 10
        _digest(data, GLOBAL_OFFSET, SUMMARY_SIZE)
        _digest(data, HEADER, SLOT_SIZE)
        self.assertEqual(parse_character_summaries(bytes(data)).characters[0].starting_class, 'idus_knight')


if __name__ == '__main__':
    unittest.main()
