"""Conservative, side-effect-free composition of Steam launch options.

This module does not edit Steam's configuration or establish that a wrapper
is installed, enabled, trusted, or compatible with the game.
"""
from pathlib import PureWindowsPath
import re
import subprocess


class UnsupportedLaunchOptions(ValueError):
    """The existing options cannot safely be composed automatically."""


_UNSAFE = re.compile(r'[\x00-\x1f\x7f"%&|<>^!]')
_MAX_LENGTH = 8191


def _safe_option_text(value):
    if not isinstance(value, str) or len(value) > _MAX_LENGTH or _UNSAFE.search(value):
        raise UnsupportedLaunchOptions('ambiguous_existing_options')
    return value


def _safe_prefix(prefix):
    if not isinstance(prefix, (list, tuple)) or not prefix:
        raise UnsupportedLaunchOptions('invalid_wrapper')
    for item in prefix:
        if not isinstance(item, str) or not item or _UNSAFE.search(item):
            raise UnsupportedLaunchOptions('invalid_wrapper')
    executable = PureWindowsPath(prefix[0])
    if (not executable.is_absolute() or not re.fullmatch(r'[A-Za-z]:', executable.drive)
            or executable.suffix.lower() != '.exe'):
        raise UnsupportedLaunchOptions('invalid_wrapper')
    return subprocess.list2cmdline(prefix)


def compose(existing, wrapper_prefix):
    """Put a wrapper ahead of Steam's original command without parsing options.

    Quoted options, shell metacharacters and existing wrappers are refused;
    accepting fewer cases is deliberate, because their semantics are unknown.
    Exact existing whitespace is retained and can be restored byte-for-byte.
    """
    existing = _safe_option_text(existing)
    result = _safe_prefix(wrapper_prefix) + ' %command%'
    if existing:
        result += ' ' + existing
    if len(result) > _MAX_LENGTH:
        raise UnsupportedLaunchOptions('options_too_long')
    return result


def restore(current, original, wrapper_prefix):
    """Restore only if the complete option string is still ours and unchanged."""
    if not isinstance(current, str) or current != compose(original, wrapper_prefix):
        raise UnsupportedLaunchOptions('options_changed')
    return original
