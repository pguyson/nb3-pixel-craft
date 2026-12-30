#!/usr/bin/env python3
"""Generate one image with Antigravity CLI (``agy``), without an API key.

  python3 /path/to/agy_image.py --out raw/card.png --prompt-file card.txt \
      --refs card.png pose.png --size 4:3 --resolution 2K

The prompt is sent to agy's built-in image-generator subagent. AGY chooses the
final image format and resolution; the printed path is the real output path.
No ToAPIs key, HTTP client, or --dangerously-skip-permissions is used.
"""
import argparse
import json
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

IMAGE_RE = re.compile(r"(/[^\s<>`\"'\[\]()]+?\.(?:png|jpe?g|webp|gif))", re.I)
FORMATS = {
    "png": b"\x89PNG\r\n\x1a\n",
    "jpg": b"\xff\xd8\xff",
    "gif": b"GIF8",
    "webp": b"RIFF",
}


def image_format(path):
    with path.open("rb") as file:
        data = file.read(12)
    for name, magic in FORMATS.items():
        if data.startswith(magic) and (name != "webp" or data[8:12] == b"WEBP"):
            return name
    raise RuntimeError(f"not a supported image: {path}")


def build_prompt(text, refs, image_name, size, resolution):
    """Ask for one bounded subagent call, with paths rather than shell commands."""
    path_line = f"- ImagePaths: {json.dumps([str(Path(p).resolve()) for p in refs])}\n" if refs else ""
    prompt = text + f" Request {resolution} high resolution when supported."
    return f"""Delegate exactly one image to the built-in image-generator subagent.
Use its generate_image tool exactly once with these parameters:
- ImageName: {json.dumps(image_name)}
- AspectRatio: {json.dumps(size)}
{path_line}- Prompt: {json.dumps(prompt)}
Do not run shell or file commands. Return the absolute artifact path and any error exactly.
"""


def find_artifact(response, image_name, brain, started, refs=()):
    """Find the new artifact by its unique name, never by a stale timestamp."""
    ref_paths = {p.resolve() for p in refs}
    for value in IMAGE_RE.findall(response):
        path = Path(value)
        if not path.is_file() or not path.stat().st_size or path.resolve() in ref_paths:
            continue
        if image_name in path.name or path.stat().st_mtime >= started - 5:
            return path
    if brain.is_dir():
        matches = [p for p in brain.rglob(image_name + "*")
                   if p.is_file() and p.stat().st_size and p.resolve() not in ref_paths]
        if matches:
            return max(matches, key=lambda p: p.stat().st_mtime)
    raise RuntimeError("agy returned no image artifact.\n" + response.strip())


def save_artifact(source, requested):
    """Preserve AGY's bytes; never label JPEG data as PNG."""
    fmt = image_format(source)
    ext = ".jpg" if fmt == "jpg" else "." + fmt
    if requested.suffix.lower() == ext or (ext == ".jpg" and requested.suffix.lower() == ".jpeg"):
        destination = requested
    elif requested.suffix:
        destination = requested.with_suffix(ext)
    else:
        destination = requested.with_name(requested.name + ext)
    if requested.exists() or destination.exists():
        raise RuntimeError(f"refusing to overwrite {requested if requested.exists() else destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(source.read_bytes())
    return destination


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prompt-file", required=True)
    ap.add_argument("--refs", nargs="*", default=[])
    ap.add_argument("--size", default="16:9", help="aspect ratio, for example 4:3 or 16:9")
    ap.add_argument("--resolution", default="2K", help="requested resolution; AGY may choose its own")
    ap.add_argument("--model", help="optional agy reasoning model from agy models")
    ap.add_argument("--timeout", type=int, default=600, help="seconds allowed for one generation")
    ap.add_argument("--agy", default="agy", help="agy executable (default: agy)")
    args = ap.parse_args(argv)
    if args.timeout <= 0:
        ap.error("--timeout must be positive")

    refs = [Path(p).resolve() for p in args.refs]
    if len(refs) > 3:
        ap.error("agy accepts at most 3 reference images per call")
    for ref in refs:
        if not ref.is_file():
            ap.error(f"reference does not exist: {ref}")
    prompt = Path(args.prompt_file).read_text(encoding="utf-8").strip()
    if not prompt:
        ap.error("prompt file is empty")
    requested = Path(args.out).resolve()
    requested.parent.mkdir(parents=True, exist_ok=True)
    image_name = "nb3_" + uuid.uuid4().hex
    started = time.time()
    command = [args.agy, "--print", build_prompt(prompt, refs, image_name, args.size, args.resolution),
               "--output-format", "json", "--print-timeout", f"{args.timeout}s"]
    if args.model:
        command += ["--model", args.model]
    skill_root = Path(__file__).resolve().parent.parent
    for directory in [skill_root, requested.parent, *(p.parent for p in refs)]:
        command += ["--add-dir", str(directory)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=args.timeout + 30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"could not run agy: {error}") from error
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or f"agy exited {result.returncode}")
    try:
        envelope = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("agy did not return a JSON result: " + result.stdout.strip()) from error
    if envelope.get("status") != "SUCCESS":
        raise RuntimeError(envelope.get("error") or envelope.get("response") or "agy failed")
    artifact = find_artifact(envelope.get("response", ""), image_name,
                             Path.home() / ".gemini" / "antigravity-cli" / "brain", started, refs)
    destination = save_artifact(artifact, requested)
    print(destination)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(1)
