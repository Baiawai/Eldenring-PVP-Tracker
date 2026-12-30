"""Normalize glyphs and compare stroke directions across CJK fonts."""
import cv2
import numpy as np


GLYPH_SIDE = 20


def glyph_pixels(pixels, side=GLYPH_SIDE):
    """Trim the cell while preserving the relative positions of all its strokes."""
    x, y, w, h = cv2.boundingRect((pixels > 105).astype(np.uint8))
    if not w or not h:
        return None
    return cv2.resize(pixels[y:y+h, x:x+w], (side, side), interpolation=cv2.INTER_AREA).ravel()


def stroke_features(pixels):
    """Compare stroke directions across fonts with different spacing and weight."""
    glyph = glyph_pixels(pixels, 32)
    if glyph is None:
        return None
    glyph = glyph.reshape(32, 32)

    def positions(axis):
        # Redistribute space towards ink, retaining a gap between disjoint strokes.
        ink = glyph.sum(axis=axis, dtype=np.float32)
        ink += 0.1 * ink.mean()
        centers = (ink.cumsum() - ink * 0.5) * (32 / ink.sum())
        return np.interp(np.arange(32) + 0.5, centers, np.arange(32)).astype(np.float32)

    x, y = np.meshgrid(positions(0), positions(1))
    aligned = cv2.remap(glyph, x, y, cv2.INTER_LINEAR)
    aligned = cv2.GaussianBlur(aligned, (3, 3), 0)
    dx = cv2.Sobel(aligned, cv2.CV_32F, 1, 0, borderType=cv2.BORDER_CONSTANT)
    dy = cv2.Sobel(aligned, cv2.CV_32F, 0, 1, borderType=cv2.BORDER_CONSTANT)
    edges = np.dstack((dx, -dx, dy, -dy)).clip(min=0)
    # Even and odd grids capture both the centre and the sides of each syllable.
    features = np.concatenate([cv2.resize(edges, (n, n), interpolation=cv2.INTER_AREA).ravel()
                               for n in (4, 5)])
    return cv2.normalize(features, None, 1, 0, cv2.NORM_L2).ravel()
