"""Compare CLI/persistent OCR on identical private pixels, without app startup.

No text, image or personal data is included in the timing report. This tool
never processes tracking events or modifies tracker settings/statistics.
"""
import argparse
import json
import math
import os
from pathlib import Path
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--model', default='fra')
    parser.add_argument('--top', type=float, default=0)
    parser.add_argument('--bottom', type=float, default=1)
    parser.add_argument('--rounds', type=int, default=24)
    parser.add_argument('--exe', type=Path, help='Optional packaged worker executable')
    args = parser.parse_args()
    if not 0 <= args.top < args.bottom <= 1 or not 2 <= args.rounds <= 200:
        parser.error('Invalid bounds or rounds')
    output = args.output.resolve()
    if output.is_relative_to(ROOT) or output.exists():
        parser.error('Use a new report file outside the repository')

    import cv2
    import numpy as np
    from PIL import Image
    from pytesseract import pytesseract
    from application import game_ocr, ocr_runner
    from application.runtime_paths import RESOURCE_DIR, tesseract_path
    from unittest.mock import patch

    os.environ['TESSDATA_PREFIX'] = str(RESOURCE_DIR / 'locales/tessdata')
    pytesseract.tesseract_cmd = tesseract_path()
    if args.exe:
        executable = args.exe.resolve()
        if not executable.is_file():
            parser.error('Worker executable missing')
        game_ocr.RESOURCE_DIR = executable.parent / '_internal' / 'application'
        if not (game_ocr.RESOURCE_DIR / 'locales/tessdata').is_dir():
            parser.error('Packaged OCR models missing')
        game_ocr.worker_command = lambda model: [str(executable), '--ocr-worker', model]
    with Image.open(args.image) as image:
        if image.width * image.height > game_ocr.MAX_IMAGE:
            parser.error('Image too large')
        image = image.convert('RGB').crop((0, int(args.top * image.height), image.width,
                                           int(args.bottom * image.height)))
        gray = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2GRAY)
    config = '--psm 6 --oem 1'
    durations = {'cli': [], 'persistent': []}
    matches = True
    with patch.dict(os.environ, {'ELDEN_TRACKER_OCR_BACKEND': 'auto'}), game_ocr.GameOcrSession() as session:
        # Include startup separately; steady-state comparisons alternate order.
        start = time.perf_counter()
        session.image_to_data(gray, lang=args.model, config=config)
        startup_ms = (time.perf_counter() - start) * 1000
        for index in range(args.rounds):
            results = {}
            for mode in (('cli', 'persistent') if index % 2 == 0 else ('persistent', 'cli')):
                start = time.perf_counter()
                reader = ocr_runner if mode == 'cli' else session
                results[mode] = reader.image_to_data(gray, lang=args.model, config=config)
                durations[mode].append((time.perf_counter() - start) * 1000)
            matches = matches and results['cli'] == results['persistent']
        native = not session.failed and session.worker is not None
    summary = {'dimensions': [gray.shape[1], gray.shape[0]], 'rounds': args.rounds,
               'identical_results': matches, 'native_worker_used': native, 'startup_ms': startup_ms}
    for mode, values in durations.items():
        summary[mode] = {'median_ms': statistics.median(values),
                         'p95_ms': sorted(values)[math.ceil(len(values) * .95) - 1]}
    output.write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2))
    return 0 if matches and native else 1


if __name__ == '__main__':
    raise SystemExit(main())
