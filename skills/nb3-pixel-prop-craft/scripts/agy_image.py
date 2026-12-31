#!/usr/bin/env python3
"""Generate one image with the local Omarchy image models.

  python3 /path/to/agy_image.py --out raw/card.png --prompt-file card.txt \
      --refs card.png pose.png --size 4:3 --resolution 2K

Text-only requests use z-image-turbo-sdcpp-cuda. Requests with --refs use
qwen-image-2.1-turbo-sdcpp-cuda and upload the references to /v1/images/edits.
The historical filename is retained so existing skill commands keep working.
Both recipes must be installed and running. The local API key is read from
~/.config/omarchy/agent-local/key and is never printed. Optional --upscale 4K
uses RealESRGAN x4 through Z-Image and requires ImageMagick for alpha handling.
"""
import argparse
import base64
import binascii
import json
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

TEXT_RECIPE = "z-image-turbo-sdcpp-cuda"
EDIT_RECIPE = "qwen-image-2.1-turbo-sdcpp-cuda"
FORMATS = {
    "png": b"\x89PNG\r\n\x1a\n",
    "jpg": b"\xff\xd8\xff",
    "gif": b"GIF8",
    "webp": b"RIFF",
}
CONTENT_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}
RESOLUTIONS = {"1K": 1024, "2K": 2048, "4K": 4096}
UPSCALE_TARGET = 4096
UPSCALE_SCALE = 4
UPSCALE_MODEL = "RealESRGAN_x4plus_anime_6B"


def image_format_bytes(data):
    for name, magic in FORMATS.items():
        if data.startswith(magic) and (name != "webp" or data[8:12] == b"WEBP"):
            return name
    raise RuntimeError("not a supported image")


def image_format(path):
    with path.open("rb") as file:
        data = file.read(12)
    try:
        return image_format_bytes(data)
    except RuntimeError:
        raise RuntimeError(f"not a supported image: {path}") from None


def dimensions(aspect, resolution):
    """Map an aspect ratio and resolution label to server-safe dimensions."""
    parts = aspect.split(":")
    if len(parts) != 2:
        raise ValueError("size must be an aspect ratio such as 16:9 or 4:3")
    try:
        width, height = (int(part) for part in parts)
    except ValueError:
        raise ValueError("size must contain positive integers") from None
    if width <= 0 or height <= 0:
        raise ValueError("size must contain positive integers")
    long_edge = RESOLUTIONS.get(resolution)
    if long_edge is None:
        raise ValueError(f"unsupported resolution: {resolution}")
    if width >= height:
        return long_edge, max(16, round(long_edge * height / width / 16) * 16)
    return max(16, round(long_edge * width / height / 16) * 16), long_edge


def save_image(data, requested):
    """Preserve the server's bytes and never relabel JPEG data as PNG."""
    fmt = image_format_bytes(data)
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
    try:
        with destination.open("xb") as file:
            file.write(data)
    except FileExistsError:
        raise RuntimeError(f"refusing to overwrite {destination}") from None
    return destination


def read_key(path):
    try:
        key = Path(path).read_text(encoding="utf-8").strip()
    except OSError as error:
        raise RuntimeError(f"could not read the local API key: {error}") from error
    if not key:
        raise RuntimeError("the local API key file is empty")
    return key


def local_model(recipe, executable):
    """Return a running local recipe without exposing its API credential."""
    try:
        result = subprocess.run(
            [executable, "status", "--json"], capture_output=True, text=True, timeout=30
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"could not query local models: {error}") from error
    if result.returncode:
        raise RuntimeError(
            (result.stderr or result.stdout).strip() or f"local model status exited {result.returncode}"
        )
    try:
        status = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("local model status did not return JSON") from error
    models = status.get("models") if isinstance(status, dict) else None
    record = models.get(recipe) if isinstance(models, dict) else None
    if not record:
        raise RuntimeError(f"local recipe {recipe} is not installed; run: omarchy-local-ai use {recipe}")
    if record.get("unit") != "active" or record.get("sub_state") != "running":
        raise RuntimeError(f"local recipe {recipe} is not running; start it with: omarchy-local-ai start {recipe}")
    endpoint = str(record.get("endpoint") or "").rstrip("/")
    try:
        parsed = urllib.parse.urlsplit(endpoint)
        valid_endpoint = (
            parsed.scheme in {"http", "https"}
            and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
            and parsed.username is None
            and parsed.password is None
            and parsed.path == "/v1"
            and not parsed.query
            and not parsed.fragment
        )
        parsed.port
    except ValueError:
        valid_endpoint = False
    if not valid_endpoint:
        raise RuntimeError(f"local recipe {recipe} has an invalid loopback endpoint")
    return record


