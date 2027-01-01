"""Native capture child: no tracker initialization, database, network or game injection."""
import ctypes
from ctypes import wintypes
import os
import sys
import threading


def client_crop(hwnd, width, height):
    import win32gui
    # WGC captures the DWM surface, which excludes the invisible resize border.
    rect = wintypes.RECT()
    result = ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect))
    if result != 0:
        raise OSError('window_bounds_unavailable')
    left, top, right, bottom = win32gui.GetClientRect(hwnd)
    start = win32gui.ClientToScreen(hwnd, (left, top))
    end = win32gui.ClientToScreen(hwnd, (right, bottom))
    if (width, height) == (right - left, bottom - top):
        return (0, 0, width, height)
    if (width, height) != (rect.right - rect.left, rect.bottom - rect.top):
        raise OSError('window_resizing')
    crop = (start[0] - rect.left, start[1] - rect.top, end[0] - rect.left, end[1] - rect.top)
    if not (0 <= crop[0] < crop[2] <= width and 0 <= crop[1] < crop[3] <= height):
        raise OSError('invalid_client_bounds')
    return crop


def run(arguments):
    if len(arguments) not in (2, 3) or (len(arguments) == 3 and arguments[2] != '--border-status'):
        return 2
    try:
        hwnd, pid = map(int, arguments[:2])
        report_border = len(arguments) == 3
        if hwnd <= 0 or pid <= 0:
            return 2
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        import win32gui
        import win32process
        import msvcrt
        from windows_capture import WindowsCapture
        from application.wgc_capture import HEADER, MAX_BYTES
        from application.wgc_border import STATUS, request_borderless_access, draw_border_for
        if not win32gui.IsWindow(hwnd) or win32process.GetWindowThreadProcessId(hwnd)[1] != pid:
            return 2
        # pythonw / a windowless PyInstaller EXE can have sys.std* == None.
        source = os.fdopen(os.dup(0), 'rb', buffering=0)
        output = os.fdopen(os.dup(1), 'wb', buffering=0)
        msvcrt.setmode(source.fileno(), os.O_BINARY)
        msvcrt.setmode(output.fileno(), os.O_BINARY)
        wanted = threading.Event()

        def commands():
            while source.read(1) == b'F':
                wanted.set()
            # The parent exited. Do not leave an orphan graphics session.
            os._exit(0)

        threading.Thread(target=commands, daemon=True).start()
        # Notify the parent before Windows can display a consent prompt. The
        # parent's screen fallback keeps working while permission is pending.
        if report_border:
            output.write(HEADER.pack(b'WGB1', 0, STATUS['pending'], 0, 0))
        border_status = request_borderless_access()
        if report_border:
            output.write(HEADER.pack(b'WGB1', 0, STATUS[border_status], 0, 0))
        # Optional WGC properties are versioned separately. Leave newer
        # secondary-window/interval properties at the OS default on Windows 10.
        cursor = False if sys.getwindowsversion().build >= 19041 else None
        capture = WindowsCapture(window_hwnd=hwnd, cursor_capture=cursor,
                                 draw_border=draw_border_for(border_status))

        @capture.event
        def on_frame_arrived(frame, control):
            if not wanted.is_set():
                return
            if (not win32gui.IsWindow(hwnd) or win32gui.IsIconic(hwnd) or
                    win32process.GetWindowThreadProcessId(hwnd)[1] != pid):
                control.stop()
                return
            if frame.width * frame.height * 4 > MAX_BYTES:
                control.stop()
                return
            try:
                crop = client_crop(hwnd, frame.width, frame.height)
            except OSError:
                return
            wanted.clear()
            # Copy before returning the native frame to WGC's pool.
            pixels = frame.frame_buffer[crop[1]:crop[3], crop[0]:crop[2], :3][:, :, ::-1].copy()
            height, width = pixels.shape[:2]
            data = pixels.tobytes()
            header = HEADER.pack(b'WGC1', frame.timespan / 10_000_000, width, height, len(data))
            for block in (header, data):
                view = memoryview(block)
                while view:
                    sent = output.write(view)
                    if not sent:
                        control.stop()
                        return
                    view = view[sent:]

        @capture.event
        def on_closed():
            pass

        # A static surface may only be delivered once. Starting before the
        # command thread consumes the first F would discard that sole frame.
        # The command reader also exits this process on parent disconnect.
        if not wanted.wait(timeout=5.0):
            return 1
        capture.start()
        return 0
    except Exception:
        return 1
