import base64
import importlib.util
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("agy_image", ROOT / "tools" / "agy_image.py")
agy_image = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(agy_image)

PNG = b"\x89PNG\r\n\x1a\ntest"


def response(payload):
    return io.BytesIO(json.dumps(payload).encode())


def status_result(recipe, edit=False, endpoint="http://127.0.0.1:11443/v1"):
    return SimpleNamespace(
        returncode=0,
        stdout=json.dumps({
            "models": {
                recipe: {
                    "unit": "active",
                    "sub_state": "running",
                    "endpoint": endpoint,
                    "edit": edit,
                }
            }
        }),
        stderr="",
    )


class LocalImage(unittest.TestCase):
    def test_dimensions_use_a_server_safe_long_edge(self):
        self.assertEqual(agy_image.dimensions("16:9", "2K"), (2048, 1152))
        self.assertEqual(agy_image.dimensions("3:4", "1K"), (768, 1024))
        with self.assertRaises(ValueError):
            agy_image.dimensions("16-9", "1K")

    def test_save_does_not_relabel_jpeg_as_png(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            destination = agy_image.save_image(b"\xff\xd8\xfftest", root / "answer.png")
            self.assertEqual(destination, root / "answer.jpg")
            self.assertEqual(destination.read_bytes(), b"\xff\xd8\xfftest")

    def test_text_only_uses_z_image_generations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / "prompt.txt"
            prompt.write_text("paint a pixel")
            key = root / "key"
            key.write_text("test-key")
            output = root / "out.png"
            payload = {"data": [{"b64_json": base64.b64encode(PNG).decode()}]}
            with patch.object(agy_image.subprocess, "run", return_value=status_result(agy_image.TEXT_RECIPE)), \
                 patch.object(agy_image.urllib.request, "urlopen", return_value=response(payload)) as urlopen:
                self.assertEqual(agy_image.main([
                    "--out", str(output), "--prompt-file", str(prompt), "--key-file", str(key),
                    "--size", "1:1", "--resolution", "1K",
                ]), 0)
            request = urlopen.call_args.args[0]
            self.assertEqual(request.full_url, "http://127.0.0.1:11443/v1/images/generations")
            body = json.loads(request.data)
            self.assertEqual(body["model"], agy_image.TEXT_RECIPE)
            self.assertEqual(body["size"], "1024x1024")
            self.assertEqual(output.read_bytes(), PNG)

    def test_references_use_the_edit_model_and_multipart_images(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / "prompt.txt"
            prompt.write_text("change the pose")
            key = root / "key"
            key.write_text("test-key")
            reference = root / "reference.png"
            reference.write_bytes(PNG)
            output = root / "out.png"
            payload = {"data": [{"b64_json": base64.b64encode(PNG).decode()}]}
            status = status_result(
                agy_image.EDIT_RECIPE, edit=True, endpoint="http://127.0.0.1:11447/v1"
            )
            with patch.object(agy_image.subprocess, "run", return_value=status), \
                 patch.object(agy_image.urllib.request, "urlopen", return_value=response(payload)) as urlopen:
                self.assertEqual(agy_image.main([
                    "--out", str(output), "--prompt-file", str(prompt), "--key-file", str(key),
                    "--refs", str(reference), "--size", "4:3", "--resolution", "1K",
                ]), 0)
            request = urlopen.call_args.args[0]
            self.assertEqual(request.full_url, "http://127.0.0.1:11447/v1/images/edits")
            self.assertIn(b'name="image[]"', request.data)
            self.assertIn(PNG, request.data)
            self.assertIn(b"1024x768", request.data)
            self.assertEqual(output.read_bytes(), PNG)

    def test_text_only_recipe_cannot_silently_ignore_references(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / "prompt.txt"
            prompt.write_text("change the pose")
            reference = root / "reference.png"
            reference.write_bytes(PNG)
            with patch.object(agy_image.subprocess, "run", return_value=status_result(agy_image.TEXT_RECIPE)):
                with self.assertRaisesRegex(RuntimeError, "does not support reference images"):
                    agy_image.main([
                        "--out", str(root / "out.png"), "--prompt-file", str(prompt),
                        "--refs", str(reference), "--model", agy_image.TEXT_RECIPE,
                    ])

    def test_http_error_does_not_create_an_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / "prompt.txt"
            prompt.write_text("paint a pixel")
            key = root / "key"
            key.write_text("test-key")
            output = root / "out.png"
            error = urllib.error.HTTPError(
                "http://127.0.0.1:11443/v1/images/generations", 503, "busy", {},
                io.BytesIO(b'{"error":"busy"}'),
            )
            with patch.object(agy_image.subprocess, "run", return_value=status_result(agy_image.TEXT_RECIPE)), \
                 patch.object(agy_image.urllib.request, "urlopen", side_effect=error):
                with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
                    agy_image.main([
                        "--out", str(output), "--prompt-file", str(prompt), "--key-file", str(key),
                    ])
            self.assertFalse(output.exists())

    def test_upscale_repeats_require_a_1k_base(self):
        self.assertEqual(agy_image.upscale_repeats(1024, 576), 1)
        for width, height in [(2048, 1152), (4096, 2304)]:
            with self.assertRaisesRegex(RuntimeError, "requires a 1K generated image"):
                agy_image.upscale_repeats(width, height)

    def test_upscale_rejects_explicit_2k_base(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / "prompt.txt"
            prompt.write_text("paint a pixel")
            output = root / "out.png"
            with patch.object(agy_image, "local_model") as local, \
                 patch.object(agy_image.sys, "stderr", new=io.StringIO()):
                with self.assertRaises(SystemExit):
                    agy_image.main([
                        "--out", str(output), "--prompt-file", str(prompt),
                        "--resolution", "2K", "--upscale", "4K",
                    ])
            local.assert_not_called()
            self.assertFalse(output.exists())

    def test_upscale_uses_native_api_and_preserves_transparent_alpha(self):
        capabilities = {
            "upscale": True,
            "upscalers": [{"name": agy_image.UPSCALE_MODEL, "model": True, "image_upscale": True}],
        }
        answer = {
            "images": [{"b64_json": base64.b64encode(PNG).decode()}],
            "width": 4096,
            "height": 2304,
            "scale": 4,
            "repeats": 1,
        }
        with patch.object(agy_image, "image_info", return_value=(1024, 576, False)), \
             patch.object(agy_image, "read_json_response", side_effect=[capabilities, answer]) as read, \
             patch.object(agy_image, "preserve_alpha", return_value=b"alpha-result") as alpha:
            result = agy_image.upscale_image(PNG, "http://127.0.0.1:11443/v1", "test-key", 10)
        self.assertEqual(result, b"alpha-result")
        request = read.call_args_list[1].args[0]
        self.assertEqual(request.full_url, "http://127.0.0.1:11443/sdcpp/v1/upscale")
        body = json.loads(request.data)
        self.assertEqual(body["upscaler"], agy_image.UPSCALE_MODEL)
        self.assertEqual(body["repeats"], 1)
        alpha.assert_called_once_with(PNG, PNG, 4096, 2304)

    def test_upscale_requires_the_advertised_ai_capability(self):
        with patch.object(agy_image, "image_info", return_value=(1024, 576, True)), \
             patch.object(agy_image, "read_json_response", return_value={"upscale": False, "upscalers": []}):
            with self.assertRaisesRegex(RuntimeError, "no compatible RealESRGAN x4 upscaler"):
                agy_image.upscale_image(PNG, "http://127.0.0.1:11443/v1", "test-key", 10)

    def test_upscale_failure_does_not_create_an_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / "prompt.txt"
            prompt.write_text("paint a pixel")
            key = root / "key"
            key.write_text("test-key")
            output = root / "out.png"
            model = {"endpoint": "http://127.0.0.1:11443/v1", "edit": False}
            with patch.object(agy_image, "local_model", return_value=model), \
                 patch.object(agy_image, "generate", return_value=PNG) as generate, \
                 patch.object(agy_image, "upscale_image", side_effect=RuntimeError("upscale failed")):
                with self.assertRaisesRegex(RuntimeError, "upscale failed"):
                    agy_image.main([
                        "--out", str(output), "--prompt-file", str(prompt), "--key-file", str(key),
                        "--upscale", "4K",
                    ])
            self.assertFalse(output.exists())
            self.assertEqual(generate.call_args.args[3:5], (1024, 576))


if __name__ == "__main__":
    unittest.main()
