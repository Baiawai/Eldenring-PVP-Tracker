"""Request Windows' official borderless capture permission, with no app option."""
import asyncio
import sys

ACCESS_TIMEOUT = 45
STATUS = {'pending': 0, 'allowed': 1, 'denied': 2, 'unsupported': 3, 'unavailable': 4}


def _request():
    import winrt.runtime
    import winrt.windows.foundation
    from winrt.windows.graphics.capture import GraphicsCaptureAccess, GraphicsCaptureAccessKind
    from winrt.windows.security.authorization.appcapabilityaccess import AppCapabilityAccessStatus
    winrt.runtime.init_apartment(winrt.runtime.ApartmentType.MULTI_THREADED)
    try:
        async def access():
            result = await asyncio.wait_for(
                GraphicsCaptureAccess.request_access_async(GraphicsCaptureAccessKind.BORDERLESS),
                timeout=ACCESS_TIMEOUT)
            return result == AppCapabilityAccessStatus.ALLOWED
        return asyncio.run(access())
    finally:
        winrt.runtime.uninit_apartment()


def request_borderless_access(build=None, requester=None):
    if build is None:
        build = sys.getwindowsversion().build
    if build < 20348:
        return 'unsupported'
    try:
        return 'allowed' if (requester or _request)() else 'denied'
    except (ImportError, OSError, RuntimeError, TimeoutError, AttributeError, ValueError):
        # A missing API, policy refusal or unanswered prompt must not stop OCR.
        return 'unavailable'


def draw_border_for(status):
    # Windows enforces its own permission: requesting no border while access
    # is denied still leaves the system border visible. Keep the requested
    # setting on supported sessions so Windows can honor a later permission
    # change. If the API is missing or failed unexpectedly, retain the default
    # to avoid breaking capture.
    return False if status in ('allowed', 'denied') else None
