"""Read the character card from one screenshot without changing user data."""
import base64
import io
import re
import unicodedata
from PIL import Image, ImageEnhance, ImageOps
import pytesseract

from application.profile_name_layout import mixed_layout


# Han characters alone do not identify a language. Let Tesseract compare the
# same pixels across these models, including both Chinese writing systems.
_HAN = 'chi_sim+chi_tra+jpn'
_CJK = ('jpn', 'kor', 'chi_sim', 'chi_tra', _HAN)
_LATIN_MARKS = {
    'fra': 'àâæçéèêëîïôœùûüÿ',
    'deu': 'äöüß',
    'ita': 'àèéìíòóùú',
    'spa': 'áéíóúüñ',
    'por': 'áàâãçéêíóôõúü',
    'pol': 'ąćęłńóśźż',
}


def _crop(image, bounds):
    width, height = image.size
    return image.crop(tuple(round(value * size) for value, size in zip(bounds, (width, height, width, height))))


def _text_image(image, scale=3):
    image = ImageOps.grayscale(image)
    return ImageEnhance.Contrast(image.resize((image.width * scale, image.height * scale))).enhance(2)


def _valid_name(name):
    return (1 <= len(name) <= 16 and any(c.isalnum() for c in name)
            and not any(unicodedata.category(c).startswith('C') for c in name))


def _ocr_name(line, model, psm=7):
    return ' '.join(pytesseract.image_to_string(line, lang=model, config=f'--psm {psm}').split())


def _name_language(game_language, expected):
    """Choose OCR models for the name field without changing the game locale."""
    if not expected:
        return game_language
    if expected.isascii():
        # Retain the tight first pass for short names on Asian game cards.
        return game_language if game_language in (*_CJK, 'tha') else 'eng'

    scripts = {unicodedata.name(c, '').split(' ', 1)[0] for c in expected}
    if scripts & {'HIRAGANA', 'KATAKANA'}:
        return 'jpn'
    if 'HANGUL' in scripts:
        return 'kor'
    if 'CJK' in scripts:
        return _HAN
    for script, model in (('CYRILLIC', 'rus'), ('ARABIC', 'ara'), ('THAI', 'tha')):
        if script in scripts:
            return model

    # Accents can be shared by several languages, e.g. French and Italian.
    letters = {c for c in expected.lower() if not c.isascii() and c.isalpha()}
    candidates = [model for model, marks in _LATIN_MARKS.items() if letters and letters.issubset(marks)]
    return '+'.join(candidates) or game_language


def _read_name(region, language, expected_name):
    # The selection guides OCR attempts. Only return text read from the pixels.
    expected = unicodedata.normalize('NFC', expected_name) if isinstance(expected_name, str) else None
    language = _name_language(language, expected)
    if language == 'kor' and expected and not expected.isascii() and re.search(r'[A-Za-z]', expected):
        mixed = _read_mixed_korean(region, expected)
        if mixed is not None:
            return mixed
    if language in (_HAN, 'rus', 'ara', 'tha') and expected and re.search(r'[A-Za-z]', expected):
        layout = mixed_layout(expected)
        if layout is not None:
            return _read_mixed_line(region, language, *layout)
    return _read_line(region, language, expected)


def _read_latin_run(line, single):
    # Keep the neighbouring syllables' baseline. A lone capital needs a
    # different segmentation mode than a short lowercase letter or a word.
    bounds = ImageOps.autocontrast(line).point(lambda v: 255 if v > 105 else 0).getbbox()
    if not bounds:
        return ''
    line = line.crop((bounds[0], 0, bounds[2], line.height))
    if single and bounds[3] - bounds[1] > 0.67 * line.height:
        scaled = _text_image(line)
        text = _ocr_name(ImageOps.expand(scaled, border=16), 'eng', 10)
        if len(text) != 1:
            text = _ocr_name(ImageOps.expand(scaled, border=10), 'eng', 10)
        return text
    text = _ocr_name(ImageOps.expand(_text_image(line, scale=2), border=10), 'eng', 13)
    if not text.isalnum():
        return _ocr_name(ImageOps.expand(_text_image(line), border=16), 'eng')
    return text


def _read_mixed_line(region, language, prefix, suffix, rtl):
    """Locate Latin edges by their glyph counts. Read letters and spaces from pixels."""
    gray = ImageOps.grayscale(region)
    dark, light = gray.getextrema()
    if light - dark < 50:
        return ''
    ink = ImageOps.autocontrast(gray)
    _, top, _, bottom = ink.point(lambda v: 255 if v > 105 else 0).getbbox()
    # Ignore faint antialiased bridges between neighbouring letters. Count
    # only the Latin ends: Arabic joins letters and Thai marks can overlap.
    # A lighter cutoff keeps the thin serifs in Chinese fonts connected.
    threshold = 130 if language == _HAN else 155
    columns, _ = ink.point(lambda v: 255 if v > threshold else 0).getprojection()
    spans = [m.span() for m in re.finditer(b'\x01+', bytes(columns))]
    if len(spans) <= prefix + suffix:
        return ''

    def edge(count, left):
        if not count:
            return (0 if left else gray.width), ''
        i = count if left else -count
        end, start = spans[i-1][1], spans[i][0]
        gap = (start - end) / (bottom - top)
        # Noto CJK has a narrower space. Keep an undecided band between
        # attached letters and a full word space for each script.
        attached, spaced = (0.25, 1 / 3) if language == _HAN else (0.28, 0.36)
        if attached < gap < spaced or gap > 0.72:
            return None, ''
        cut = (end + start) // 2
        run = gray.crop((0 if left else cut, top, cut if left else gray.width, bottom))
        text = _read_latin_run(run, count == 1)
        if len(text) != count or not text.isascii() or not text.isalnum():
            return None, ''
        space = ' ' if gap >= spaced else ''
        return cut, text + space if left and not rtl else space + text

    start, left = edge(prefix, True)
    end, right = edge(suffix, False)
    if start is None or end is None or start >= end:
        return ''
    # Keep the original margins and contrast around the isolated word.
    # Cropping tightly before resizing can remove fine strokes of a Han glyph.
    native = Image.new('L', gray.size, dark)
    native.paste(gray.crop((start, 0, end, gray.height)), (start, 0))
    if language == _HAN:
        word = _read_line(native, language, None)
    else:
        word = _ocr_name(_text_image(native), language)
    if not word:
        return ''
    return word + left if rtl else left + word + right


