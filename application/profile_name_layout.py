"""Script boundaries shared by avatar OCR and the saved character identity check."""
import re
import unicodedata


# One non-Latin block, with Latin letters or digits before or after it.
_MIXED = re.compile(r'(?:([A-Za-z0-9]+) ?)?([^\x00-\x7f]+)(?: ?([A-Za-z0-9]+))?')


def mixed_layout(name):
    """Return visual Latin run lengths and reading direction, never the text."""
    match = _MIXED.fullmatch(name)
    if not match:
        return None
    left, middle, right = match.groups('')
    if not (left or right) or not all(unicodedata.category(c)[0] in 'LM' for c in middle):
        return None
    # In a line with an Arabic base direction the trailing English word
    # appears on the left. The Arabic recognizer itself returns logical order.
    rtl = not left and unicodedata.bidirectional(middle[0]) == 'AL'
    if rtl:
        left, right = right, left
    return len(left), len(right), rtl


def arabic_order_alias(name):
    """Two logical orders can render identically when the base direction flips."""
    match = _MIXED.fullmatch(name)
    if not match:
        return None
    left, middle, right = match.groups('')
    if bool(left) == bool(right) or unicodedata.bidirectional(middle[0]) != 'AL':
        return None
    space = ' ' if ' ' in name else ''
    return middle + space + left if left else right + space + middle
