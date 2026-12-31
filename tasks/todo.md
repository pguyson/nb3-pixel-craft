# Optional AI 4K Upscaling Tasks

- [x] **Task 1: Configure the pinned upscaler**
  - Acceptance: Z-Image mounts RealESRGAN x4 and passes its directory to `sd-server`; catalog and lock validate.
  - Verify: `omarchy-local-ai validate /home/catmux/Work/omarchy-local-ai`; inspect updated server capabilities.
  - Files: sibling and active-overlay Z-Image recipes and lockfiles.
- [x] **Task 2: Add optional upscaling to all helper copies**
  - Acceptance: `--upscale 4K` calls the native endpoint with correct repeats, checks capabilities, preserves alpha, and never leaves output on failure.
  - Verify: compile and compare all four helper copies.
  - Files: root helper and three sister helper copies.
- [x] **Task 3: Add focused regression tests**
  - Acceptance: sizing, native requests, capability errors, no-output-on-error, and alpha behavior are covered.
  - Verify: `python3 -m unittest tests/test_agy_image.py`.
  - File: `tests/test_agy_image.py`.
- [x] **Task 4: Update main documentation**
  - Acceptance: main docs describe the optional flag and prerequisites while retaining the 2K default when the flag is omitted.
  - Verify: review for stale claims.
  - Files: `README.md`, `README.zh.md`, `SKILL.md`, `docs/TECHNICAL.md`.
- [x] **Task 5: Update sister-skill documentation**
  - Acceptance: paperdoll, prop, and scene docs consistently describe optional AI 4K upscaling.
  - Verify: search for stale resolution/backend claims.
  - Files: sister `SKILL.md` and affected reference documents.
- [x] **Task 6: Verify real local behavior**
  - Acceptance: real 1K→4K output has a 4096-pixel long edge; transparent input retains alpha; ordinary generation still works.
  - Verify: focused real CLI checks and output metadata inspection.
  - Files: temporary outputs only.

## Checkpoint

- [x] Tasks 1–3 pass focused validation and tests.
- [x] Tasks 4–5 have consistent documentation.
- [x] Task 6 passes real local upscaling and alpha checks.
