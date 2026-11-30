"""Network separation and safeguards for development copies of the tracker."""
import os
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_URL = 'https://eldenringpvp.com'


def enabled():
    return os.environ.get('ELDEN_TRACKER_LOCAL_TEST') == '1' and not getattr(sys, 'frozen', False)


def is_loopback_url(url):
    try:
        parsed = urlsplit(url)
        return (parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1')
                and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment
                and not parsed.path and parsed.port is not None)
    except (ValueError, TypeError):
        return False


def is_loopback_origin(url):
    """Recognize a configured development origin even with a base path."""
    try:
        parsed = urlsplit(url)
        _ = parsed.port
        return (parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1')
                and not parsed.username and not parsed.password and not parsed.query and not parsed.fragment)
    except (ValueError, TypeError):
        return False


def development_origin(project_config, data_root, *, isolated=False):
    """Resolve the one authoritative dev config, failing closed if invalid."""
    if os.environ.get('ELDEN_TRACKER_OFFLINE') == '1':
        return None
    try:
        project_config = Path(project_config)
        data_config = Path(data_root) / 'leaderboard-config.json' if data_root is not None else None
        path = data_config if isolated else project_config
        if path is None:
            return None
        try:
            path.stat()
        except FileNotFoundError:
            if isolated:
                return None
            path = data_config
            if path is None:
                return None
            try:
                path.stat()
            except FileNotFoundError:
                return None
        if not path.is_file() or path.stat().st_size > 65536:
            return None
        config = json.loads(path.read_text(encoding='utf-8'))
        environment = config.get('environment', 'production')
        url = config.get('urls', {}).get(environment, '').rstrip('/')
        if isolated and not is_loopback_url(url):
            return None
        parsed = urlsplit(url)
        _ = parsed.port
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            return None
        # Sources are reserved for the local development API. Never fall back
        # to production or accept a remote staging host from configuration.
        if not is_loopback_origin(url):
            return None
        return url if parsed.hostname else None
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def public_transport_blocked():
    """Public-only diagnostics belong exclusively to the packaged Store build."""
    from application.runtime_paths import STORE_BUILD
    return not (getattr(sys, 'frozen', False) and STORE_BUILD)
