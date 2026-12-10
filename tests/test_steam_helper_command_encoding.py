"""Exercise the actual Windows text pipe used to send Steam-helper commands."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_store_ping import load_peer_tracking


@unittest.skipUnless(os.name == 'nt', 'The Steam helper uses Windows .NET console streams')
class SteamHelperCommandEncodingTests(unittest.TestCase):
    def test_first_command_has_no_bom_and_stdout_bom_is_still_supported(self):
        compiler = Path(os.environ['WINDIR']) / 'Microsoft.NET' / 'Framework64' / 'v4.0.30319' / 'csc.exe'
        if not compiler.is_file():
            self.skipTest('Windows .NET Framework compiler is unavailable')
        with tempfile.TemporaryDirectory(prefix='steam-command-test-') as tmp:
            root = Path(tmp)
            source = root / 'Probe.cs'
            exe = root / 'Probe.exe'
            source.write_text(r'''
using System;
using System.Text;
class Probe {
    static int Main() {
        Console.OutputEncoding = new UTF8Encoding(false);
        var output = Console.OpenStandardOutput();
        var bom = new byte[] { 0xef, 0xbb, 0xbf };
        output.Write(bom, 0, bom.Length);
        output.Flush();
        string line = Console.In.ReadLine();
        Console.WriteLine(line == "private_endpoints_on" ? "accepted" : "rejected");
        return line == "private_endpoints_on" ? 0 : 1;
    }
}
''', encoding='utf-8')
            subprocess.run([str(compiler), '/nologo', '/target:exe', '/out:' + str(exe),
                            str(source)], check=True, capture_output=True)
            tracking = load_peer_tracking()
            process = tracking._start_steam_helper([str(exe)], root)
            try:
                process.stdin.write('private_endpoints_on\n')
                process.stdin.flush()
                self.assertEqual(process.stdout.readline().strip(), 'accepted')
                self.assertEqual(process.wait(timeout=5), 0)
            finally:
                process.stdin.close()
                process.stdout.close()
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == '__main__':
    unittest.main()
