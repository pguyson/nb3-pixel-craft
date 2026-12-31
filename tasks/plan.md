# Implementation Plan: Optional AI 4K Upscaling

Source spec: `spec/SPEC-optional-ai-4k-upscale.md`

## Overview

Add opt-in post-generation AI upscaling to the existing local helper. Use a pinned RealESRGAN x4 model in the Z-Image server, preserve transparent alpha, and leave ordinary generation unchanged.

## Architecture Decisions

- Use one x4 model: one repeat for 1K→4K. `--upscale 4K` implies a 1K base when `--resolution` is omitted; explicit 2K/4K base input is rejected rather than creating 8K.
- Mount the weights through the existing unroled artifact mechanism; no `omarchy-local-ai` engine-code change.
- Use Z-Image's native `/sdcpp/v1/upscale` endpoint after a capabilities check. Reference edits still generate through Qwen, then upscale through Z-Image.
- Use ImageMagick only for optional metadata/alpha handling; nearest-neighbor alpha avoids smoothing transparent edges.

## Task List

### Phase 1: Local upscaler

- [x] **Task 1: Configure the pinned upscaler**
  - Acceptance: Z-Image recipe mounts RealESRGAN x4 under `upscale_models`, passes the upscaler directory to `sd-server`, and the weight lock validates.
  - Verification: `omarchy-local-ai validate /home/catmux/Work/omarchy-local-ai`; update/restart Z-Image and inspect capabilities.
  - Files: sibling and active-overlay Z-Image recipes and lockfiles.

### Phase 2: Helper and tests

- [x] **Task 2: Add optional upscaling to all helper copies**
  - Acceptance: `--upscale 4K` performs the native request with correct repeats, checks capabilities, preserves alpha, and writes no output on failure; omitting it changes nothing.
  - Verification: compile all four copies and compare them byte-for-byte.
  - Files: `tools/agy_image.py` and three sister `scripts/agy_image.py` files.
- [x] **Task 3: Add focused regression tests**
  - Acceptance: tests cover repeat calculation, native request/capability errors, no-output-on-error, and alpha handling.
  - Verification: `python3 -m unittest tests/test_agy_image.py`.
  - Files: `tests/test_agy_image.py`.

### Phase 3: Documentation and end-to-end proof

- [x] **Task 4: Update main documentation**
  - Acceptance: main docs describe the optional flag, prerequisites, sizing, and alpha behavior without changing the 2K default when the flag is omitted.
  - Verification: review the four main documents for stale claims.
  - Files: `README.md`, `README.zh.md`, `SKILL.md`, `docs/TECHNICAL.md`.
- [x] **Task 5: Update sister-skill documentation**
  - Acceptance: paperdoll, prop, and scene instructions consistently describe optional AI 4K upscaling.
  - Verification: search for stale backend/resolution claims.
  - Files: the three sister `SKILL.md` files and their affected reference documents.
- [x] **Task 6: Verify real local behavior**
  - Acceptance: a real 1K→4K request returns a 4096-long-edge PNG; transparent input retains alpha; ordinary generation still works.
  - Verification: run focused real CLI checks and inspect output metadata.
  - Files: temporary outputs only; no permanent fixtures.

## Checkpoints

- After Tasks 1–3: catalog validation, focused tests, and helper syntax checks pass.
- After Tasks 4–5: documentation is consistent.
- After Task 6: real local upscaling and transparent-output checks pass.

## Risks and Mitigations

| Risk | Mitigation |
| --- | --- |
| Native upscaler drops alpha | Recombine nearest-neighbor-resized original alpha with ImageMagick. |
| x4 model produces the wrong size | Assert response dimensions against the requested scale and repeats. |
| Restart changes the running model | Validate the catalog, update through the engine, and inspect capabilities before generation. |
| Explicit 2K/4K base input with the flag | Reject it before generation with a clear error. |

## Open Questions

None.
