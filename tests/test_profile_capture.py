"""Validate a proposed character card without storing screenshots or profiles."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from application import profile_capture, profile_glyphs, profile_han, profile_hangul
from application.runtime_paths import RESOURCE_DIR, tesseract_path


FONTS = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'


def character_card(name, font_file, size=26):
    """Synthetic 1080p card with the name centred vertically in its field."""
    image = Image.new('RGB', (1920, 1080), (28, 27, 22))
    draw = ImageDraw.Draw(image)
    ink = (227, 222, 205)
    digits = ImageFont.truetype(str(FONTS / 'arial.ttf'), 24)
    font = ImageFont.truetype(str(FONTS / font_file), size)
    left, top, _, bottom = draw.textbbox((0, 0), name, font=font)
    draw.text((490 - left, 398 - (top + bottom) // 2), name, font=font, fill=ink)
    draw.text((677, 473), '150', font=digits, fill=ink, anchor='rm')
    draw.text((919, 473), '12:34:56', font=digits, fill=ink, anchor='rm')
    draw.rectangle((965, 370, 1480, 642), fill=(83, 75, 60))
    draw.ellipse((1140, 395, 1300, 555), fill=(165, 145, 129))
    return image


class ProfileCaptureTests(unittest.TestCase):
    def setUp(self):
        self.image = Image.new('RGB', (1920, 1080), 'black')

    def test_recognizes_a_unicode_name_level_and_image(self):
        with patch.object(profile_capture.pytesseract, 'image_to_string', side_effect=['12:34:56', '勇者', '150']) as ocr:
            result = profile_capture.read(self.image, 'jpn')
        self.assertEqual((result['name'], result['level']), ('勇者', 150))
        self.assertTrue(result['avatar'])
        self.assertEqual(ocr.call_args_list[1].kwargs['lang'], 'jpn+eng')

    def test_selected_name_guides_only_the_name_model(self):
        ImageDraw.Draw(self.image).rectangle((490, 389, 570, 405), fill='white')
        samples = (
            ('ara', 'Morgan', 'eng'), ('eng', 'Éloïse', 'fra'), ('rus', 'Größe', 'deu'),
            ('kor', 'Niccolò', 'ita'), ('jpn', 'Iñigo', 'spa'), ('tha', 'Muñoz', 'spa'),
            ('chi_sim', 'João', 'por'), ('ita', 'Łukasz', 'pol'), ('spa', 'Волк', 'rus'),
            ('eng', 'さくら', 'jpn'), ('eng', '검은늑대', 'kor'), ('fra', '小龙', 'chi_sim'),
            ('pol', '小龍', 'chi_tra'), ('deu', 'อรุณ', 'tha'), ('por', 'نور', 'ara'),
        )
        for game, name, model in samples:
            reads = [name, name] if model in ('chi_sim', 'chi_tra') else [name]
            with self.subTest(game=game, name=name), patch.object(profile_capture.pytesseract, 'image_to_string',
                    side_effect=['12:34:56', *reads, '150']) as ocr:
                result = profile_capture.read(self.image, game, expected_name=name)
                self.assertEqual((result['name'], result['level']), (name, 150))
                elapsed, *nicknames, level = [call.kwargs['lang'] for call in ocr.call_args_list]
                self.assertEqual((elapsed, level), ('eng', 'eng'))
                for nickname in nicknames:
                    self.assertIn(model, nickname.split('+'))

    def test_conflicting_chinese_readings_without_visual_evidence_are_rejected(self):
        ImageDraw.Draw(self.image).rectangle((490, 389, 535, 412), fill='white')
        region = self.image.crop((480, 380, 941, 417))
        for selected in ('剑客', '劍客'):
            with self.subTest(selected=selected), patch.object(profile_capture, '_ocr_name',
                    side_effect=['剑客', '劍客']) as ocr, patch.object(profile_han, '_FONTS', RESOURCE_DIR / 'missing'):
                self.assertEqual(profile_capture._read_name(region, 'eng', selected), '')
                self.assertEqual(ocr.call_count, 2)

    def test_bundled_han_font_distinguishes_both_forms_without_windows_fonts(self):
        font = ImageFont.truetype(str(profile_han.BUNDLED_FONT), 26)
        self.assertEqual(font.getname(), ('Noto Sans CJK SC', 'Regular'))
        with patch.object(profile_han, '_FONTS', RESOURCE_DIR / 'missing'):
            for a, b in (('剑客', '劍客'), ('小龙', '小龍'), ('黑骑士', '黑騎士')):
                for visible in (a, b):
                    with self.subTest(visible=visible):
                        region = Image.new('L', (160, 44), color=18)
                        ImageDraw.Draw(region).text((8, 2), visible, font=font, fill=219)
                        self.assertEqual(profile_han.resolve(region, a, b), visible)
                        self.assertEqual(profile_han.resolve(region, b, a), visible)

    def test_no_han_font_or_inconsistent_characters_cannot_decide_a_conflict(self):
        font = ImageFont.truetype(str(profile_han.BUNDLED_FONT), 26)
        region = Image.new('L', (160, 44), color=18)
        ImageDraw.Draw(region).text((8, 2), '剑龍', font=font, fill=219)
        with patch.object(profile_han, '_FONTS', RESOURCE_DIR / 'missing'):
            # Each OCR result is wrong in a different cell.
            self.assertEqual(profile_han.resolve(region, '剑龙', '劍龍', verify=True), '')
            for path in (RESOURCE_DIR / 'missing.otf', Path(__file__)):
                with self.subTest(path=path), patch.object(profile_han, 'BUNDLED_FONT', path):
                    self.assertEqual(profile_han.resolve(region, '剑龍', '劍龍'), '')

    @unittest.skipUnless((FONTS / 'simsun.ttc').is_file(), 'SimSun unavailable')
    def test_bundled_han_comparison_distinguishes_small_serif_text(self):
        font = ImageFont.truetype(str(FONTS / 'simsun.ttc'), 22)
        for visible in ('黑骑士', '黑騎士'):
            region = Image.new('L', (160, 44), color=18)
            ImageDraw.Draw(region).text((8, 2), visible, font=font, fill=219)
            with self.subTest(visible=visible), patch.object(profile_han, '_FONTS', RESOURCE_DIR / 'missing'):
                self.assertEqual(profile_han.resolve(region, '黑骑士', '黑騎士'), visible)

    @unittest.skipUnless((FONTS / 'msyh.ttc').is_file() and (FONTS / 'arial.ttf').is_file(),
                         'Microsoft YaHei or Arial unavailable')
    def test_mixed_chinese_uses_bundled_font_for_disputed_game_glyphs(self):
        for pattern in ('Luna{}', '{}Luna', 'Luna {}', '{} Luna', 'Dark{}X'):
            visible, other = pattern.format('剑客'), pattern.format('劍客')
            region = profile_capture._crop(character_card(visible, 'msyh.ttc'), (.25, .352, .49, .386))
            for selected in (visible, other):
                with self.subTest(selected=selected), patch.object(profile_han, '_FONTS', RESOURCE_DIR / 'missing'), \
                        patch.object(profile_capture, '_ocr_name', side_effect=['剑客', '劍客']), \
                        patch.object(profile_capture, '_read_latin_run', side_effect=['Dark', 'X'] if 'Dark' in pattern else ['Luna']):
                    self.assertEqual(profile_capture._read_name(region, 'eng', selected), visible)

    @unittest.skipUnless((FONTS / 'msjh.ttc').is_file() and (FONTS / 'arial.ttf').is_file(),
                         'Chinese test font or Arial unavailable')
    def test_chinese_strokes_can_contradict_two_matching_ocr_results(self):
        image = character_card('剑客', 'msjh.ttc')
        region = profile_capture._crop(image, (.25, .352, .49, .386))
        for selected in ('剑客', '劍客'):
            for retry, expected in ((['剑客', '劍客'], '剑客'), (['劍客', '劍客'], '')):
                with self.subTest(selected=selected, retry=retry), patch.object(
                        profile_capture, '_ocr_name', side_effect=['劍客', '劍客', *retry, *retry]) as ocr:
                    self.assertEqual(profile_capture._read_name(region, 'eng', selected), expected)
                    self.assertEqual([c.args[1] for c in ocr.call_args_list[-2:]], ['chi_sim', 'chi_tra'])

    @unittest.skipUnless(Path(tesseract_path()).is_file() and (FONTS / 'arial.ttf').is_file(),
                         'Tesseract or Arial unavailable')
    def test_chinese_font_does_not_determine_the_writing_system(self):
        samples = (('Luna剑客', 'Luna劍客', 'msjh.ttc', 26), ('Luna劍客', 'Luna剑客', 'msyh.ttc', 22),
                   ('Luna小龙', 'Luna小龍', 'msjh.ttc', 22), ('Luna小龍', 'Luna小龙', 'simsun.ttc', 26),
                   ('Luna黑騎士', 'Luna黑骑士', 'msyh.ttc', 26))
        with patch.dict(os.environ, {'TESSDATA_PREFIX': str(RESOURCE_DIR / 'locales/tessdata')}), \
                patch.object(profile_capture.pytesseract.pytesseract, 'tesseract_cmd', tesseract_path()):
            for visible, selected, font, size in samples:
                with self.subTest(visible=visible, font=font, size=size):
                    if not (FONTS / font).is_file():
                        self.skipTest(f'{font} unavailable')
                    image = character_card(visible, font, size)
                    region = profile_capture._crop(image, (.25, .352, .49, .386))
                    self.assertEqual(profile_capture._read_name(region, 'eng', selected), visible)

    @unittest.skipUnless(Path(tesseract_path()).is_file() and (FONTS / 'arial.ttf').is_file(),
                         'Tesseract or Arial unavailable')
    def test_mixed_ocr_reads_the_screen_with_an_incorrect_selection(self):
        samples = (('Dark黑騎士X', 'Dark黑骑士X', 'msjh.ttc'), ('Luna黑骑士', 'Luna黑騎士', 'msyh.ttc'),
                   ('LunaВолк', 'LenaВолк', 'arial.ttf'), ('นักรบ Luna', 'นักรบLuna', 'tahoma.ttf'),
                   ('فارسLuna', 'نورLuna', 'arial.ttf'), ('Luna نور', 'Lunaنور', 'arial.ttf'))
        with patch.dict(os.environ, {'TESSDATA_PREFIX': str(RESOURCE_DIR / 'locales/tessdata')}), \
                patch.object(profile_capture.pytesseract.pytesseract, 'tesseract_cmd', tesseract_path()):
            for visible, selected, font in samples:
                with self.subTest(visible=visible, selected=selected):
                    if not (FONTS / font).is_file():
                        self.skipTest(f'{font} unavailable')
                    image = character_card(visible, font)
                    region = profile_capture._crop(image, (.25, .352, .49, .386))
                    self.assertEqual(profile_capture._read_name(region, 'eng', selected), visible)

    def test_shared_characters_do_not_force_the_selected_spelling(self):
        region = Image.new('L', (460, 36), 'black')
        ImageDraw.Draw(region).rectangle((10, 9, 90, 25), fill='white')
        for expected, visible, models in (('劍客', '剑客', {'chi_sim', 'chi_tra', 'jpn'}),
                                          ('Città', 'Citta', {'ita', 'fra'})):
            with self.subTest(expected=expected), patch.object(profile_capture, '_ocr_name',
                    return_value=visible) as ocr:
                self.assertEqual(profile_capture._read_name(region, 'eng', expected), visible)
                self.assertTrue(models.issubset(ocr.call_args.args[1].split('+')))

    def test_model_selection_normalizes_decomposed_accents(self):
        with patch.object(profile_capture, '_ocr_name', return_value='Éloïse') as ocr:
            name = profile_capture._read_name(Image.new('L', (460, 36)), 'eng', 'E\u0301loi\u0308se')
        self.assertEqual(name, 'Éloïse')
        self.assertEqual(ocr.call_args.args[1], 'fra+eng')

    @unittest.skipUnless(Path(tesseract_path()).is_file() and (FONTS / 'arial.ttf').is_file(),
                         'Tesseract or Arial unavailable')
    def test_english_game_with_japanese_and_korean_names(self):
        with patch.dict(os.environ, {'TESSDATA_PREFIX': str(RESOURCE_DIR / 'locales/tessdata')}), \
                patch.object(profile_capture.pytesseract.pytesseract, 'tesseract_cmd', tesseract_path()), \
                patch.object(profile_hangul, '_FONT', RESOURCE_DIR / 'missing-font.ttf'):
            for name, font in (('검은늑대', profile_hangul.BUNDLED_FONT), ('宮本武蔵', FONTS / 'YuGothM.ttc')):
                with self.subTest(name=name):
                    if not font.is_file():
                        self.skipTest(f'{font.name} unavailable')
                    result = profile_capture.read(character_card(name, font), 'eng', expected_name=name)
                    self.assertIsNotNone(result)
                    self.assertEqual((result['name'], result['level']), (name, 150))

    @unittest.skipUnless((FONTS / 'arial.ttf').is_file(), 'Arial unavailable')
    def test_mixed_script_boundaries_and_spaces_come_from_the_image(self):
        samples = (
            ('Luna기사', [(False, False), (False, True)]),
            ('Luna 기사', [(False, False), (True, True)]),
            ('기사 Luna', [(False, True), (True, False)]),
            ('Dark검은늑대X', [(False, False), (False, True), (False, False)]),
            ('Luna기사 Luna', [(False, False), (False, True), (True, False)]),
            ('기사Hero달빛', [(False, True), (False, False), (False, True)]),
            ('Knight달빛', [(False, False), (False, True)]),
            ('Player1달빛', [(False, False), (False, True)]),
        )
        for font in (profile_hangul.BUNDLED_FONT, FONTS / 'malgun.ttf'):
            if not font.is_file():
                continue
            for name, expected in samples:
                with self.subTest(name=name, font=font.name):
                    region = profile_capture._crop(character_card(name, font), (.25, .352, .49, .386))
                    runs = profile_hangul.split_mixed(region)
                    self.assertIsNotNone(runs)
                    self.assertEqual([(space, korean) for space, korean, _ in runs], expected)
        self.assertIsNone(profile_hangul.split_mixed(Image.new('L', (460, 36))))

    @unittest.skipUnless((FONTS / 'arial.ttf').is_file(), 'Arial unavailable')
    def test_extra_space_in_mixed_name_cannot_be_collapsed_to_match_the_selection(self):
        for visible, selected in (('Luna  기사', 'Luna 기사'), ('기사  Luna', '기사 Luna')):
            with self.subTest(visible=visible), patch.object(profile_capture, '_ocr_name') as ocr:
                image = character_card(visible, profile_hangul.BUNDLED_FONT)
                region = profile_capture._crop(image, (.25, .352, .49, .386))
                self.assertEqual(profile_capture._read_name(region, 'eng', selected), '')
                ocr.assert_not_called()

    @unittest.skipUnless(Path(tesseract_path()).is_file() and (FONTS / 'arial.ttf').is_file(),
                         'Tesseract or Arial unavailable')
    def test_mixed_korean_reads_visible_letters_and_spaces_without_malgun(self):
        samples = (('Dark검은늑대X', 'Dark검은늑대X'), ('Dark기사x', 'Dark기사X'),
                   ('Luna 기사', 'Luna기사'), ('Luna기사', 'Luna 기사'), ('달빛Luna', '달빛Lena'))
        with patch.dict(os.environ, {'TESSDATA_PREFIX': str(RESOURCE_DIR / 'locales/tessdata')}), \
                patch.object(profile_capture.pytesseract.pytesseract, 'tesseract_cmd', tesseract_path()), \
                patch.object(profile_hangul, '_FONT', RESOURCE_DIR / 'missing-font.ttf'):
            for visible, selected in samples:
                with self.subTest(visible=visible, selected=selected):
                    image = character_card(visible, profile_hangul.BUNDLED_FONT)
                    region = profile_capture._crop(image, (.25, .352, .49, .386))
                    self.assertEqual(profile_capture._read_name(region, 'eng', selected), visible)

    @unittest.skipUnless(Path(tesseract_path()).is_file() and (FONTS / 'YuGothM.ttc').is_file()
                         and (FONTS / 'arial.ttf').is_file(), 'Tesseract or Japanese test font unavailable')
    def test_short_kanji_names_with_real_ocr(self):
        digits = ImageFont.truetype(str(FONTS / 'arial.ttf'), 24)
        japanese = ImageFont.truetype(str(FONTS / 'YuGothM.ttc'), 26)
        with patch.dict(os.environ, {'TESSDATA_PREFIX': str(RESOURCE_DIR / 'locales/tessdata')}), \
                patch.object(profile_capture.pytesseract.pytesseract, 'tesseract_cmd', tesseract_path()):
            for name in ('宮本武蔵', '雪月花'):
                with self.subTest(name=name):
                    image = Image.new('RGB', (1920, 1080), (28, 27, 22))
                    draw = ImageDraw.Draw(image)
                    ink = (227, 222, 205)
                    draw.text((490, 398), name, font=japanese, fill=ink, anchor='lm')
                    draw.text((677, 473), '150', font=digits, fill=ink, anchor='rm')
                    draw.text((919, 473), '12:34:56', font=digits, fill=ink, anchor='rm')
                    result = profile_capture.read(image, 'jpn')
                    self.assertIsNotNone(result)
                    self.assertEqual((result['name'], result['level']), (name, 150))
                    self.assertTrue(result['avatar'])

    @unittest.skipUnless(Path(tesseract_path()).is_file() and (FONTS / 'arial.ttf').is_file(),
                         'Tesseract or Arial unavailable')
    def test_korean_chinese_and_thai_profiles_with_real_ocr(self):
        samples = (('kor', profile_hangul.BUNDLED_FONT, '검은늑대', 26),
                   ('chi_sim', 'msyh.ttc', '黑骑士', 26), ('chi_tra', 'msjh.ttc', '黑騎士', 26),
                   ('tha', 'arial.ttf', 'Luna', 26), ('tha', 'arial.ttf', 'Luna', 28),
                   ('tha', 'tahoma.ttf', 'อรุณ', 26))
        with patch.dict(os.environ, {'TESSDATA_PREFIX': str(RESOURCE_DIR / 'locales/tessdata')}), \
                patch.object(profile_capture.pytesseract.pytesseract, 'tesseract_cmd', tesseract_path()):
            for language, font, name, size in samples:
                with self.subTest(language=language, name=name, size=size):
                    if language != 'kor' and not (FONTS / font).is_file():
                        self.skipTest(f'{font} unavailable')
                    result = profile_capture.read(character_card(name, font, size), language, expected_name=name)
                    self.assertIsNotNone(result)
                    self.assertEqual((result['name'], result['level']), (name, 150))
                    self.assertTrue(result['avatar'])

    def test_thai_ascii_attempt_does_not_replace_the_visible_name(self):
        with patch.object(profile_capture.pytesseract, 'image_to_string',
                          side_effect=['12:34:56', 'Other', 'อรุณ', '150']) as ocr:
            result = profile_capture.read(self.image, 'tha', expected_name='Luna')
        self.assertEqual([call.kwargs['lang'] for call in ocr.call_args_list[1:3]], ['eng', 'tha+eng'])
        self.assertEqual(result['name'], 'อรุณ')

    @unittest.skipUnless((FONTS / 'malgun.ttf').is_file() and (FONTS / 'arial.ttf').is_file(),
                         'Korean test font or Arial unavailable')
    def test_hangul_fallback_distinguishes_similar_syllables_without_using_the_selection(self):
        for name in ('검은늑대', '검은능대', '검은득대'):
            with self.subTest(name=name), patch.object(profile_capture.pytesseract, 'image_to_string',
                    side_effect=['12:34:56', 'Unreadable', '', '150']):
                result = profile_capture.read(character_card(name, 'malgun.ttf'), 'kor', expected_name='검은늑대')
                self.assertEqual(result['name'], name)

    @unittest.skipUnless((FONTS / 'arial.ttf').is_file(), 'Arial unavailable')
    def test_bundled_hangul_reader_does_not_need_the_windows_font(self):
        # Render the same words before making Malgun unavailable to the reader.
        fonts = [profile_hangul.BUNDLED_FONT]
        if (FONTS / 'malgun.ttf').is_file():
            fonts.append('malgun.ttf')
        for font in fonts:
            for name in ('검은늑대', '검은능대', '검은득대', '검은 늑대'):
                with self.subTest(font=font, name=name):
                    image = character_card(name, font)
                    region = profile_capture._crop(image, (.25, .352, .49, .386))
                    with patch.object(profile_hangul, '_FONT', RESOURCE_DIR / 'missing-font.ttf'):
                        self.assertEqual(profile_hangul.read(region), None if ' ' in name else name)

    def test_hangul_fallback_abstains_on_missing_font_or_ambiguous_glyphs(self):
        with patch.object(profile_hangul, '_FONT', RESOURCE_DIR / 'missing-font.ttf'), \
                patch.object(profile_hangul, '_references') as references:
            self.assertIsNone(profile_hangul.read(self.image))
            references.assert_not_called()
            ImageDraw.Draw(self.image).rectangle((490, 389, 510, 409), fill='white')
            region = self.image.crop((480, 380, 941, 417))
            references.side_effect = OSError('font unavailable')
            self.assertIsNone(profile_hangul.read(region))
            references.assert_called_once()
            references.side_effect = None
            features = profile_glyphs.stroke_features(np.asarray(region.convert('L')))
            references.return_value = np.stack([features, features])
            self.assertIsNone(profile_hangul.read(region))

    def test_japanese_retry_reads_the_original_line_and_never_copies_the_selection(self):
        ImageDraw.Draw(self.image).rectangle((490, 389, 570, 405), fill='white')
        for retry in ('Sakura', 'Other', ''):
            with self.subTest(retry=retry), patch.object(profile_capture.pytesseract, 'image_to_string',
                    side_effect=['12:34:56', 'Sakuro', retry, '713']) as ocr:
                result = profile_capture.read(self.image, 'jpn', expected_name='Sakura')
                first, second = ocr.call_args_list[1:3]
                self.assertEqual(first.kwargs, {'lang': 'jpn+eng', 'config': '--psm 13'})
                self.assertEqual(second.kwargs, {'lang': 'jpn+eng', 'config': '--psm 7'})
                self.assertLess(first.args[0].width, second.args[0].width)
                self.assertEqual(result['name'] if result else '', retry)

    def test_japanese_game_accepts_latin_name_without_a_retry(self):
        ImageDraw.Draw(self.image).rectangle((490, 389, 570, 405), fill='white')
        with patch.object(profile_capture.pytesseract, 'image_to_string',
                          side_effect=['123:45:56', 'Sakura', '713']) as ocr:
            result = profile_capture.read(self.image, 'jpn', expected_name='Sakura')
        self.assertEqual((result['name'], result['level']), ('Sakura', 713))
        self.assertEqual(ocr.call_count, 3)

    def test_rejects_missing_card_or_invalid_level(self):
        with patch.object(profile_capture.pytesseract, 'image_to_string', return_value=''):
            self.assertIsNone(profile_capture.read(self.image, 'fra'))
        with patch.object(profile_capture.pytesseract, 'image_to_string', side_effect=['1:02:03', 'Name', '999']):
            self.assertIsNone(profile_capture.read(self.image, 'fra'))
