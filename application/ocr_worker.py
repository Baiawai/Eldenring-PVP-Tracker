"""Persistent Tesseract C API, isolated from the tracker and its databases.

The library, models, OEM and PSM are the same as the command-line reader.
Only model initialization is reused; image results/adaptation are cleared.
"""
import ctypes
import os
from pathlib import Path
import re
import struct

REQUEST = struct.Struct('<4sIII')
RESPONSE = struct.Struct('<4sI')
MAX_IMAGE = 64 * 1024 * 1024
MAX_RESULT = 4 * 1024 * 1024
TSV_HEADER = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'


def read_exact(stream, size):
    result = bytearray()
    while len(result) < size:
        part = stream.read(size - len(result))
        if not part:
            raise EOFError('ocr_pipe_closed')
        result.extend(part)
    return bytes(result)


def write_all(stream, data):
    remaining = memoryview(data)
    while remaining:
        size = stream.write(remaining)
        if not size:
            raise OSError('ocr_pipe_closed')
        remaining = remaining[size:]


class Engine:
    def __init__(self, model):
        from application.runtime_paths import tesseract_path
        if not re.fullmatch(r'[a-z_]+', model):
            raise ValueError('invalid_ocr_model')
        directory = Path(tesseract_path()).parent
        with os.add_dll_directory(str(directory)):
            self.lib = ctypes.CDLL(str(directory / 'libtesseract-5.5.dll'))
        pointer, integer, string = ctypes.c_void_p, ctypes.c_int, ctypes.c_char_p
        signatures = {
            'TessBaseAPICreate': ([], pointer),
            'TessBaseAPIInit2': ([pointer, string, string, integer], integer),
            'TessBaseAPISetPageSegMode': ([pointer, integer], None),
            'TessBaseAPISetImage': ([pointer, string, integer, integer, integer, integer], None),
            'TessBaseAPIGetTsvText': ([pointer, integer], pointer),
            'TessDeleteText': ([pointer], None),
            'TessBaseAPIClear': ([pointer], None),
            'TessBaseAPIClearAdaptiveClassifier': ([pointer], None),
            'TessBaseAPIDelete': ([pointer], None),
        }
        for name, (arguments, result) in signatures.items():
            function = getattr(self.lib, name)
            function.argtypes, function.restype = arguments, result
        self.handle = self.lib.TessBaseAPICreate()
        if not self.handle:
            raise OSError('ocr_create_failed')
        if self.lib.TessBaseAPIInit2(self.handle, os.environ['TESSDATA_PREFIX'].encode('utf-8'),
                                     model.encode('ascii'), 1):
            self.close()
            raise OSError('ocr_init_failed')
        self.lib.TessBaseAPISetPageSegMode(self.handle, 6)

    def recognize(self, width, height, pixels):
        self.lib.TessBaseAPISetImage(self.handle, pixels, width, height, 1, width)
        text = self.lib.TessBaseAPIGetTsvText(self.handle, 0)
        try:
            if not text:
                raise OSError('ocr_result_missing')
            result = TSV_HEADER.encode('ascii') + ctypes.string_at(text)
            if len(result) > MAX_RESULT:
                raise OSError('ocr_result_too_large')
            return result
        finally:
            if text:
                self.lib.TessDeleteText(text)
            self.lib.TessBaseAPIClear(self.handle)
            self.lib.TessBaseAPIClearAdaptiveClassifier(self.handle)

    def close(self):
        if self.handle:
            self.lib.TessBaseAPIDelete(self.handle)
            self.handle = None


def run(arguments):
    if len(arguments) != 1:
        return 2
    engine = None
    try:
        # Explicit descriptors also work in a windowless PyInstaller executable.
        import msvcrt
        for descriptor in (0, 1):
            msvcrt.setmode(descriptor, os.O_BINARY)
        with os.fdopen(os.dup(0), 'rb', buffering=0) as source, \
             os.fdopen(os.dup(1), 'wb', buffering=0) as destination:
            engine = Engine(arguments[0])
            while True:
                magic, width, height, size = REQUEST.unpack(read_exact(source, REQUEST.size))
                if magic != b'OCR1' or not width or not height or size != width * height or size > MAX_IMAGE:
                    raise ValueError('invalid_ocr_image')
                result = engine.recognize(width, height, read_exact(source, size))
                write_all(destination, RESPONSE.pack(b'TSV1', len(result)))
                write_all(destination, result)
    except EOFError:
        return 0
    except (OSError, ValueError, KeyError, AttributeError, struct.error):
        return 1
    finally:
        if engine is not None:
            engine.close()
