"""Exercise the local site's PHP selection without starting a server."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


SITE = Path(__file__).resolve().parents[2] / 'Eldenring-PVP-WebSite'
RESOLVER = SITE / 'scripts' / 'resolve-local-php.ps1'
POWERSHELL = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'


@unittest.skipUnless(os.name == 'nt' and RESOLVER.is_file(), 'requires Windows and the local website')
class LocalPhpResolutionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='tracker-php-resolution-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.localappdata = self.root / 'local'
        self.site = self.root / 'site'
        platform = self.site / 'vendor' / 'composer' / 'platform_check.php'
        platform.parent.mkdir(parents=True)
        platform.write_text('<?php', encoding='utf-8')
        self.portable = self.localappdata / 'EldenWeb' / 'php-8.5.12' / 'php.exe'
        self.portable.parent.mkdir(parents=True)
        self.portable.touch()
        self.other = self.root / 'other' / 'php.exe'
        self.other.parent.mkdir(parents=True)
        self.other.touch()

    def resolve(self, *, accepted='', path='', cwd=None):
        script = r'''
Set-Location -LiteralPath $env:TEST_CWD
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
. $env:TEST_RESOLVER
$global:attempted = [Collections.Generic.List[string]]::new()
function Test-LocalPhpCompatibility {
    param([string] $Php, [string] $PlatformCheck)
    $global:attempted.Add($Php)
    return $Php -ieq $env:TEST_ACCEPTED
}
try { $selected = Resolve-LocalPhp -SiteRoot $env:TEST_SITE; $errorText = '' }
catch { $selected = ''; $errorText = $_.Exception.Message }
@{ selected = $selected; attempted = @($global:attempted); error = $errorText } | ConvertTo-Json -Compress
'''
        env = os.environ.copy()
        env.update(LOCALAPPDATA=str(self.localappdata), PATH=path, TEST_CWD=str(cwd or self.root),
                   TEST_RESOLVER=str(RESOLVER), TEST_SITE=str(self.site), TEST_ACCEPTED=str(accepted))
        completed = subprocess.run([str(POWERSHELL), '-NoProfile', '-Command', script],
                                   env=env, capture_output=True, text=True, encoding='utf-8', timeout=15, check=True)
        return json.loads(completed.stdout)

    def test_prefers_compatible_portable_php(self):
        result = self.resolve(accepted=self.portable, path=str(self.other.parent))
        self.assertEqual(result['selected'].casefold(), str(self.portable).casefold())
        self.assertEqual(len(result['attempted']), 1)

    def test_skips_incompatible_portable_and_uses_absolute_path_candidate(self):
        result = self.resolve(accepted=self.other, path=str(self.other.parent))
        self.assertEqual(result['selected'].casefold(), str(self.other).casefold())
        self.assertEqual(result['attempted'][0].casefold(), str(self.portable).casefold())

    def test_never_selects_current_directory_or_relative_path(self):
        relative = self.root / 'relative' / 'php.exe'
        relative.parent.mkdir()
        relative.touch()
        current = self.root / 'php.exe'
        current.touch()
        for candidate, path in ((current, str(self.root)), (relative, 'relative')):
            with self.subTest(candidate=candidate):
                result = self.resolve(accepted=candidate, path=path)
                self.assertEqual(result['selected'], '')
                self.assertNotIn(str(candidate).casefold(), [item.casefold() for item in result['attempted']])
                self.assertIn('introuvable ou incompatible', result['error'])

    def test_missing_composer_platform_check_has_a_separate_error(self):
        (self.site / 'vendor' / 'composer' / 'platform_check.php').unlink()
        result = self.resolve(accepted=self.portable)
        self.assertEqual(result['attempted'], [])
        self.assertIn('dépendances Composer', result['error'])

    def test_real_php_probe_accepts_compatible_and_rejects_failed_platform_check(self):
        php = Path(r'C:\php\php.exe')
        if not php.is_file():
            self.skipTest('local PHP is not installed')
        script = r'''
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new()
. $env:TEST_RESOLVER
$ok = Test-LocalPhpCompatibility -Php $env:TEST_PHP -PlatformCheck $env:TEST_PLATFORM
@{ ok = $ok } | ConvertTo-Json -Compress
'''
        platform = self.site / 'vendor' / 'composer' / 'platform_check.php'
        env = os.environ.copy()
        env.update(TEST_RESOLVER=str(RESOLVER), TEST_PHP=str(php), TEST_PLATFORM=str(platform))
        for content, expected in (("<?php\n", True), ("<?php\nexit(1);\n", False)):
            with self.subTest(expected=expected):
                platform.write_text(content, encoding='utf-8')
                result = subprocess.run([str(POWERSHELL), '-NoProfile', '-Command', script],
                                        env=env, capture_output=True, text=True, encoding='utf-8',
                                        timeout=15, check=True)
                self.assertEqual(json.loads(result.stdout)['ok'], expected)


if __name__ == '__main__':
    unittest.main()
