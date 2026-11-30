"""Read WGC frames without OCR, tracking state, database initialization or input.

The explicitly chosen output directory contains private screenshots. This tool
intentionally observes Steam's overlay instead of applying the production gate.
"""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.is_relative_to(ROOT):
        parser.error('Choose a private output directory outside the repository')
    output.mkdir(parents=True, exist_ok=False)
    import win32gui
    from application import capture_display
    from application.wgc_capture import WindowCaptureWorker
    hwnd = win32gui.FindWindow(None, 'ELDEN RING™')
    state = capture_display.window_state(hwnd)
    report = {'window_available': bool(state), 'frames': [], 'error': None}
    if state:
        worker = WindowCaptureWorker(hwnd, state['pid'])
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and len(report['frames']) < 3:
                frame = worker.frame()
                if frame is None:
                    continue
                name = f'frame-{len(report["frames"])+1}.png'
                frame.save(output / name)
                report['frames'].append({'file': name, 'size': list(frame.size),
                                         'overlay_detected': capture_display.overlay_blocks(hwnd),
                                         'game_foreground': win32gui.GetForegroundWindow() == hwnd})
                time.sleep(.25)
        except (OSError, RuntimeError) as error:
            report['error'] = str(error)
        finally:
            report['border_status'] = worker.border_status
            worker.close()
    (output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if report['frames'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
