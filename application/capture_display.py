"""Detect the game display and capture in virtual-desktop coordinates."""
from io import BytesIO
import ctypes
from contextlib import contextmanager

import win32api
import win32con
import win32gui
import win32process
from PIL import Image, ImageGrab


@contextmanager
def physical_coordinates():
    setter = ctypes.windll.user32.SetThreadDpiAwarenessContext
    setter.argtypes = [ctypes.c_void_p]
    setter.restype = ctypes.c_void_p
    previous = setter(ctypes.c_void_p(-4))
    try:
        yield
    finally:
        if previous:
            setter(previous)


def window_state(hwnd):
    """Physical client bounds and owner, without reading the game process."""
    try:
        if not hwnd or not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd) or not win32gui.IsWindowVisible(hwnd):
            return None
        with physical_coordinates():
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            if right <= left or bottom <= top:
                return None
            start = win32gui.ClientToScreen(hwnd, (left, top))
            end = win32gui.ClientToScreen(hwnd, (right, bottom))
        return {'pid': win32process.GetWindowThreadProcessId(hwnd)[1], 'client': [*start, *end]}
    except (OSError, win32gui.error):
        return None


def overlay_blocks(hwnd):
    from application import steam_overlay
    try:
        foreground = win32gui.GetForegroundWindow()
        return bool((foreground == hwnd and steam_overlay.has_overlay_indicators(hwnd)) or
                    steam_overlay.is_steam_overlay_window(foreground, hwnd))
    except (OSError, win32gui.error):
        return True


def foreground_game(hwnd):
    from application import steam_overlay
    try:
        return bool(window_state(hwnd) and win32gui.GetForegroundWindow() == hwnd and
                    win32gui.GetWindowText(hwnd) == 'ELDEN RING™' and
                    not steam_overlay.has_overlay_indicators(hwnd))
    except (OSError, win32gui.error):
        return False


def steam_detection_region(width, height):
    """Keep the Steam probe inside the detected display at any resolution."""
    width, height = int(width), int(height)
    if width <= 0 or height <= 0:
        raise ValueError('Display dimensions must be positive')
    top = int((height - height / 2) + (height / 2.5))
    top = min(top, height - 1)
    return (0, top, min(width, max(1, int(width / 3.2))), min(100, height - top))


def tracker_crop(screenshot):
    """Preserve the original JPEG and crop transformations without a disk round trip."""
    with BytesIO() as buffer:
        screenshot.save(buffer, format='JPEG')
        buffer.seek(0)
        with Image.open(buffer) as image:
            width, height = image.size
            return image.crop((int(width / 3.2), int(height / 5),
                               int(width - width / 3.2), int(height - height / 20)))


def write_tracker_frame(image, path):
    """Encode once for the existing capture file, OCR and live preview."""
    with BytesIO() as buffer:
        image.save(buffer, 'JPEG', quality=95)
        data = buffer.getvalue()
    with open(path, 'wb') as output:
        output.write(data)
    return data


def game_display():
    """Return the game window's monitor, or None while it cannot be located."""
    try:
        hwnd = win32gui.FindWindow(None, 'ELDEN RING™')
        if not hwnd or win32gui.IsIconic(hwnd):
            return None
        monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONULL)
        if not monitor:
            return None
        info = win32api.GetMonitorInfo(monitor)
        left, top, right, bottom = info['Monitor']
        if right <= left or bottom <= top:
            return None
        return {'name': info.get('Device', ''), 'x': left, 'y': top,
                'width': right - left, 'height': bottom - top}
    except (OSError, win32api.error, ValueError, KeyError):
        return None


def game_geometry(display):
    """Stable capture context; ignore minimized or temporarily unavailable windows."""
    if not display:
        return None
    try:
        hwnd = win32gui.FindWindow(None, 'ELDEN RING™')
        if not hwnd or win32gui.IsIconic(hwnd):
            return None
        rect = tuple(win32gui.GetWindowRect(hwnd))
        if rect[2] <= rect[0] or rect[3] <= rect[1]:
            return None
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        style &= win32con.WS_POPUP | win32con.WS_CAPTION | win32con.WS_THICKFRAME
        return [display['name'], display['x'], display['y'], display['width'],
                display['height'], *rect, style]
    except (OSError, win32api.error, ValueError, KeyError):
        return None


def compatible_capture_geometry(saved, current):
    """Keep calibration across backends only for the same borderless full screen.

    Screen capture includes the whole monitor, whereas WGC includes only the
    client area. Their context formats differ even when those pixels coincide.
    A windowed capture, resize or unknown context still needs recalibration.
    """
    if saved == current:
        return True
    if not all(isinstance(value, (list, tuple)) for value in (saved, current)):
        return False
    for window, screen in ((saved, current), (current, saved)):
        if (len(window) != 7 or window[0] != 'wgc' or len(screen) != 10 or
                not isinstance(screen[0], str) or not screen[0] or screen[0] == 'wgc' or
                not all(type(value) is int for value in (*window[1:], *screen[1:]))):
            continue
        _, hwnd, pid, left, top, right, bottom = window
        _, x, y, width, height, screen_left, screen_top, screen_right, screen_bottom, style = screen
        if (hwnd <= 0 or pid <= 0 or width <= 0 or height <= 0 or
                style & (win32con.WS_CAPTION | win32con.WS_THICKFRAME)):
            return False
        return ((left, top, right, bottom) == (x, y, x + width, y + height) ==
                (screen_left, screen_top, screen_right, screen_bottom))
    return False


def capture(display, filename=None, region=None):
    x, y, width, height = (display[key] for key in ('x', 'y', 'width', 'height'))
    if region is not None:
        left, top, w, h = (int(value) for value in region)
        if left < 0 or top < 0 or w <= 0 or h <= 0 or left + w > width or top + h > height:
            raise ValueError('Capture region outside display')
        x, y, width, height = x + left, y + top, w, h
    image = ImageGrab.grab(bbox=(x, y, x + width, y + height), all_screens=True)
    if filename:
        image.save(filename)
    return image


def capture_profile_frame():
    """Capture only the visible game client, excluding window borders and desktop."""
    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or win32gui.GetWindowText(hwnd) not in ('ELDEN RING™', 'ELDEN RING'):
            return None
        state = window_state(hwnd)
        if not state:
            return None
        left, top, right, bottom = state['client']
        with physical_coordinates():
            image = capture({'x': left, 'y': top, 'width': right - left, 'height': bottom - top})
        # Discard a frame taken during Alt-Tab, a resize or a window move.
        if hwnd != win32gui.GetForegroundWindow() or window_state(hwnd) != state:
            return None
        return image
    except win32gui.error:
        return None
