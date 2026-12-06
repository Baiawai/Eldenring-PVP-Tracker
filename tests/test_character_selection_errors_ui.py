"""Known character selection failures must not be hidden behind a generic error."""
import importlib.util
import json
import os
from pathlib import Path
import unittest

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


ROOT = Path(__file__).resolve().parents[1]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


@unittest.skipUnless(CHROME.is_file() and sync_playwright and importlib.util.find_spec('playwright'),
                     'Google Chrome and Playwright are required')
class CharacterSelectionErrorsUiTests(unittest.TestCase):
    def test_known_selection_errors_use_translated_actionable_messages(self):
        codes = {
            'tracking_running': 'busy',
            'legacy_association_required': 'confirm_legacy',
            'legacy_scores_unreadable': 'legacy_profile_unreadable',
            'profile_unreadable': 'legacy_profile_unreadable',
            'invalid_statistics': 'legacy_profile_unreadable',
            'active_match': 'legacy_active_match',
            'slot_unavailable': 'stale',
            'unknown_character': 'stale',
            'invalid_save': 'stale',
            'invalid_account': 'stale',
            'account_mismatch': 'stale',
            'legacy_auto_match_changed': 'stale',
            'unexpected_error': 'select_error',
        }
        packs = json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
            try:
                page = browser.new_page(viewport={'width': 1280, 'height': 720})
                page.set_content('<!doctype html><html lang="fr"><body><div class="app-header"></div></body></html>')
                page.add_style_tag(path=str(ROOT / 'static/character-selection.css'))
                page.add_script_tag(path=str(ROOT / 'static/ui-packs.js'))
                page.add_script_tag(path=str(ROOT / 'static/character-selection.js'))
                page.evaluate('''() => {
                    window.calls = 0;
                    window.uiT = (key, fallback) => (window.ELDEN_UI_PACKS[window.testLanguage]?.modern || {})[key] || fallback;
                    const state = {state:'ready', account_id:'76561197960265730', snapshot_token:'fixture',
                        requires_selection:true, selected:null, legacy_association_required:false,
                        characters:[{slot_index:0,name:'Fictif',level:42,candidates:[]}]};
                    TrackerCharacterSelection.mount({api:{status:async()=>structuredClone(state),
                        select:async()=>{window.calls++; const error=new Error('fixture'); error.code=window.testCode; throw error;}}});
                }''')
                page.wait_for_selector('.character-card input')
                page.locator('.character-card input').first.check()
                button = page.locator('.character-dialog-submit')
                status = page.locator('.character-dialog-status')
                call_count = 0
                for language, pack in packs.items():
                    page.evaluate('''language => {window.testLanguage=language;
                        document.dispatchEvent(new Event('ui-language-change'));}''', language)
                    for code, label in codes.items():
                        page.evaluate('(code) => {window.testCode=code;}', code)
                        button.click()
                        call_count += 1
                        page.wait_for_function('(expected) => window.calls === expected', arg=call_count)
                        expected = pack['modern']['character_select_' + label]
                        page.wait_for_function('(expected) => document.querySelector(".character-dialog-status").textContent === expected', arg=expected)
                        self.assertEqual(status.inner_text(), expected, (language, code))
            finally:
                browser.close()


if __name__ == '__main__':
    unittest.main()
