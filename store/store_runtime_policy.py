"""Store-only policy: the distributed tracker never uses development origins."""

DEFAULT_URL = 'https://eldenringpvp.com'


def enabled():
    return False


def is_loopback_origin(_url):
    return False


def development_origin(_project_config, _data_root, *, isolated=False):
    return None


def public_transport_blocked():
    from application.runtime_paths import FROZEN, STORE_BUILD
    return not (FROZEN and STORE_BUILD)
