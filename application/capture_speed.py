"""Compatibility contract: capture always runs without an added interval.

Legacy database values are ignored; cached clients can still confirm zero.
"""

ALLOWED_INTERVALS = (0.0,)

def load():
    return 0.0

def save(value):
    if value not in ALLOWED_INTERVALS:
        raise ValueError("Invalid capture interval")
