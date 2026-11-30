"""Exercise the explicit old-name confirmation with synthetic profiles only."""
import os
import json
from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[2]
CHROME = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Google/Chrome/Application/chrome.exe'


def main():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=str(CHROME), headless=True)
        try:
            for width in (320, 1280):
                page = browser.new_page(viewport={'width': width, 'height': 700})
                page.set_content('<!doctype html><html lang="fr"><body><div class="app-header"></div></body></html>')
                page.add_style_tag(content=(ROOT / 'static/character-selection.css').read_text(encoding='utf-8'))
                page.add_script_tag(content=(ROOT / 'static/ui-packs.js').read_text(encoding='utf-8'))
                page.add_script_tag(content=(ROOT / 'static/character-selection.js').read_text(encoding='utf-8'))
                page.evaluate('''() => {
                    window.calls = [];
                    const state = {state:'ready', account_id:'76561197960265730', snapshot_token:'fixture',
                        selected:null, requires_selection:true, legacy_association_required:true,
                        characters:[{slot_index:0,name:'Nouveau pseudo',level:42,candidates:[]},
                                    {slot_index:1,name:'Autre personnage',level:50,candidates:[]}]};
                    window.picker = TrackerCharacterSelection.mount({api:{status:async () => state,
                        select:async payload => {
                            window.calls.push(payload);
                            if (!payload.confirm_legacy_rename || payload.legacy_name_confirmation !== '<img src=x onerror=alert(1)>') {
                                const error = new Error('mismatch'); error.code = 'legacy_name_mismatch';
                                error.legacyName = '<img src=x onerror=alert(1)>'; throw error;
                            }
                            return {success:true,status:{...state,selected:{id:'fixture'},requires_selection:false,legacy_association_required:false}};
                        }}});
                }''')
                page.wait_for_selector('.character-card')
                page.locator('.character-card input').first.check()
                page.locator('#character-confirm-legacy').check()
                page.locator('.character-dialog-submit').click()
                field = page.locator('#character-legacy-rename-name')
                field.wait_for(state='visible')
                assert page.locator('.character-legacy-stored-name').inner_text() == '<img src=x onerror=alert(1)>'
                assert page.locator('.character-legacy-stored-name img').count() == 0
                assert field.input_value() == ''
                assert page.locator('.character-dialog-submit').is_disabled()
                packs = json.loads((ROOT / 'application/locales/ui_packs.json').read_text(encoding='utf-8'))
                page.evaluate('''() => { window.uiT = (key, fallback) =>
                    (window.ELDEN_UI_PACKS[window.testLanguage]?.modern || {})[key] || fallback; }''')
                for language, pack in packs.items():
                    page.evaluate('''language => { window.testLanguage = language;
                        document.dispatchEvent(new Event('ui-language-change')); }''', language)
                    assert page.locator('.character-legacy-rename-name span').inner_text() == pack['modern']['character_select_legacy_rename_name']
                    assert page.locator('#character-confirm-legacy-rename + span').inner_text() == pack['modern']['character_select_legacy_rename_confirm']
                page.evaluate('''() => { delete window.uiT; document.documentElement.lang = 'fr';
                    document.dispatchEvent(new Event('ui-language-change')); }''')
                field.fill('Faux pseudo')
                page.locator('#character-confirm-legacy-rename').check()
                page.locator('.character-dialog-submit').click()
                assert page.locator('.character-dialog').is_visible()
                field.fill('<img src=x onerror=alert(1)>')
                assert not page.locator('#character-confirm-legacy-rename').is_checked()
                page.locator('#character-confirm-legacy-rename').check()
                # A slot change discards the additional consent and old name.
                page.locator('.character-card input').nth(1).check()
                assert page.locator('#character-legacy-rename-name').count() == 0
                assert not page.locator('#character-confirm-legacy').is_checked()
                page.locator('.character-card input').first.check()
                page.locator('#character-confirm-legacy').check()
                page.locator('.character-dialog-submit').click()
                field.wait_for(state='visible')
                field.fill('<img src=x onerror=alert(1)>')
                page.locator('#character-confirm-legacy-rename').check()
                page.locator('.character-dialog-submit').click()
                page.wait_for_function("() => !document.querySelector('.character-dialog').open")
                payload = page.evaluate('window.calls.at(-1)')
                assert payload['confirm_legacy_rename'] is True
                assert payload['legacy_name_confirmation'] == '<img src=x onerror=alert(1)>'
                assert payload['associate_legacy'] is True and payload['slot_index'] == 0
                assert payload['snapshot_token'] == 'fixture'
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.close()
        finally:
            browser.close()


if __name__ == '__main__':
    main()
