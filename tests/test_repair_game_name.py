import json
import socket
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import Mock, patch

from application.tools import repair_game_name as repair


STEAM = '76561198000000001'
OTHER = '76561198000000002'
WRONG = 'Imaginary damaged name'
KNOWN = 'Known character'


def encoded(**fields):
    return json.dumps(fields, ensure_ascii=False).encode('utf-8')


class RepairGameNameTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript('''
            CREATE TABLE detection_history (id INTEGER PRIMARY KEY, kind TEXT, metadata BLOB, character_id TEXT, message BLOB);
            CREATE TABLE history_archive_events (archive_id INTEGER, original_id INTEGER, kind TEXT, metadata BLOB, character_id TEXT, message BLOB);
            CREATE TABLE player_sightings (id INTEGER PRIMARY KEY, name BLOB);
        ''')
        self.db.execute('INSERT INTO detection_history VALUES (?,?,?,?,?)', (1, 'steam_encounter',
            encoded(id=STEAM, game_names=[WRONG, 'Other character'], game_names_scope='live_ocr_steam_v1',
                    _shared_game_names=[WRONG, 'Other character'], _shared_game_names_scope='live_ocr_steam_v1',
                    _shared_game_names_tokens=['first', 'second'], outcome='victory'), 'owner-a', b'message'))
        self.db.execute('INSERT INTO detection_history VALUES (?,?,?,?,?)', (2, 'steam_encounter',
            encoded(id=STEAM, game_names=[KNOWN], game_names_scope='live_ocr_steam_v1', outcome='defeat'), 'owner-a', b'other'))
        self.db.execute('INSERT INTO detection_history VALUES (?,?,?,?,?)', (3, 'steam_encounter',
            encoded(id=OTHER, game_names=[WRONG, KNOWN], game_names_scope='live_ocr_steam_v1'), 'owner-a', b'unrelated'))
        self.db.execute('INSERT INTO detection_history VALUES (?,?,?,?,?)', (4, 'steam_encounter',
            encoded(id=STEAM, game_names=[WRONG, KNOWN], game_names_scope='live_ocr_steam_v1'), 'owner-b', b'another owner'))
        self.db.execute('INSERT INTO history_archive_events VALUES (?,?,?,?,?,?)', (1, 1, 'steam_encounter',
            encoded(id=STEAM, game_names=[WRONG], game_names_scope='live_ocr_steam_v1', _shared_game_names=[WRONG],
                    _shared_game_names_scope='live_ocr_steam_v1', _shared_game_names_tokens=['first', 'second'], outcome='victory'), 'owner-a', b'archive'))
        self.db.execute('INSERT INTO player_sightings VALUES (?,?)', (1, b'untouched sighting'))
        self.db.commit()

    @staticmethod
    def decrypt(value):
        return value

    @staticmethod
    def encrypt(value):
        return value.encode('utf-8')

    def apply(self, backup):
        return repair.apply_changes(self.db, owner='owner-a', steam_id=STEAM, incorrect=WRONG,
                                    evidence=KNOWN, decrypt=self.decrypt, encrypt=self.encrypt, backup=backup)

    def test_only_exact_alias_is_removed_from_owned_active_and_archived_copies(self):
        before = {row[0]: row[1:] for row in self.db.execute('SELECT id,metadata,message FROM detection_history')}
        saved = []
        self.assertEqual(self.apply(saved.append), 2)
        rows = {row[0]: row[1:] for row in self.db.execute('SELECT id,metadata,message FROM detection_history')}
        first = json.loads(rows[1][0])
        self.assertEqual(first['game_names'], ['Other character'])
        self.assertEqual(first['_shared_game_names'], ['Other character'])
        self.assertEqual(first['_shared_game_names_tokens'], ['first', 'second'])
        self.assertEqual(first['outcome'], 'victory')
        self.assertEqual(rows[1][1], before[1][1])
        for ident in (2, 3, 4):
            self.assertEqual(rows[ident], before[ident])
        archive = json.loads(self.db.execute('SELECT metadata FROM history_archive_events').fetchone()[0])
        self.assertEqual(archive, {'id': STEAM, 'outcome': 'victory'})
        self.assertEqual(self.db.execute('SELECT name FROM player_sightings').fetchone()[0], b'untouched sighting')
        self.assertEqual(len(json.loads(saved[0])), 2)

    def test_missing_evidence_and_backup_error_leave_everything_unchanged(self):
        before = self.db.execute('SELECT metadata FROM detection_history ORDER BY id').fetchall()
        with self.assertRaises(repair.RepairError):
            repair.apply_changes(self.db, owner='owner-a', steam_id=STEAM, incorrect=WRONG,
                                 evidence='Not observed', decrypt=self.decrypt, encrypt=self.encrypt,
                                 backup=lambda _: self.fail('unexpected backup'))
        self.assertEqual(self.db.execute('SELECT metadata FROM detection_history ORDER BY id').fetchall(), before)
        def fail_backup(_):
            raise OSError('synthetic backup error')
        with self.assertRaises(OSError):
            self.apply(fail_backup)
        self.assertEqual(self.db.execute('SELECT metadata FROM detection_history ORDER BY id').fetchall(), before)

    def test_corrupt_metadata_fails_closed(self):
        self.db.execute('UPDATE detection_history SET metadata=? WHERE id=2', (b'not-json',))
        self.db.commit()
        before = self.db.execute('SELECT metadata FROM detection_history WHERE id=1').fetchone()[0]
        with self.assertRaises(repair.RepairError):
            self.apply(lambda _: self.fail('unexpected backup'))
        self.assertEqual(self.db.execute('SELECT metadata FROM detection_history WHERE id=1').fetchone()[0], before)

    def test_different_file_identity_stops_before_writing(self):
        kernel = Mock()
        kernel.OpenProcess.return_value = 10
        with patch('builtins.input', side_effect=[WRONG, KNOWN]), \
             patch.object(repair, '_listener_pid', return_value=123), \
             patch.object(repair, '_tracker_context', return_value=('owner-a', STEAM, lambda: None)), \
             patch.object(repair, '_winapi', return_value=(kernel, Mock())), \
             patch.object(repair, '_live_database_id', return_value=(1, 2, 3)), \
             patch.object(repair, '_path_file_id', return_value=(1, 2, 4)), \
             patch('application.runtime_paths.database_path', return_value='unused'), \
             patch.object(repair.sqlite3, 'connect') as connect:
            with self.assertRaises(repair.RepairError):
                repair.main()
        connect.assert_not_called()
        kernel.CloseHandle.assert_called_once_with(10)

    def test_running_tracker_stops_before_writing(self):
        kernel = Mock()
        kernel.OpenProcess.return_value = 10
        kernel.WaitForSingleObject.return_value = 258
        with patch('builtins.input', side_effect=[WRONG, KNOWN, '']), \
             patch.object(repair, '_listener_pid', return_value=123), \
             patch.object(repair, '_tracker_context', return_value=('owner-a', STEAM, lambda: None)), \
             patch.object(repair, '_winapi', return_value=(kernel, Mock())), \
             patch.object(repair, '_live_database_id', return_value=(1, 2, 3)), \
             patch.object(repair, '_path_file_id', return_value=(1, 2, 3)), \
             patch('application.runtime_paths.database_path', return_value='unused'), \
             patch.object(repair.sqlite3, 'connect') as connect:
            with self.assertRaises(repair.RepairError):
                repair.main()
        connect.assert_not_called()

    def test_listener_selection_rejects_all_other_listeners_but_ignores_connections(self):
        loopback = int.from_bytes(socket.inet_aton('127.0.0.1'), 'little')
        rows = [repair._TcpRow(2, loopback, socket.htons(5000), 0, 0, 111),
                repair._TcpRow(5, loopback, socket.htons(5000), 0, 0, 222)]
        with patch.object(repair, '_tcp_rows', return_value=rows), patch.object(repair, '_ipv6_port_5000_listening', return_value=False):
            self.assertEqual(repair._listener_pid(), 111)
        for address in ('0.0.0.0', '192.0.2.1', '127.0.0.1'):
            other = int.from_bytes(socket.inet_aton(address), 'little')
            with patch.object(repair, '_tcp_rows', return_value=rows + [repair._TcpRow(2, other, socket.htons(5000), 0, 0, 444)]), patch.object(repair, '_ipv6_port_5000_listening', return_value=False):
                with self.assertRaises(repair.RepairError):
                    repair._listener_pid()
        with patch.object(repair, '_tcp_rows', return_value=rows), patch.object(repair, '_ipv6_port_5000_listening', return_value=True):
            with self.assertRaises(repair.RepairError):
                repair._listener_pid()


if __name__ == '__main__':
    unittest.main()
