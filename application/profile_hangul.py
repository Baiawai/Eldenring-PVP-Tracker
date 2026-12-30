"""Read clearly separated Hangul syllables missing from the Korean OCR model."""
from functools import lru_cache
import os
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageFont, ImageOps

from application.profile_glyphs import GLYPH_SIDE, glyph_pixels, stroke_features
from application.runtime_paths import RESOURCE_DIR


BUNDLED_FONT = RESOURCE_DIR / 'locales' / 'hangul' / 'NanumGothic-Regular.ttf'
_FONT = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Fonts' / 'malgun.ttf'
_FIRST, _LAST = ord('가'), ord('힣')


@lru_cache(maxsize=2)
def _references(path, size, describe):
    # Only font references are cached. The bundled comparison uses one fixed size.
    if not path.is_file():
        return None
    font = ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.BASIC)
    references = []
    for code in range(_FIRST, _LAST + 1):
        mask = font.getmask(chr(code), mode='L')
        glyph = describe(np.asarray(mask, dtype=np.uint8).reshape(mask.size[::-1]))
        if glyph is None:
            return None
        references.append(glyph)
    return np.stack(references)


def _match(line, count, font, size, describe):
    if not 1 <= count <= 16:
        return None
    pitch = line.shape[1] / count
    filled = (line > 105).any(axis=0)
    # This reader handles continuous Hangul only. Never collapse a word space
    # into the ordinary gap between two syllables.
    if np.any(np.diff(np.flatnonzero(filled)) - 1 > 0.30 * pitch):
        return None
    gaps = np.flatnonzero(~filled)
    if len(gaps) < count - 1:
        return None
    cuts = []
    for i in range(1, count):
        boundary = i * pitch
        cut = gaps[np.argmin(abs(gaps - boundary))]
        if abs(cut - boundary) > pitch * 0.15:
            return None
        cuts.append(cut)
    cells = [describe(cell) for cell in np.split(line, cuts, axis=1)]
    if any(cell is None for cell in cells):
        return None
    try:
        references = _references(font, size, describe)
    except OSError:
        return None
    if references is None:
        return None
    exact = describe is glyph_pixels
    errors, indices = cv2.batchDistance(np.stack(cells), references, cv2.CV_32S if exact else cv2.CV_32F,
                                        normType=cv2.NORM_L2SQR, K=2)
    # Pixel RMS and unit-length stroke vectors have different distance scales.
    limit = GLYPH_SIDE ** 2 * 25 ** 2 if exact else 0.20 ** 2
    best, second = errors.T
    if np.any(best > limit) or np.any(best >= (0.50 if exact else 0.60) * second):
        return None
    if not exact and np.mean(best / second) >= 0.50:
        return None
    return ''.join(chr(_FIRST + int(index)) for index in indices[:, 0])


def _ink_line(region):
    gray = np.asarray(ImageOps.grayscale(region))
    if np.ptp(gray) < 50:
        return None
    gray = cv2.normalize(gray, None, 0, 255, cv2.NORM_MINMAX)
    x, y, w, h = cv2.boundingRect((gray > 105).astype(np.uint8))
    if not 12 <= h <= 96:
        return None
    return gray[y:y+h, x:x+w]


def _mixed_cells(ink):
    # A syllable can consist of several disconnected vertical strips. Group
    # nearby strips only if together they form a nearly square, full-height cell.
    occupied = ink.any(axis=0)
    spans = np.flatnonzero(np.diff(np.r_[False, occupied, False])).reshape(-1, 2)
    # A Latin descender next to an ascender can make the whole line taller
    # than any one glyph. Measure the strips individually instead.
    heights = [np.ptp(np.nonzero(ink[:, a:b])[0]) + 1 for a, b in spans]
    height = max(heights)
    i = 0
    while i < len(spans):
        start, end = spans[i]
        last = i
        while (end - start < 0.70 * height and last + 1 < len(spans)
               and spans[last + 1, 0] - end < 0.30 * height):
            last += 1
            end = spans[last, 1]
        # Joining separate strips needs a tall stem, otherwise two adjacent
        # Latin letters can look like one square syllable.
        min_height = 0.92 if last > i else 0.88
        hangul = (0.70 * height <= end - start <= 1.08 * height
                  and max(heights[i:last+1]) >= min_height * height)
        if not hangul:
            last = i
            end = spans[i, 1]
        yield hangul, start, end
        i = last + 1


def split_mixed(region):
    """Find runs from pixels. None allows full-line OCR, [] means unsafe spacing."""
    line = _ink_line(region)
    if line is None:
        return None
    height = line.shape[0]
    runs = []
    previous_width = 0
    for hangul, start, end in _mixed_cells(line > 105):
        width = end - start
        space = False
        if runs:
            previous_space, previous_hangul, left, right = runs[-1]
            gap = start - right
            if previous_hangul != hangul:
                # Thin Latin glyphs (especially '1') carry extra blank space
                # on either side within a roughly half-width character cell.
                latin_width = previous_width if hangul else width
                if latin_width < height / 3:
                    gap -= (height / 2 - latin_width) / 2
            # Whole-line OCR collapses whitespace. Do not retry it when a gap
            # could represent either a space or tracking, or several spaces.
            if 0.27 * height < gap < 0.30 * height or gap > 2 * height / 3:
                return []
            space = gap >= 0.30 * height
            if not space and previous_hangul == hangul:
                runs.pop()
                space, start = previous_space, left
        previous_width = width
        runs.append((space, hangul, start, end))
    if len({run[1] for run in runs}) < 2:
        return None
    return [(space, hangul, Image.fromarray(line[:, start:end])) for space, hangul, start, end in runs]


def read(region):
    """Classify the pixels independently of the selected character, or abstain."""
    line = _ink_line(region)
    if line is None:
        return None
    h, w = line.shape
    # Preserve the precise local match when available. Nanum Gothic has a
    # different pitch and can also read a line rendered in a different font.
    count = round(w / (1.07 * h))
    if count and _FONT.is_file():
        name = _match(line, count, _FONT, round((w + 0.2 * h) / count), glyph_pixels)
        if name:
            return name
    return _match(line, round(w / h), BUNDLED_FONT, 44, stroke_features)