def multipart_body(fields, files, boundary):
    """Build the multipart edits request without a shell or external client."""
    chunks = []
    for name, value in fields.items():
        chunks.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n".encode()
            + str(value).encode("utf-8")
            + b"\r\n"
        )
    for path, fmt in files:
        filename = path.name.replace("\r", "_").replace("\n", "_")
        filename = filename.replace("\\", "\\\\").replace("\"", "\\\"")
        chunks.append(
            (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"image[]\"; "
                f"filename=\"{filename}\"\r\nContent-Type: {CONTENT_TYPES[fmt]}\r\n\r\n"
            ).encode("utf-8")
            + path.read_bytes()
            + b"\r\n"
        )
    chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks)


def decode_image(payload):
    if isinstance(payload, dict) and (payload.get("error") or payload.get("message")):
        raise RuntimeError(f"local image server: {payload.get('error') or payload.get('message')}")
    try:
        encoded = payload["data"][0]["b64_json"]
        data = base64.b64decode(encoded, validate=True)
    except (KeyError, IndexError, TypeError, ValueError, binascii.Error) as error:
        raise RuntimeError("local image server returned no image") from error
    if not data:
        raise RuntimeError("local image server returned an empty image")
    return data


def image_info(data):
    """Return width, height and opacity using the optional upscaling dependency."""
    try:
        result = subprocess.run(
            ["magick", "identify", "-format", "%w %h %[opaque]", "-"],
            input=data, capture_output=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"could not inspect the generated image: {error}") from error
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip() if result.stderr else ""
        raise RuntimeError(f"could not inspect the generated image: {detail or 'ImageMagick failed'}")
    try:
        width, height, opaque = result.stdout.decode("utf-8").strip().split()
        return int(width), int(height), opaque == "True"
    except (ValueError, UnicodeDecodeError):
        raise RuntimeError("ImageMagick returned invalid image metadata") from None


def upscale_repeats(width, height):
    if max(width, height) == UPSCALE_TARGET // UPSCALE_SCALE:
        return 1
    raise RuntimeError("4K upscaling requires a 1K generated image")


def run_magick(args):
    try:
        result = subprocess.run(["magick", *args], capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"could not run ImageMagick: {error}") from error
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip() if result.stderr else ""
        raise RuntimeError(f"ImageMagick failed: {detail or 'unknown error'}")


def preserve_alpha(source_data, upscaled_data, width, height):
    """Recombine the AI RGB result with nearest-neighbor-resized source alpha."""
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        source = root / f"source.{image_format_bytes(source_data)}"
        upscaled = root / "upscaled.png"
        alpha = root / "alpha.png"
        output = root / "output.png"
        source.write_bytes(source_data)
        upscaled.write_bytes(upscaled_data)
        run_magick([
            str(source), "-alpha", "extract", "-filter", "point", "-resize",
            f"{width}x{height}!", str(alpha),
        ])
        run_magick([str(upscaled), str(alpha), "-compose", "CopyOpacity", "-composite", str(output)])
        return output.read_bytes()


def read_json_response(request, timeout):
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = error.read(1000).decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"local image server returned HTTP {error.code}: {detail or error.reason}"
        ) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise RuntimeError(f"could not reach local image server: {error}") from error
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        raise RuntimeError("local image server returned invalid JSON") from error


def generate(endpoint, recipe, prompt, width, height, refs, timeout, key):
    size = f"{width}x{height}"
    if refs:
        boundary = "----nb3-" + uuid.uuid4().hex
        body = multipart_body(
            {"prompt": prompt, "n": 1, "size": size, "output_format": "png"},
            [(ref, image_format(ref)) for ref in refs],
            boundary,
        )
        path = "/images/edits"
        content_type = f"multipart/form-data; boundary={boundary}"
    else:
        body = json.dumps({
            "model": recipe,
            "prompt": prompt,
            "n": 1,
            "size": size,
            "response_format": "b64_json",
            "output_format": "png",
        }).encode("utf-8")
        path = "/images/generations"
        content_type = "application/json"
    request = urllib.request.Request(
        endpoint + path,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": content_type,
            "Accept": "application/json",
        },
        method="POST",
    )
    payload = read_json_response(request, timeout)
    return decode_image(payload)