def _read_mixed_korean(region, expected):
    """Read each visible script separately, keeping the gaps found on screen."""
    from application import profile_hangul

    if not re.fullmatch(r'[A-Za-z0-9가-힣 ]{2,16}', expected):
        return None
    hints = re.findall(r'[A-Za-z0-9]+|[가-힣]+', expected)
    runs = profile_hangul.split_mixed(region)
    if runs == []:
        return ''
    if runs is None or len(runs) != len(hints):
        return None
    pieces = []
    for (space, hangul, line), hint in zip(runs, hints):
        if hangul != ('가' <= hint[0] <= '힣'):
            return None
        if hangul:
            text = _read_line(line, 'kor', hint)
        else:
            text = _read_latin_run(line, len(hint) == 1)
        if not text:
            return None
        if space:
            pieces.append(' ')
        pieces.append(text)
    return ''.join(pieces)


def _read_han(region, tight, first):
    from application import profile_han

    # Model order can change the transcription. Never pick an alternative
    # because it happens to match the selected slot.
    second = _ocr_name(tight, 'chi_tra+chi_sim+jpn+eng', 13)
    result = profile_han.resolve(region, first, second)
    if result is not None:
        return result
    # Conflicting strokes in a known typeface. Check each model separately
    # at a larger scale, retaining the original fine lines if contrast clips them.
    zoom = ImageOps.grayscale(region).resize((region.width * 3, region.height * 3))
    for line in (ImageEnhance.Contrast(zoom).enhance(2), zoom):
        bounds = line.point(lambda value: 255 if value > 127 else 0).getbbox()
        if bounds:
            crop = ImageOps.expand(line.crop(bounds), border=16)
            result = profile_han.resolve(region, _ocr_name(crop, 'chi_sim', 13),
                                         _ocr_name(crop, 'chi_tra', 13), verify=True)
            if result:
                return result
    return ''


def _read_line(region, language, expected):
    model = language if language == 'eng' else language + '+eng'
    if language in _CJK or language == 'tha':
        line = _text_image(region, scale=2)
        if language == 'tha':
            # Keep Thai marks above and below the baseline. For ASCII names,
            # avoid interpreting Latin letters as Thai on the first attempt.
            name = _ocr_name(line, 'eng' if expected and expected.isascii() else model)
        else:
            # Normal line segmentation can discard short CJK names.
            bounds = line.point(lambda value: 255 if value > 127 else 0).getbbox()
            if bounds:
                tight = ImageOps.expand(line.crop(bounds), border=10)
                name = _ocr_name(tight, model, 13)
                if language == _HAN:
                    return _read_han(region, tight, name)
            else:
                name = ''
        if _valid_name(name) and (unicodedata.normalize('NFC', name) == expected or
                                  (expected is None and language != 'kor')):
            return name

    name = _ocr_name(_text_image(region), model)
    if language == 'kor' and unicodedata.normalize('NFC', name) != expected:
        # Some Hangul syllables are absent from the bundled Tesseract alphabet.
        from application import profile_hangul
        return profile_hangul.read(region) or name
    return name


def read(image, language, *, expected_name=None):
    """Read the card when its language-independent play-time field is visible."""
    elapsed = _text_image(_crop(image, (.41, .423, .49, .454)))
    elapsed_text = pytesseract.image_to_string(elapsed, lang='eng', config='--psm 7 -c tessedit_char_whitelist=0123456789:').strip()
    if not re.fullmatch(r'\d{1,4}:[0-5]\d:[0-5]\d', elapsed_text):
        return None
    name = _read_name(_crop(image, (.25, .352, .49, .386)), language, expected_name)
    level_image = _text_image(_crop(image, (.318, .423, .36, .454)))
    level_text = pytesseract.image_to_string(level_image, lang='eng', config='--psm 7 -c tessedit_char_whitelist=0123456789').strip()
    if not re.fullmatch(r'\d{1,3}', level_text) or not 1 <= int(level_text) <= 713:
        return None
    if not _valid_name(name):
        return None
    avatar = _crop(image, (.5, 1/3, 1 - 1/4.5, 1 - 1/2.5)).convert('RGB')
    out = io.BytesIO()
    avatar.save(out, format='JPEG', quality=95)
    return {'name':name, 'level':int(level_text), 'avatar':base64.b64encode(out.getvalue()).decode('ascii')}
