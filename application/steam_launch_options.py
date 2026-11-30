"""Lossless, conservative editing of Steam's per-game launch options.

State returned here may contain secrets from the user's launch options. The
caller must store it securely, never log it, and write it before changing Steam.
"""
import os
import re


class SteamConfigError(ValueError):
    pass


_TOKEN = re.compile(r'\s+|//[^\r\n]*|"(?:\\.|[^"\\])*"|[{}]')
_PATH = ('userlocalconfigstore', 'software', 'valve', 'steam', 'apps', '1245620')
_ENABLE_TRANSACTIONAL_WRITER = False  # enable only after independent review


def _unquote(token):
    return re.sub(r'\\([\\"])', r'\1', token[1:-1])


def _quote(value):
    if not isinstance(value, str) or not value or any(ch in value for ch in '\x00\r\n'):
        raise SteamConfigError('invalid_launch_options')
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _find_option(data):
    if not isinstance(data, bytes) or len(data) > 64 * 1024 * 1024:
        raise SteamConfigError('invalid_config')
    try:
        text = data.decode('utf-8-sig')
    except UnicodeError as exc:
        raise SteamConfigError('unsupported_encoding') from exc
    tokens = []
    pos = 0
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if match is None:
            raise SteamConfigError('invalid_vdf')
        token = match.group()
        if not token.isspace() and not token.startswith('//'):
            tokens.append((token, match.start(), match.end()))
        pos = match.end()
    stack, blocks, values = [], [], []
    ancestors = { _PATH[:length]: 0 for length in range(1, len(_PATH) + 1) }
    index = 0
    while index < len(tokens):
        token, start, end = tokens[index]
        if token == '}':
            if not stack:
                raise SteamConfigError('invalid_vdf')
            if tuple(part.lower() for part in stack) == _PATH:
                blocks.append(start)
            stack.pop()
            index += 1
            continue
        if not token.startswith('"') or index + 1 >= len(tokens):
            raise SteamConfigError('invalid_vdf')
        key = _unquote(token)
        next_token, next_start, next_end = tokens[index + 1]
        if next_token == '{':
            if tuple(part.lower() for part in stack) == _PATH and key.lower() == 'launchoptions':
                raise SteamConfigError('ambiguous_game_config')
            stack.append(key)
            path = tuple(part.lower() for part in stack)
            if path in ancestors:
                ancestors[path] += 1
        elif next_token.startswith('"'):
            if tuple(part.lower() for part in stack) == _PATH and key.lower() == 'launchoptions':
                values.append((start, end, next_start, next_end, _unquote(next_token)))
        else:
            raise SteamConfigError('invalid_vdf')
        index += 2
    if stack or len(blocks) != 1 or len(values) > 1 or any(count != 1 for count in ancestors.values()):
        raise SteamConfigError('ambiguous_game_config')
    return text, data.startswith(b'\xef\xbb\xbf'), blocks[0], values[0] if values else None


def _bytes(text, bom):
    return (b'\xef\xbb\xbf' if bom else b'') + text.encode('utf-8')


def prepare_enable(data, launch_options):
    """Return replacement bytes and sensitive reversible state; never writes."""
    encoded = _quote(launch_options)
    text, bom, closing, option = _find_option(data)
    if option:
        _, _, start, end, previous = option
        if previous == launch_options:
            raise SteamConfigError('already_enabled_or_unowned')
        state = {'previous_token': text[start:end], 'installed': launch_options}
        updated = text[:start] + encoded + text[end:]
    else:
        newline = '\r\n' if '\r\n' in text else '\n'
        state = {'previous_token': None, 'installed': launch_options}
        updated = text[:closing] + newline + '\t\t"LaunchOptions"\t\t' + encoded + newline + text[closing:]
    result = _bytes(updated, bom)
    _find_option(result)
    return result, state


def prepare_disable(data, state):
    """Restore only if the installed option has not been changed externally."""
    if not isinstance(state, dict) or set(state) != {'previous_token', 'installed'}:
        raise SteamConfigError('invalid_state')
    _quote(state['installed'])
    text, bom, _, option = _find_option(data)
    if not option or option[4] != state['installed']:
        raise SteamConfigError('launch_options_changed')
    key_start, _, value_start, value_end, _ = option
    previous = state['previous_token']
    if previous is None:
        newline = '\r\n' if '\r\n' in text else '\n'
        prefix = newline + '\t\t'
        suffix = newline
        inserted = prefix + '"LaunchOptions"\t\t' + _quote(state['installed']) + suffix
        start = key_start - len(prefix)
        end = value_end + len(suffix)
        if start >= 0 and text[start:end] == inserted:
            updated = text[:start] + text[end:]
        else:
            # Steam may have reformatted its VDF. Remove only the option,
            # never surrounding text that could belong to another key.
            updated = text[:key_start] + text[value_end:]
    else:
        if not isinstance(previous, str) or not re.fullmatch(r'"(?:\\.|[^"\\])*"', previous):
            raise SteamConfigError('invalid_state')
        updated = text[:value_start] + previous + text[value_end:]
    result = _bytes(updated, bom)
    _find_option(result)
    return result



def writes_available():
    """Only expose the experimental writer when Windows TxF APIs are present."""
    if not _ENABLE_TRANSACTIONAL_WRITER or os.name != 'nt':
        return False
    try:
        from application.steam_launch_txf import _Native
        _Native()
        return True
    except (OSError, AttributeError, SteamConfigError):
        return False


def replace_config(path, expected, replacement, *, steam_running, recovery_proof):
    """Use a transaction only; never fall back to an in-place plain write."""
    if not _ENABLE_TRANSACTIONAL_WRITER:
        raise SteamConfigError('not_ready')
    if not writes_available():
        raise SteamConfigError('transactions_unavailable')
    from application.steam_launch_txf import replace_config as transactional_replace
    return transactional_replace(path, expected, replacement, steam_running=steam_running,
                                 recovery_proof=recovery_proof)