def upscale_image(data, endpoint, key, timeout):
    width, height, opaque = image_info(data)
    repeats = upscale_repeats(width, height)
    native = endpoint[:-3] + "/sdcpp/v1"
    auth = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    capabilities_request = urllib.request.Request(
        native + "/capabilities", headers=auth, method="GET"
    )
    capabilities = read_json_response(capabilities_request, timeout)
    candidates = capabilities.get("upscalers") or []
    available = any(
        item.get("name") == UPSCALE_MODEL and item.get("model") and item.get("image_upscale")
        for item in candidates if isinstance(item, dict)
    )
    if not capabilities.get("upscale") or not available:
        raise RuntimeError(
            "the Z-Image server has no compatible RealESRGAN x4 upscaler; "
            "update z-image-turbo-sdcpp-cuda"
        )
    payload = {
        "image": base64.b64encode(data).decode("ascii"),
        "upscaler": UPSCALE_MODEL,
        "repeats": repeats,
        "output_format": "png",
    }
    request = urllib.request.Request(
        native + "/upscale",
        data=json.dumps(payload).encode("utf-8"),
        headers={**auth, "Content-Type": "application/json"},
        method="POST",
    )
    response = read_json_response(request, timeout)
    try:
        item = response["images"][0]
        upscaled = base64.b64decode(item["b64_json"], validate=True)
        output_width = int(response["width"])
        output_height = int(response["height"])
        scale = int(response["scale"])
        returned_repeats = int(response["repeats"])
    except (KeyError, IndexError, TypeError, ValueError, binascii.Error) as error:
        raise RuntimeError("local upscaler returned no image") from error
    if not upscaled:
        raise RuntimeError("local upscaler returned an empty image")
    factor = UPSCALE_SCALE ** repeats
    expected = (width * factor, height * factor)
    if scale != UPSCALE_SCALE or returned_repeats != repeats or (output_width, output_height) != expected:
        raise RuntimeError(
            f"local upscaler returned unexpected dimensions: {output_width}x{output_height}, "
            f"scale {scale}, repeats {returned_repeats}"
        )
    if not opaque:
        upscaled = preserve_alpha(data, upscaled, output_width, output_height)
    return upscaled


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prompt-file", required=True)
    ap.add_argument("--refs", nargs="*", default=[])
    ap.add_argument("--size", default="16:9", help="aspect ratio, for example 4:3 or 16:9")
    ap.add_argument("--resolution", default=None, choices=tuple(RESOLUTIONS), help="long-edge resolution (default: 2K, or 1K with --upscale 4K)")
    ap.add_argument("--upscale", choices=["4K"], help="AI-upscale the generated image to a 4096-pixel long edge")
    ap.add_argument("--model", help="override the selected local recipe")
    ap.add_argument("--timeout", type=int, default=600, help="seconds allowed for one generation")
    ap.add_argument("--local-ai", default="omarchy-local-ai", help="local model manager executable")
    ap.add_argument("--key-file", default=str(Path.home() / ".config" / "omarchy" / "agent-local" / "key"))
    args = ap.parse_args(argv)
    if args.timeout <= 0:
        ap.error("--timeout must be positive")
    resolution = args.resolution or ("1K" if args.upscale else "2K")

    refs = [Path(p).resolve() for p in args.refs]
    if len(refs) > 3:
        ap.error("at most 3 reference images per call")
    for ref in refs:
        if not ref.is_file():
            ap.error(f"reference does not exist: {ref}")
    try:
        prompt = Path(args.prompt_file).read_text(encoding="utf-8").strip()
    except OSError as error:
        ap.error(f"could not read prompt file: {error}")
    if not prompt:
        ap.error("prompt file is empty")
    try:
        width, height = dimensions(args.size, resolution)
    except ValueError as error:
        ap.error(str(error))
    if args.upscale:
        try:
            upscale_repeats(width, height)
        except RuntimeError as error:
            ap.error(str(error))

    requested = Path(args.out).resolve()
    requested.parent.mkdir(parents=True, exist_ok=True)
    recipe = args.model or (EDIT_RECIPE if refs else TEXT_RECIPE)
    model = local_model(recipe, args.local_ai)
    if refs and not model.get("edit"):
        raise RuntimeError(f"local recipe {recipe} does not support reference images")
    key = read_key(args.key_file)
    data = generate(model["endpoint"], recipe, prompt, width, height, refs, args.timeout, key)
    if args.upscale:
        upscale_model = model if recipe == TEXT_RECIPE else local_model(TEXT_RECIPE, args.local_ai)
        data = upscale_image(data, upscale_model["endpoint"], key, args.timeout)
    destination = save_image(data, requested)
    print(destination)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(1)
