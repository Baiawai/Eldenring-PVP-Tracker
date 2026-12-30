"""Resolve conflicting Han OCR results using the visible strokes, or abstain."""
import os
from pathlib import Path
import unicodedata

import numpy as np
from PIL import Image, ImageFont, ImageOps

from application.profile_glyphs import stroke_features
from application.runtime_paths import RESOURCE_DIR


BUNDLED_FONT = RESOURCE_DIR / 'locales' / 'han' / 'NotoSansCJKsc-Regular.otf'
_FONTS = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts'
_CELL = 32


def _ink(image):
    image = ImageOps.autocontrast(image)
    bounds = image.point(lambda value: 255 if value > 105 else 0).getbbox()
    return image.crop(bounds) if bounds else None


def _cells(image, count):
    resized = image.resize((_CELL * count, _CELL), Image.Resampling.BILINEAR)
    return np.asarray(resized, dtype=np.float32).reshape(_CELL, count, _CELL) / 255


def _reference(font, text):
    mask = font.getmask(text, mode='L')
    return _ink(Image.frombytes('L', mask.size, bytes(mask)))


def _errors(ink, words):
    """Keep individual glyph errors so one wrong character cannot get averaged out."""
    count = len(words[0])
    visible = _cells(ink, count)
    errors = np.full((len(words), count), np.inf)
    letters = set(''.join(words))
    for filename in ('msyh.ttc', 'msjh.ttc', 'simsun.ttc', 'mingliu.ttc'):
        path = _FONTS / filename
        if not path.is_file():
            continue
        # Account for the margins between the ink and the em square.
        for size in range(ink.height - 1, ink.height + 6):
            try:
                font = ImageFont.truetype(str(path), size)
                missing = bytes(font.getmask(chr(0x10ffff)))
                if any(bytes(font.getmask(c)) == missing for c in letters):
                    break
                references = [_reference(font, word) for word in words]
            except OSError:
                break
            if any(ref is None for ref in references):
                continue
            for index, ref in enumerate(references):
                cells = _cells(ref, count)
                rms = np.sqrt(np.mean((cells - visible) ** 2, axis=(0, 2)))
                errors[index] = np.minimum(errors[index], rms)
    return errors


def _stroke_errors(ink, words):
    """Compare the OCR candidates with Noto even when the game uses another font."""
    if not BUNDLED_FONT.is_file():
        return None
    try:
        font = ImageFont.truetype(str(BUNDLED_FONT), 40, layout_engine=ImageFont.Layout.BASIC)
        missing = bytes(font.getmask(chr(0x10ffff)))
        references = {}
        for letter in set(''.join(words)):
            mask = font.getmask(letter, mode='L')
            if bytes(mask) == missing:
                return None
            features = stroke_features(np.asarray(mask, dtype=np.uint8).reshape(mask.size[::-1]))
            if features is None:
                return None
            references[letter] = features
    except OSError:
        return None
    # One full-width cell per ideograph. Compare each glyph independently so
    # a shared suffix cannot compensate for a different first character.
    cells = np.array_split(np.asarray(ink), len(words[0]), axis=1)
    visible = [stroke_features(cell) for cell in cells]
    if any(f is None or not f.any() for f in visible):
        return None
    return np.array([[np.sum((v - references[c]) ** 2) for v, c in zip(visible, word)]
                     for word in words])


def resolve(region, first, second, *, verify=False):
    """Return a reading, '' to abstain, or None to request independent OCR."""
    agreed = first if first == second and not verify else ''
    if (not first or len(first) != len(second) or len(first) > 16 or
            any(not unicodedata.name(c, '').startswith('CJK ') for c in first + second)):
        return agreed
    ink = _ink(ImageOps.grayscale(region))
    if (ink is None or not 12 <= ink.height <= 96 or
            not 0.65 <= ink.width / (ink.height * len(first)) <= 1.4):
        return agreed
    words = (first,) if first == second else (first, second)
    errors = _errors(ink, words)
    if len(words) == 1 and errors.max() < 0.18:
        return first
    different = [i for i, (a, b) in enumerate(zip(first, second)) if a != b]
    if different:
        for index, word in enumerate(words):
            best, other = errors[index], errors[1 - index]
            if np.all(best < 0.18) and np.all(best[different] < 0.65 * other[different]):
                return word

    # Pixel distances are not comparable across typefaces. Use normalized
    # stroke directions only when the installed fonts gave no clear match.
    strokes = _stroke_errors(ink, words)
    conflict = errors.min() < 0.12 and errors.max() > 0.20
    if agreed:
        # Combined OCR models can agree on the wrong form. Ask for independent
        # readings when the visible strokes contradict part of that word.
        if (strokes is not None and strokes.min() < 0.08 and
                strokes.max() > max(0.06, 1.5 * strokes.min())):
            conflict = True
        return None if conflict else agreed
    if strokes is not None:
        if not different:
            return first if not conflict and strokes.max() < 0.10 else ''
        for index, word in enumerate(words):
            best, other = strokes[index, different], strokes[1 - index, different]
            # Use the pixel check's margin for the initial pair. Demand a
            # stronger advantage for a retry that would override earlier OCR.
            margin = 0.60 if verify else 0.65
            if np.all(best < 0.16) and np.all(best < margin * other):
                return word
    retry = errors.min() < 0.12 or (strokes is not None and strokes.min() < 0.08)
    return None if not verify and retry else ''
