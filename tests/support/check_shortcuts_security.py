"""Exercise shortcut request security in an isolated tracker import."""
import os
import sys
import types
from pathlib import Path
from unittest.mock import patch

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root))

directory = os.environ['TRACKER_SECURITY_TEST_DIR']
if directory:
    os.environ['APPDATA'] = directory
    os.environ['LOCALAPPDATA'] = directory
    os.environ.pop('ELDEN_TRACKER_LOCAL_TEST', None)
    from application import error_reports, runtime_paths

    images = Path(directory) / 'images'
    images.mkdir()
    runtime_paths.image_dir = lambda: images
    error_reports.report = lambda *args, **kwargs: None
    error_reports.start = lambda: None
    module = types.ModuleType('__main__')
    module.__file__ = str(root / 'ELDENRING_Tracker.py')
    module.__dict__['__name__'] = 'isolated_shortcuts_security'
    sys.modules['__main__'] = module
    exec(compile(Path(module.__file__).read_bytes(), module.__file__, 'exec'), module.__dict__)

    client = module.app.test_client()
    client.set_cookie('tracker_session', module._LOCAL_SESSION, domain='127.0.0.1')
    cases = (
        ('http://127.0.0.1:5000', 'https://evil.example', 403, False),
        ('http://evil.example', 'http://127.0.0.1:5000', 403, False),
        ('http://127.0.0.1:5000', 'http://127.0.0.1:5000', 200, True),
    )
    for base, origin, status, invoked in cases:
        with patch.object(module.shortcuts, 'create_shortcut', return_value='created') as handler:
            response = client.post('/shortcuts', json={'target': 'desktop'}, base_url=base,
                                   headers={'Origin': origin})
        assert response.status_code == status, response.status_code
        assert handler.called is invoked
    client.delete_cookie('tracker_session', domain='127.0.0.1')
    with patch.object(module.shortcuts, 'create_shortcut') as handler:
        response = client.post('/shortcuts', json={'target': 'desktop'}, base_url='http://127.0.0.1:5000')
    assert response.status_code == 403
    assert not handler.called
