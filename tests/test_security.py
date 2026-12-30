import importlib.util
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SCENE = ROOT / 'skills' / 'nb3-pixel-scene-craft'

try:
    import numpy as np
except ImportError:
    np = None
try:
    from PIL import Image
except ImportError:
    Image = None
try:
    import scipy
except ImportError:
    scipy = None


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def toapis():
    return module('toapis_security_test', SCENE / 'scripts' / 'toapis_nb3.py')


def walkmap():
    return module('walkmap_security_test', SCENE / 'kit' / 'walkmap.py')


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self):
        return b'{"ok": true}'


class FakeOpener:
    def __init__(self):
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        return FakeResponse()


class Credentials(unittest.TestCase):
    def request(self, base):
        with tempfile.TemporaryDirectory() as td, mock.patch.dict(os.environ, {'TOAPIS_API_KEY': 'secret'}):
            desk = toapis().Desk(SimpleNamespace(env_file=None, base=base), td)
            desk.opener = FakeOpener()
            desk.call('/images/generations', b'{}')
            return desk.opener.requests[0]

    def test_key_goes_only_to_the_official_origin(self):
        official = self.request('https://api.toapis.com/v1')
        self.assertEqual(official.get_header('Authorization'), 'Bearer secret')
        custom = self.request('https://example.test/v1')
        self.assertIsNone(custom.get_header('Authorization'))
        self.assertEqual(custom.full_url, 'https://example.test/v1/images/generations')

    def test_redirect_drops_key_on_a_different_origin(self):
        m = toapis()
        request = urllib.request.Request('https://api.toapis.com/v1/x', headers={'Authorization': 'Bearer secret'})
        handler = m.SafeRedirectHandler()
        other = handler.redirect_request(request, None, 302, 'Found', {}, 'https://example.test/steal')
        self.assertIsNone(other.get_header('Authorization'))
        same = handler.redirect_request(request, None, 302, 'Found', {}, 'https://api.toapis.com/v1/y')
        self.assertEqual(same.get_header('Authorization'), 'Bearer secret')

    def test_base_must_be_https_without_credentials_or_query(self):
        for value in ('http://example.test/v1', 'https://user@example.test/v1', 'https://example.test/v1?x=1'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                toapis().base_url(value)


@unittest.skipUnless(np is not None and Image is not None and scipy is not None, 'NumPy, Pillow and SciPy are required')
class SafeInputs(unittest.TestCase):
    def test_pickle_payload_is_not_deserialized(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            marker = root / 'pickle-executed'

            class Payload:
                def __reduce__(self):
                    return os.system, ('touch ' + shlex.quote(str(marker)),)

            npz = root / 'bad.npz'
            np.savez(npz, names=np.array([Payload()], dtype=object))
            result = subprocess.run(
                [sys.executable, str(SCENE / 'scripts' / 'maps_from_passes.py'), str(npz), str(root / 'out')],
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(marker.exists(), result.stdout + result.stderr)

    def test_starter_walk_settings_are_literal_data(self):
        settings = walkmap().load_walk_settings(SCENE / 'starter_scene' / 'walk.py')
        self.assertEqual(settings['NAME'], 'Heron Mill')
        self.assertEqual(settings['SPAWN'], (-1.6, -8.0, 0))
        self.assertEqual(settings['NAMES'], {'bench': 'Bench'})

    def test_nested_dict_settings_are_supported(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'walk.py'
            path.write_text("LINKS = [dict(id='round', a=(1, 2, 3), b=(4, 5, 6), r=.9)]\n", encoding='utf8')
            self.assertEqual(walkmap().load_walk_settings(path)['LINKS'][0]['id'], 'round')

    def test_executable_walk_settings_are_rejected_without_running(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            marker = root / 'walk-executed'
            path = root / 'walk.py'
            path.write_text("import os\nos.system('touch " + str(marker) + "')\n", encoding='utf8')
            with self.assertRaises(ValueError):
                walkmap().load_walk_settings(path)
            self.assertFalse(marker.exists())


@unittest.skipUnless(shutil.which('node'), 'Node.js is required')
class JavaScriptArguments(unittest.TestCase):
    def test_film_rejects_or_serializes_coordinates(self):
        library = (SCENE / 'kit' / 'tools' / 'film_lib.mjs').as_uri()
        code = f"""
import {{ coordinates, spotExpression }} from '{library}';
const names = ['jetty', 'bench_1'];
if (spotExpression('1.5,-2,3', names) !== '[1.5,-2,3]') throw new Error('coordinate serialization');
if (!spotExpression('jetty', names).includes('jetty')) throw new Error('named place');
for (const bad of ['1,2,3);globalThis.compromised=true;//', '1,2', '1,2,Infinity', '1,2,1e999']) {{
  let rejected = false;
  try {{ spotExpression(bad, names); }} catch {{ rejected = true; }}
  if (!rejected) throw new Error('accepted unsafe coordinate: ' + bad);
}}
"""
        result = subprocess.run(['node', '--input-type=module', '-e', code], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which('magick') and Image is not None, 'ImageMagick and Pillow are required')
    def test_image_magick_filename_cannot_inject_a_shell_command(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            malicious = root / 'a"; touch marker; #.png'
            other = root / 'other.png'
            output = root / 'overlay.png'
            Image.new('RGB', (2, 2), (200, 30, 40)).save(malicious)
            Image.new('RGB', (2, 2), (20, 40, 200)).save(other)
            result = subprocess.run(
                ['node', str(SCENE / 'scripts' / 'domino_pixel_pipeline.mjs'), 'overlay',
                 '--a', str(malicious), '--b', str(other), '--out', str(output), '--pct', '50'],
                cwd=root, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(output.exists())
            self.assertFalse((root / 'marker').exists())


if __name__ == '__main__':
    unittest.main()
