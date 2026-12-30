import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("agy_image", ROOT / "tools" / "agy_image.py")
agy_image = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(agy_image)


class AgyImage(unittest.TestCase):
    def test_prompt_passes_reference_paths_and_aspect_ratio(self):
        prompt = agy_image.build_prompt("paint this", ["a.png", "b.png"], "nb3_test", "4:3", "2K")
        self.assertIn('- AspectRatio: "4:3"', prompt)
        self.assertIn('- ImagePaths: ["', prompt)
        self.assertIn("a.png", prompt)
        self.assertIn("b.png", prompt)
        self.assertIn("2K", prompt)
        self.assertNotIn("ImagePaths", agy_image.build_prompt("paint this", [], "nb3_test", "1:1", "1K"))

    def test_save_does_not_relabel_jpeg_as_png(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "artifact.jpg"
            source.write_bytes(b"\xff\xd8\xfftest")
            destination = agy_image.save_artifact(source, root / "answer.png")
            self.assertEqual(destination, root / "answer.jpg")
            self.assertEqual(destination.read_bytes(), source.read_bytes())

    def test_main_copies_the_new_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / "prompt.txt"
            prompt.write_text("paint a pixel")
            artifact = root / "nb3_test_123.png"
            artifact.write_bytes(b"\x89PNG\r\n\x1a\ntest")
            result = SimpleNamespace(returncode=0, stdout=json.dumps({
                "status": "SUCCESS", "response": str(artifact)
            }), stderr="")
            with patch.object(agy_image.subprocess, "run", return_value=result), \
                 patch.object(agy_image.uuid, "uuid4", return_value=SimpleNamespace(hex="test")):
                self.assertEqual(agy_image.main(["--out", str(root / "out.png"), "--prompt-file", str(prompt)]), 0)
            self.assertEqual((root / "out.png").read_bytes(), artifact.read_bytes())

    def test_missing_artifact_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / "prompt.txt"
            prompt.write_text("paint a pixel")
            result = SimpleNamespace(returncode=0, stdout=json.dumps({
                "status": "SUCCESS", "response": "HTTP 503: no capacity"
            }), stderr="")
            with patch.object(agy_image.subprocess, "run", return_value=result):
                with self.assertRaisesRegex(RuntimeError, "no image artifact"):
                    agy_image.main(["--out", str(root / "out.png"), "--prompt-file", str(prompt)])


if __name__ == "__main__":
    unittest.main()
