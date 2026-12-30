"""Exercise avatar capture with synthetic cards, real OCR and isolated profiles."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image
from pytesseract import pytesseract

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from application import character_profiles, profile_capture, profile_han, profile_hangul
from application.runtime_paths import RESOURCE_DIR, tesseract_path
from tests.test_character_profiles import character, decrypt, encrypt, save
from tests.test_profile_capture import FONTS as WINDOWS_FONTS, character_card


SAMPLES = {
    'frafr': ('Éloïse', 'François', 'Clément'),
    'engus': ('Morgan', 'Knight', 'Raven'),
    'deude': ('Jürgen', 'König', 'Größe'),
    'itait': ('Giulia', 'Niccolò', 'Città'),
    'spaes': ('Iñigo', 'León', 'Ángel'),
    'spaar': ('Muñoz', 'Lucía', 'Héctor'),
    'porbr': ('João', 'Conceição', 'Falcão'),
    'polpl': ('Łukasz', 'Zofia', 'Świt'),
    'rusru': ('Волк', 'Алексей', 'Светлана'),
    'jpnjp': ('宮本武蔵', '雪月花', 'さくら'),
    'korkr': ('기사', '달빛', '검은늑대'),
    'zhocn': ('剑客', '小龙', '黑骑士'),
    'zhotw': ('劍客', '小龍', '黑騎士'),
    'thath': ('อรุณ', 'ดวงดาว', 'นักรบ'),
    'araae': ('فارس', 'نور', 'سيف'),
}
# Keep the input pixels identical when testing the reader without Malgun Gothic.
KOREAN_FONT = profile_hangul._FONT if profile_hangul._FONT.is_file() else profile_hangul.BUNDLED_FONT
FONTS = {'jpn': 'YuGothM.ttc', 'kor': KOREAN_FONT, 'chi_sim': 'msyh.ttc',
         'chi_tra': 'msjh.ttc', 'tha': 'tahoma.ttf'}
MIXED_WORDS = {'jpnjp': ('さくら', '雪月花', 'カイ'), 'korkr': SAMPLES['korkr']}
MIXED_PATTERNS = ('Luna{}', '{}Luna', 'Luna {}', '{} Luna', 'Dark{}X')
OTHER_MIXED = ('zhocn', 'zhotw', 'rusru', 'araae', 'thath')


def check(path, name, model, font, *, selected_name=None):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE tabel_user (id INTEGER PRIMARY KEY, name, base64, userLevel, victory, defeat, combats)')
        db.execute('INSERT INTO tabel_user (id) VALUES (1)')
    if selected_name is None:
        summary = save(character(name=name, level=150))
    else:
        assert selected_name != name
        summary = save(character(name=selected_name, level=150), character(slot=1, name=name, level=150))
    selected = character_profiles.select(path, summary, 0)
    expected = character_profiles.selected(path)['name']
    profile = profile_capture.read(character_card(name, font), model, expected_name=expected)
    assert profile and (profile['name'], profile['level']) == (name, 150), 'name or level mismatch'
    if selected_name is not None:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            try:
                character_profiles.save_captured_avatar(db, selected, profile)
            except character_profiles.CharacterProfileError as error:
                if error.code != 'captured_character_mismatch':
                    raise
            else:
                raise AssertionError('avatar assigned to the wrong character')
            assert not character_profiles.avatar_for(db, selected), 'unexpected stored avatar'
        return
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        character_profiles.save_captured_avatar(db, selected, profile)
    with closing(sqlite3.connect(path)) as db:
        avatar = character_profiles.avatar_for(db, selected)
    assert avatar == profile['avatar'], 'avatar mismatch'
    with Image.open(BytesIO(base64.b64decode(avatar))) as image:
        assert image.format == 'JPEG' and image.getpixel((260, 115))[0] > 140, 'wrong portrait area'


def mixed_five_cases():
    """75 correct selections, 30 opposite Chinese forms, 60 different spacings."""
    for source in OTHER_MIXED:
        for i, pattern in enumerate(MIXED_PATTERNS):
            for j, word in enumerate(SAMPLES[source]):
                name = pattern.format(word)
                yield source, 'with space' if ' ' in name else 'no space', name, None
                if source in ('zhocn', 'zhotw'):
                    other = 'zhotw' if source == 'zhocn' else 'zhocn'
                    yield source, 'other Chinese form', name, pattern.format(SAMPLES[other][j])
                if i < 4:
                    yield source, 'other spacing', name, MIXED_PATTERNS[(i + 2) % 4].format(word)


def main(without_malgun=False, all_game_languages=False, mixed=False, mixed_five=False,
         without_windows_chinese=False, render_bundled_chinese=False):
    # Read the actual game-to-model mapping without starting Flask or loading user settings.
    with patch.dict(sys.modules, {'application.init': SimpleNamespace(database_setting=':memory:')}):
        from application.game_language import LANGUAGES
    assert LANGUAGES.keys() == SAMPLES.keys()
    fonts = FONTS.copy()
    for model in ('chi_sim', 'chi_tra'):
        # Preserve the original pixels for a direct comparison, or generate
        # the cards entirely from the bundled font on a PC without these fonts.
        if render_bundled_chinese or not (WINDOWS_FONTS / fonts[model]).is_file():
            fonts[model] = profile_han.BUNDLED_FONT
    if without_windows_chinese:
        assert profile_han.BUNDLED_FONT.is_file()
        print('Chinese reference: bundled only. Card fonts:',
              *(Path(fonts[model]).name for model in ('chi_sim', 'chi_tra')), flush=True)

    def run(case):
        game, source, index, name, selected_name = case
        # The source controls the rendered pixels only. The reader receives
        # the configured game model and the name from the selected save slot.
        font = 'arial.ttf' if name.isascii() else fonts.get(LANGUAGES[source][1], 'arial.ttf')
        try:
            check(Path(root) / f'{game}-{source}-{index}.db', name, LANGUAGES[game][1], font,
                  selected_name=selected_name)
        except (AssertionError, character_profiles.CharacterProfileError) as error:
            print(game, source, index, error, flush=True)
            return False
        return True

    if mixed_five:
        games = LANGUAGES if all_game_languages else ('engus',)
        groups = {}
        for game in games:
            for index, (source, kind, name, wrong) in enumerate(mixed_five_cases()):
                label = f'{game} / {source} / {kind}'
                groups.setdefault(label, []).append((game, source, index, name, wrong))
    elif mixed:
        samples = {source: [pattern.format(word) for pattern in MIXED_PATTERNS for word in words]
                   for source, words in MIXED_WORDS.items()}
        games = LANGUAGES if all_game_languages else ('engus',)
        groups = {f'{game} / {source}': [(game, source, i, name, None) for i, name in enumerate(names)]
                  for game in games for source, names in samples.items()}
    else:
        groups = {'original': []}
        for source, words in SAMPLES.items():
            for game in (LANGUAGES if all_game_languages else (source,)):
                label = 'original' if source == game else game
                groups.setdefault(label, []).extend((game, source, i, name, None)
                                                     for i, name in enumerate(('Luna', *words)))
    total = passed = 0
    with tempfile.TemporaryDirectory() as root, \
            patch.object(profile_han, '_FONTS', Path(root) / 'absent' if without_windows_chinese else profile_han._FONTS), \
            patch.object(profile_hangul, '_FONT', Path(root) / 'absent.ttf' if without_malgun else profile_hangul._FONT), \
            patch.dict(os.environ, {'APPDATA': root, 'LOCALAPPDATA': root, 'OMP_THREAD_LIMIT': '1',
                                    'TESSDATA_PREFIX': str(RESOURCE_DIR / 'locales/tessdata')}), \
            patch.object(pytesseract, 'tesseract_cmd', tesseract_path()), \
            patch.object(character_profiles, '_encrypt', encrypt), patch.object(character_profiles, '_decrypt', decrypt), \
            ThreadPoolExecutor(max_workers=4) as pool:
        assert {model for _, model in LANGUAGES.values()} <= set(pytesseract.get_languages())
        for label, cases in groups.items():
            successes = sum(pool.map(run, cases))
            print(f'{label}  {successes}/{len(cases)}', flush=True)
            total += len(cases)
            passed += successes
    print(f'{passed}/{total}')
    return int(passed != total)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--without-malgun', action='store_true', help='Hide the Windows font from the OCR reader')
    parser.add_argument('--without-windows-chinese', action='store_true', help='Hide Windows Chinese fonts from the OCR reader')
    parser.add_argument('--render-bundled-chinese', action='store_true', help='Draw Chinese test cards with Noto Sans CJK SC')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--mixed', action='store_true', help='Use 30 Latin/Japanese and Latin/Korean names in English')
    group.add_argument('--mixed-five', action='store_true', help='Check 75 mixed names and 90 wrong selections')
    parser.add_argument('--all-game-languages', action='store_true', help='Replay each card in all 15 locales')
    sys.exit(main(**vars(parser.parse_args())))
