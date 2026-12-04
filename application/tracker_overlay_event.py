"""Keep the most recent visible tracking event in memory for the overlay."""
from html.parser import HTMLParser
import logging
from threading import Lock

_lock = Lock()
_event = ''
_event_language = None
_renderer = None
_event_kind = 'default'
_opponent = ''
_warning_lines = ()
_KINDS = frozenset(('default', 'victory', 'defeat', 'draw', 'unexpected'))


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._span_warnings = []

    def _append(self, text):
        self.parts.append((text, bool(self._span_warnings and self._span_warnings[-1])))

    def handle_data(self, text):
        self._append(text)

    def handle_starttag(self, tag, attrs):
        if tag == 'span':
            classes = next((value for name, value in attrs if name == 'class'), '') or ''
            parent_warning = bool(self._span_warnings and self._span_warnings[-1])
            self._span_warnings.append(parent_warning or 'inventory-warning' in classes.split())
        if tag in ('br', 'p', 'div'):
            self._append('\n')

    def handle_endtag(self, tag):
        if tag == 'span' and self._span_warnings:
            self._span_warnings.pop()
        if tag in ('p', 'div'):
            self._append('\n')


def _plain_event(value):
    parser = _PlainText()
    parser.feed(value)
    parser.close()
    # Preserve the event's intentional line breaks (for example its duration)
    # and normalize whitespace without truncating its contents.
    lines, warnings, pieces, warning, ordinary = [], [], [], False, False
    for text, highlighted in parser.parts:
        for index, part in enumerate(text.replace('\r\n', '\n').replace('\r', '\n').split('\n')):
            if index:
                normalized = ' '.join(''.join(pieces).split())
                if normalized:
                    if warning and not ordinary:
                        warnings.append(len(lines))
                    lines.append(normalized)
                pieces, warning, ordinary = [], False, False
            pieces.append(part)
            warning |= highlighted and bool(part.strip())
            ordinary |= not highlighted and bool(part.strip())
    normalized = ' '.join(''.join(pieces).split())
    if normalized:
        if warning and not ordinary:
            warnings.append(len(lines))
        lines.append(normalized)
    return '\n'.join(lines), tuple(warnings)


def _plain_text(value):
    return _plain_event(value)[0]


def publish_html(value, *, language=None, renderer=None, kind='default', opponent=''):
    """Remember the visible text; omit markup, comments and internal metadata."""
    global _event, _event_language, _renderer, _event_kind, _opponent, _warning_lines
    text, warning_lines = _plain_event(value)
    if text:
        with _lock:
            _event = text
            _warning_lines = warning_lines
            _event_language = language
            _renderer = renderer if callable(renderer) else None
            _event_kind = kind if kind in _KINDS else 'default'
            _opponent = ' '.join(opponent.split()) if isinstance(opponent, str) and _event_kind in ('victory', 'defeat', 'draw') else ''


def latest(language=None):
    """Read without consuming, translating an event when its renderer permits it."""
    return snapshot(language)['text']


def snapshot(language=None):
    """Read text and presentation type from the same event atomically."""
    with _lock:
        text, source_language, renderer, kind, opponent, warning_lines = _event, _event_language, _renderer, _event_kind, _opponent, _warning_lines
    if language and language != source_language and renderer is not None:
        try:
            translated, translated_warnings = _plain_event(renderer(language))
            if translated:
                text, warning_lines = translated, translated_warnings
        except Exception:
            logging.getLogger(__name__).exception('Unable to translate the latest overlay event')
    result = {'text': text, 'kind': kind}
    if warning_lines:
        result['warning_lines'] = warning_lines
    if opponent:
        result['opponent'] = opponent
    return result


def clear():
    global _event, _event_language, _renderer, _event_kind, _opponent, _warning_lines
    with _lock:
        _event = ''
        _event_language = None
        _renderer = None
        _event_kind = 'default'
        _opponent = ''
        _warning_lines = ()
