import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from unittest.mock import patch

from application import steam_launch_options, steam_launch_txf


def sample(option=''):
    return ('"UserLocalConfigStore" { "Software" { "Valve" { "Steam" { "apps" '
            '{ "1245620" { "Other" "keep" ' + option + ' } } } } } }').encode()


@unittest.skipUnless(os.name == 'nt', 'TxF is a Windows feature')
class SteamLaunchTransactionTests(unittest.TestCase):
    def setUp(self):
        import win32crypt
        self.directory = tempfile.TemporaryDirectory(prefix='tracker-txf-test-')
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'fixture.vdf'
        self.before = sample()
        self.after, self.state = steam_launch_options.prepare_enable(self.before, 'wrapper %command%')
        self.path.write_bytes(self.before)
        self.journal = Path(self.directory.name) / 'journal.sqlite'
        with closing(sqlite3.connect(self.journal)) as db:
            db.execute('PRAGMA synchronous=FULL')
            db.execute('CREATE TABLE recovery (path TEXT, before_hash TEXT, after_hash TEXT, backup BLOB)')
            protected = win32crypt.CryptProtectData(self.before, 'fixture', None, None, None, 0)
            db.execute('INSERT INTO recovery VALUES (?,?,?,?)', (str(self.path), self.hash(self.before), self.hash(self.after), protected))
            db.commit()

    @staticmethod
    def hash(value):
        return hashlib.sha256(value).hexdigest()

    def proof(self, path, before, after):
        import win32crypt
        with closing(sqlite3.connect(self.journal)) as db:
            row = db.execute('SELECT path,before_hash,after_hash,backup FROM recovery').fetchone()
        return (row[:3] == (str(path), self.hash(before), self.hash(after)) and
                row[3] != before and win32crypt.CryptUnprotectData(row[3], None, None, None, 0)[1] == before)

    def replace(self, **kwargs):
        args = {'steam_running': lambda: False, 'recovery_proof': self.proof}
        args.update(kwargs)
        return steam_launch_txf.replace_config(self.path, self.before, self.after, **args)

    def descriptor(self):
        import win32security
        mask = (win32security.OWNER_SECURITY_INFORMATION | win32security.GROUP_SECURITY_INFORMATION |
                win32security.DACL_SECURITY_INFORMATION)
        descriptor = win32security.GetFileSecurity(str(self.path), mask)
        return win32security.ConvertSecurityDescriptorToStringSecurityDescriptor(descriptor, 1, mask)

    def test_commit_preserves_file_identity_security_and_alternate_stream(self):
        stream = Path(str(self.path) + ':fixture')
        stream.write_bytes(b'secondary stream')
        original_id = self.path.stat().st_ino
        original_descriptor = self.descriptor()
        self.replace()
        self.assertEqual(self.path.read_bytes(), self.after)
        self.assertEqual(self.path.stat().st_ino, original_id)
        self.assertEqual(self.descriptor(), original_descriptor)
        self.assertEqual(stream.read_bytes(), b'secondary stream')
        self.assertTrue(self.journal.is_file())

    def test_protected_dacl_remains_protected_after_commit(self):
        import win32security
        sd = win32security.GetFileSecurity(str(self.path), win32security.DACL_SECURITY_INFORMATION)
        win32security.SetNamedSecurityInfo(str(self.path), win32security.SE_FILE_OBJECT,
            win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
            None, None, sd.GetSecurityDescriptorDacl(), None)
        original_descriptor = self.descriptor()
        self.assertIn('D:P', original_descriptor)
        self.replace()
        self.assertEqual(self.descriptor(), original_descriptor)
        self.assertEqual(self.path.read_bytes(), self.after)

    def test_missing_or_wrong_committed_recovery_proof_never_writes(self):
        for check in (lambda *args: False, lambda *args: None):
            with self.subTest(check=check), self.assertRaisesRegex(steam_launch_options.SteamConfigError, 'recovery_not_verified'):
                self.replace(recovery_proof=check)
            self.assertEqual(self.path.read_bytes(), self.before)

    def test_unavailable_transaction_does_not_fall_back_to_plain_write(self):
        with patch.object(steam_launch_txf._Native, 'create_transaction',
                          side_effect=steam_launch_options.SteamConfigError('transactions_unavailable')), \
             self.assertRaisesRegex(steam_launch_options.SteamConfigError, 'transactions_unavailable'):
            self.replace()
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_steam_opened_before_or_after_lock_aborts_transaction(self):
        for states in ((True,), (False, True), (False, False, True)):
            values = iter(states)
            with self.subTest(states=states), self.assertRaisesRegex(steam_launch_options.SteamConfigError, 'steam_running_or_unknown'):
                self.replace(steam_running=lambda: next(values))
            self.assertEqual(self.path.read_bytes(), self.before)

    def test_existing_exclusive_handle_prevents_write(self):
        import win32con
        import win32file
        handle = win32file.CreateFile(str(self.path), win32con.GENERIC_READ, 0, None,
                                      win32con.OPEN_EXISTING, 0, None)
        try:
            with self.assertRaisesRegex(steam_launch_options.SteamConfigError, 'exclusive_open_failed'):
                self.replace()
        finally:
            handle.Close()
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_source_changed_refuses_to_overwrite(self):
        changed = sample('"External" "change"')
        self.path.write_bytes(changed)
        with self.assertRaisesRegex(steam_launch_options.SteamConfigError, 'config_changed'):
            self.replace()
        self.assertEqual(self.path.read_bytes(), changed)

    def test_handle_resolving_to_other_file_is_rejected(self):
        native = steam_launch_txf._Native()
        with patch.object(native, 'final_path', return_value='c:\\different\\file.vdf'), \
             self.assertRaisesRegex(steam_launch_options.SteamConfigError, 'path_redirection'):
            self.replace(native=native)
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_exception_after_partial_write_rolls_back(self):
        native = steam_launch_txf._Native()
        original_write = native.write_all

        def partial(handle, data):
            original_write(handle, data[:20])
            raise steam_launch_options.SteamConfigError('simulated_failure')

        with patch.object(native, 'write_all', side_effect=partial), \
             self.assertRaisesRegex(steam_launch_options.SteamConfigError, 'simulated_failure'):
            self.replace(native=native)
        self.assertEqual(self.path.read_bytes(), self.before)

    def test_process_killed_mid_transaction_keeps_original(self):
        child_code = '''
import sys,time
from application.steam_launch_txf import _Native
n=_Native(); tx=n.create_transaction(); h=n.open_exclusive(sys.argv[1], tx)
n.write_all(h,b"PARTIAL")
print("READY", flush=True)
time.sleep(60)
'''
        original_id = self.path.stat().st_ino
        process = subprocess.Popen([sys.executable, '-c', child_code, str(self.path)],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(process.stdout.readline().strip(), 'READY')
            process.kill()
            process.wait(timeout=10)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            process.stdout.close()
            process.stderr.close()
        for _ in range(30):
            try:
                content = self.path.read_bytes()
                break
            except PermissionError:
                time.sleep(.1)
        else:
            self.fail('file remained locked after child exited')
        self.assertEqual(content, self.before)
        self.assertEqual(self.path.stat().st_ino, original_id)

    def test_process_exits_after_commit_with_recoverable_encrypted_journal(self):
        child_code = '''
import hashlib,os,sqlite3,sys,win32crypt
from pathlib import Path
from contextlib import closing
from application.steam_launch_txf import replace_config
path=Path(sys.argv[1]); journal=Path(sys.argv[2]); before=bytes.fromhex(sys.argv[3]); after=bytes.fromhex(sys.argv[4])
def proof(p,b,a):
    with closing(sqlite3.connect(journal)) as db:
        row=db.execute('SELECT path,before_hash,after_hash,backup FROM recovery').fetchone()
    return row[:3]==(str(p),hashlib.sha256(b).hexdigest(),hashlib.sha256(a).hexdigest()) and win32crypt.CryptUnprotectData(row[3],None,None,None,0)[1]==b
replace_config(path,before,after,steam_running=lambda:False,recovery_proof=proof)
os._exit(77)
'''
        result = subprocess.run([sys.executable, '-c', child_code, str(self.path), str(self.journal),
                                 self.before.hex(), self.after.hex()], capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 77, result.stderr.decode(errors='replace'))
        self.assertEqual(self.path.read_bytes(), self.after)
        self.assertTrue(self.proof(self.path, self.before, self.after))
        restored = steam_launch_options.prepare_disable(self.path.read_bytes(), self.state)
        self.assertEqual(restored, self.before)
        steam_launch_txf.replace_config(self.path, self.after, restored, steam_running=lambda: False,
                                        recovery_proof=lambda path, old, new: self.proof(path, new, old))
        self.assertEqual(self.path.read_bytes(), self.before)


if __name__ == '__main__':
    unittest.main()
