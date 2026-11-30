"""Real WGC smoke test on disposable windows only; never captures the game."""
import argparse
import ctypes
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import win32api
import win32con
import win32gui
from application import wgc_capture


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--exe')
    parser.add_argument('--legacy-worker-protocol', action='store_true')
    args = parser.parse_args()
    if args.exe:
        wgc_capture.worker_command = lambda hwnd, pid: [args.exe, '--wgc-worker', str(hwnd), str(pid), '--border-status']
    if args.legacy_worker_protocol:
        command = wgc_capture.worker_command
        wgc_capture.worker_command = lambda hwnd, pid: [arg for arg in command(hwnd, pid) if arg != '--border-status']
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    color = [win32api.RGB(200, 40, 20)]

    def paint(hwnd, message, wp, lp):
        if message == win32con.WM_PAINT:
            dc, ps = win32gui.BeginPaint(hwnd)
            brush = win32gui.CreateSolidBrush(color[0] if hwnd == target[0] else win32api.RGB(20, 40, 220))
            win32gui.FillRect(dc, win32gui.GetClientRect(hwnd), brush)
            win32gui.DeleteObject(brush)
            win32gui.EndPaint(hwnd, ps)
            return 0
        return win32gui.DefWindowProc(hwnd, message, wp, lp)

    cls = win32gui.WNDCLASS()
    cls.hInstance = win32api.GetModuleHandle(None)
    cls.lpszClassName = 'TrackerWgcSmoke' + str(os.getpid())
    cls.lpfnWndProc = paint
    atom = win32gui.RegisterClass(cls)
    target = [None]
    cover = None
    worker = None
    try:
        target[0] = win32gui.CreateWindowEx(win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE,
            atom, 'Tracker capture test', win32con.WS_OVERLAPPEDWINDOW, 80, 80, 440, 320, 0, 0, cls.hInstance, None)
        win32gui.ShowWindow(target[0], win32con.SW_SHOWNOACTIVATE)
        cover = win32gui.CreateWindowEx(win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE,
            atom, 'Tracker capture test cover', win32con.WS_POPUP, 70, 70, 460, 340, 0, 0, cls.hInstance, None)
        win32gui.ShowWindow(cover, win32con.SW_SHOWNOACTIVATE)
        win32gui.SetWindowPos(cover, win32con.HWND_TOP, 70, 70, 460, 340, win32con.SWP_NOACTIVATE)
        worker = wgc_capture.WindowCaptureWorker(target[0], os.getpid())

        def wait_color(expected):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                win32gui.InvalidateRect(target[0], None, False)
                win32gui.InvalidateRect(cover, None, False)
                win32gui.PumpWaitingMessages()
                frame = worker.frame()
                if frame is not None and frame.getpixel((12, 12)) == expected:
                    bounds = win32gui.GetClientRect(target[0])
                    assert frame.size == (bounds[2], bounds[3]), (frame.size, bounds)
                    return frame
            raise AssertionError('Expected fresh window content was not captured')

        wait_color((200, 40, 20))
        print('Borderless capture permission: ' + worker.border_status, flush=True)
        print('Covered window: correct client pixels, no covering-window pixels.', flush=True)
        color[0] = win32api.RGB(40, 200, 20)
        wait_color((40, 200, 20))
        print('Fresh changed content behind cover: passed.', flush=True)
        worker.close()
        worker = None
        win32gui.SetWindowPos(target[0], 0, 80, 80, 380, 260, win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER)
        worker = wgc_capture.WindowCaptureWorker(target[0], os.getpid())
        wait_color((40, 200, 20))
        print('Resized client coordinates: passed.', flush=True)
        worker._process.kill()
        worker._process.wait(timeout=5)
        try:
            worker.frame()
        except OSError:
            print('Native worker failure contained: passed.', flush=True)
        else:
            raise AssertionError('Dead worker was accepted')
    finally:
        if worker:
            worker.close()
        for hwnd in (cover, target[0]):
            if hwnd and win32gui.IsWindow(hwnd):
                win32gui.DestroyWindow(hwnd)
        win32gui.UnregisterClass(atom, cls.hInstance)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='tracker-wgc-smoke-') as directory:
        os.environ['APPDATA'] = directory
        os.environ['LOCALAPPDATA'] = directory
        main()
        assert not list(Path(directory).rglob('*.db')), 'Capture helper initialized tracker data'
