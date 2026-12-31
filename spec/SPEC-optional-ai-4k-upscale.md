# Spec Delta: Optional AI 4K Upscaling

Status: implemented

## Objective

Add an opt-in `--upscale 4K` option to the existing local image helper. After a successful text generation or reference edit, upscale the generated image with the local RealESRGAN x4 model so its long edge is exactly 4096 pixels. Without the flag, behavior and dependencies remain unchanged.

## Current Behavior

- `tools/agy_image.py` and its three sister-skill copies generate through Z-Image Turbo or Qwen Image 2.1 Turbo.
- `--resolution` maps to a 1024, 2048, or 4096 long edge.
- The Z-Image recipe has no upscaler artifact, and neither running server currently advertises an image upscaler.
- Output is saved only after a successful generation and existing files are never overwritten.

## New Behavior

- Accept `--upscale 4K` as the only upscale target. It is a post-generation step, not a standalone existing-image command.
- Use the pinned `amd/realesrgan-x4plus-anime-6b` weights at revision `52e17dd30b7b19e617f87c8a40e8e7eceb6dba9d` (BSD-3-Clause; file SHA-256 `f872d837d3c90ed2e05227bed711af5671a6fd1c9f7d7e91c911a61f155e99da`).
- Add that file as an unroled recipe artifact under `upscale_models/` and pass `--hires-upscalers-dir /models/upscale_models` to the Z-Image `sd-server`. This uses the existing artifact mounting mechanism; no engine-code change is needed.
- Update the sibling weight lockfile and update/restart Z-Image through `omarchy-local-ai` before using the option.
- Call `POST /sdcpp/v1/upscale` on the Z-Image loopback endpoint after checking its capabilities. Use the advertised model-backed upscaler, never a built-in filter as a fallback.
- Calculate repeats from the generated long edge: 1024 → one x4 pass. When `--upscale 4K` is present without an explicit `--resolution`, generation defaults to 1K. Explicit 2K or 4K base input is rejected with a clear error instead of producing 8K.
- Preserve transparent inputs: upscale RGB through the AI model, resize the original alpha with nearest-neighbor, and recombine it with ImageMagick. `magick` is required only for this optional path; opaque images do not need the alpha pipeline.
- Save the actual returned PNG bytes through the existing no-overwrite logic. A failed upscale must not leave a requested output file.

## Commands

```bash
python3 tools/agy_image.py --out raw/card.png --prompt-file card.txt --resolution 1K --upscale 4K
python3 -m unittest tests/test_agy_image.py
omarchy-local-ai lock /home/catmux/Work/omarchy-local-ai
omarchy-local-ai validate /home/catmux/Work/omarchy-local-ai
omarchy-local-ai use z-image-turbo-sdcpp-cuda
```

## Project Structure

- `tools/agy_image.py` and the three `skills/*/scripts/agy_image.py` copies: optional CLI and HTTP/alpha handling.
- `tests/test_agy_image.py`: focused request, sizing, error, and alpha tests.
- `README.md`, `README.zh.md`, `SKILL.md`, `docs/TECHNICAL.md`, and sister-skill docs: optional usage and prerequisites.
- `/home/catmux/Work/omarchy-local-ai/recipes/z-image-turbo-sdcpp-cuda.toml` and `/home/catmux/.local/share/hearth/catalog/recipes/z-image-turbo-sdcpp-cuda.toml`, with their lockfiles: pinned x4 artifact, server argument, and lock entries. The active overlay recipe is user-owned; its original system symlink is preserved as `.system-link-backup`.

## Code Style

Keep the helper standard-library-only for ordinary generation. Use small functions with explicit errors, existing `Path`/`subprocess`/`urllib` patterns, and no shell command construction from prompts or filenames.

```python
def upscale_repeats(width, height):
    ...
```

## Testing Strategy

- Unit-test repeat calculation, native request fields, capability failure, no-output-on-error, and alpha recombination with mocked HTTP/subprocess boundaries.
- Run the focused unittest file and compile all four helper copies.
- Validate the sibling catalog and lockfile.
- Perform a real local 1K→4K generation/upscale and inspect the resulting dimensions; test explicit 2K/4K base rejection in the focused unit tests.

## Boundaries

- Always: keep the option opt-in, validate dimensions and capabilities, never print the API key, and never overwrite an existing output.
- Ask first: modify the sibling Z-Image recipe/lockfile and restart that running model.
- Never: change the default resolution when `--upscale` is omitted, silently substitute nearest-neighbor for AI upscaling, or commit credentials.

## Success Criteria

- `--upscale 4K` produces a real AI-upscaled PNG with a 4096-pixel long edge from a 1K base; explicit 2K and 4K base inputs are rejected.
- Transparent input retains transparency; opaque input remains unchanged apart from the requested AI upscale.
- Omitting the flag preserves all existing generation behavior and requires no upscaler or ImageMagick.
- Invalid 4K input, missing upscaler capability, HTTP failure, and alpha-processing failure produce clear errors without an output file.

## Out of Scope (Deferred)

- Standalone upscaling of an already-saved image.
- x2 models, nearest-neighbor as a substitute for the requested AI path, and engine role/schema changes.

## Open Questions

None.
