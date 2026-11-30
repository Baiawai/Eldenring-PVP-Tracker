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
_KINDS = frozenset(('default', 'victory', 'defeat', 'draw', 'unexpected'))


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, text):
        self.parts.append(text)

    def handle_starttag(self, tag, attrs):
        if tag in ('br', 'p', 'div'):
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in ('p', 'div'):
            self.parts.append('\n')


def _plain_text(value):
    parser = _PlainText()
    parser.feed(value)
    parser.close()
    # Preserve the event's intentional line breaks (for example its duration)
    # and normalize whitespace without truncating its contents.
    return '\n'.join(line for line in (' '.join(part.split()) for part in ''.join(parser.parts).splitlines()) if line)


def publish_html(value, *, language=None, renderer=None, kind='default', opponent=''):
    """Remember the visible text; omit markup, comments and internal metadata."""
    global _event, _event_language, _renderer, _event_kind, _opponent
    text = _plain_text(value)
    if text:
        with _lock:
            _event = text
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
        text, source_language, renderer, kind, opponent = _event, _event_language, _renderer, _event_kind, _opponent
    if language and language != source_language and renderer is not None:
        try:
            text = _plain_text(renderer(language)) or text
        except Exception:
            logging.getLogger(__name__).exception('Unable to translate the latest overlay event')
    result = {'text': text, 'kind': kind}
    if opponent:
        result['opponent'] = opponent
    return result


def clear():
    global _event, _event_language, _renderer, _event_kind, _opponent
    with _lock:
        _event = ''
        _event_language = None
        _renderer = None
        _event_kind = 'default'
        _opponent = ''
