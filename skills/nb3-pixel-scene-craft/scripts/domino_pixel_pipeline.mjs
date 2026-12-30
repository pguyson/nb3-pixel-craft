#!/usr/bin/env node
/**
 * Generalized 5.25x Overlapping Hybrid Domino & Surgical Patch Pipeline
 * Dependencies: Node.js (>=18) + ImageMagick (`magick`) — zero PIL/Freetype required.
 *
 * Commands:
 *   init        --guide <1344x756.png> --out <dir> [--c0 <256x144.png>]
 *   guide       <TILE_ID> --guide <1344x756.png> --out <dir>
 *   commit      <TILE_ID> <raw_img> --out <dir> [--dx N --dy N]
 *   seam-audit  --out <dir>
 *   checkpoints --master <640x360.png> --json <checkpoints.json> --out <strip.png>
 *   overlay     --a <imgA> --b <imgB> --out <overlay.png> [--pct 50]
 *   patch       --master <640x360.png> --raw <edited_img> --ox <x> --oy <y>
 *               --roi <x0,y0,x1,y1> [--thresh 14] --out <patched_640.png> [--cmp <cmp_300pct.png>]
 */

import fs from 'fs';
import os from 'os';
import path from 'path';
import { execFileSync } from 'child_process';

const W = 640, H = 360, TW = 256, TH = 144, GW = 1344, GH = 756;

const TILES = {
  C0:    { x: 192, y: 108 },
  T1_CT: { x: 192, y: 0   },
  T2_CB: { x: 192, y: 216 },
  T3_RM: { x: 384, y: 108 },
  T4_RT: { x: 384, y: 0   },
  T5_RB: { x: 384, y: 216 },
  T6_LM: { x: 0,   y: 108 },
  T7_LT: { x: 0,   y: 0   },
  T8_LB: { x: 0,   y: 216 }
};

function parseFlags(args) {
  const pos = [], flags = Object.create(null);
  for (let i = 0; i < args.length; i++) {
    if (args[i].startsWith('--')) {
      const k = args[i].slice(2);
      const v = (i + 1 < args.length && !args[i + 1].startsWith('--')) ? args[++i] : true;
      flags[k] = v;
    } else pos.push(args[i]);
  }
  return { pos, flags };
}

function magick(args, options = {}) {
  // Every command starts with an input file; -- prevents a filename becoming an option.
  return execFileSync('magick', ['--', ...args.map(String)], options);
}

function filePath(value) {
  return path.resolve(String(value));
}

function withTempDir(fn) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'nb3-pixel-'));
  try { return fn(dir); } finally { fs.rmSync(dir, { recursive: true, force: true }); }
}

function integer(value, name) {
  const text = String(value);
  if (!/^-?\d+$/.test(text) || !Number.isSafeInteger(Number(text))) throw new Error(`${name} must be a safe integer`);
  return Number(text);
}

function percentage(value) {
  const n = Number(value);
  if (!Number.isFinite(n) || n < 0 || n > 100) throw new Error('percentage must be between 0 and 100');
  return n;
}

function readRGB(pngPath, w, h) {
  pngPath = filePath(pngPath);
  const buf = magick([pngPath, '-depth', '8', 'rgb:-'], { maxBuffer: w * h * 4 });
  if (buf.length !== w * h * 3) throw new Error(`Expected ${w*h*3} bytes, got ${buf.length} for ${pngPath}`);
  return new Uint8Array(buf);
}

function writeRGBtoPNG(rgb, w, h, pngPath) {
  pngPath = filePath(pngPath);
  fs.mkdirSync(path.dirname(pngPath), { recursive: true });
  withTempDir((dir) => {
    const tmp = path.join(dir, 'image.ppm');
    fs.writeFileSync(tmp, Buffer.concat([Buffer.from(`P6\n${w} ${h}\n255\n`), Buffer.from(rgb.buffer, rgb.byteOffset, rgb.byteLength)]));
    magick([tmp, pngPath]);
  });
}

function statePaths(outDir) {
  return {
    masterRgb: path.join(outDir, 'master_640x360.rgb'),
    maskBin:   path.join(outDir, 'finished_mask_640x360.bin'),
    masterPng: path.join(outDir, 'master_640x360.png'),
    master3x:  path.join(outDir, 'master_1920x1080_3x.png')
  };
}

function cmdInit(flags) {
  let guideImg = flags.guide, outDir = flags.out;
  if (!guideImg || !outDir) throw new Error('init requires --guide <1344x756.png> --out <dir>');
  guideImg = filePath(guideImg); outDir = filePath(outDir);
  fs.mkdirSync(outDir, { recursive: true });
  const sp = statePaths(outDir);

  const basePng = path.join(outDir, '_base_640x360.png');
  magick([guideImg, '-filter', 'Mitchell', '-resize', `${W}x${H}!`, basePng]);
  const master = readRGB(basePng, W, H);
  const mask = new Uint8Array(W * H);

  if (flags.c0) {
    const sw = readRGB(flags.c0, TW, TH);
    const { x: ox, y: oy } = TILES.C0;
    for (let ty = 0; ty < TH; ty++) {
      for (let tx = 0; tx < TW; tx++) {
        const si = (ty * TW + tx) * 3;
        const di = ((oy + ty) * W + (ox + tx)) * 3;
        master[di] = sw[si]; master[di+1] = sw[si+1]; master[di+2] = sw[si+2];
        mask[(oy + ty) * W + (ox + tx)] = 1;
      }
    }
    console.log(`Initialized master with pre-baked C0 swatch (${flags.c0}).`);
  } else {
    console.log('Initialized blank master (0% finished). Next: build and forge C0.');
  }

  fs.writeFileSync(sp.masterRgb, master);
  fs.writeFileSync(sp.maskBin, mask);
  writeRGBtoPNG(master, W, H, sp.masterPng);
  magick([sp.masterPng, '-filter', 'Point', '-resize', '1920x1080!', sp.master3x]);
}

function cmdGuide(tileId, flags) {
  if (!Object.hasOwn(TILES, tileId)) throw new Error(`Unknown tileId: ${tileId}. Valid: ${Object.keys(TILES).join(', ')}`);
  const t = TILES[tileId];
  let guideImg = flags.guide, outDir = flags.out;
  if (!guideImg || !outDir) throw new Error('guide requires <TILE_ID> --guide <1344x756.png> --out <dir>');
  guideImg = filePath(guideImg); outDir = filePath(outDir);
  const sp = statePaths(outDir);
  const master = new Uint8Array(fs.readFileSync(sp.masterRgb));
  const mask = new Uint8Array(fs.readFileSync(sp.maskBin));

  const cx = Math.round(t.x * 2.1), cy = Math.round(t.y * 2.1);
  const cw = Math.round(TW * 2.1), ch = Math.round(TH * 2.1);
  const smoothPng = path.join(outDir, `_tmp_smooth_${tileId}.png`);
  magick([guideImg, '-resize', `${GW}x${GH}!`, '-crop', `${cw}x${ch}+${cx}+${cy}`, '+repage', '-filter', 'Mitchell', '-resize', `${GW}x${GH}!`, smoothPng]);
  const guide = readRGB(smoothPng, GW, GH);
  fs.unlinkSync(smoothPng);

  let finishedCount = 0;
  for (let gy = 0; gy < GH; gy++) {
    const ty = Math.min(TH - 1, Math.floor(gy * TH / GH));
    const my = t.y + ty;
    for (let gx = 0; gx < GW; gx++) {
      const tx = Math.min(TW - 1, Math.floor(gx * TW / GW));
      const mx = t.x + tx;
      if (mask[my * W + mx] === 1) {
        const mi = (my * W + mx) * 3;
        const gi = (gy * GW + gx) * 3;
        guide[gi] = master[mi]; guide[gi+1] = master[mi+1]; guide[gi+2] = master[mi+2];
        finishedCount++;
      }
    }
  }
  const outPng = path.join(outDir, `guide_${tileId}_1344x756.png`);
  writeRGBtoPNG(guide, GW, GH, outPng);
  console.log(`Built Hybrid Domino Guide ${tileId} (${t.x},${t.y}): ${(finishedCount/(GW*GH)*100).toFixed(1)}% anchor -> ${outPng}`);
}

function cmdCommit(tileId, rawImgPath, flags) {
  if (!Object.hasOwn(TILES, tileId) || !rawImgPath || !flags.out) throw new Error('commit requires <TILE_ID> <raw_img> --out <dir>');
  const t = TILES[tileId];
  let outDir = flags.out;
  rawImgPath = filePath(rawImgPath); outDir = filePath(outDir);
  const sp = statePaths(outDir);
  const master = new Uint8Array(fs.readFileSync(sp.masterRgb));
  const mask = new Uint8Array(fs.readFileSync(sp.maskBin));

  const rawCopy = path.join(outDir, `raw_${tileId}_1344x756.png`);
  const boxPng = path.join(outDir, `tile_${tileId}_256x144.png`);
  magick([rawImgPath, '-resize', `${GW}x${GH}!`, rawCopy]);
  magick([rawCopy, '-filter', 'Box', '-resize', `${TW}x${TH}!`, boxPng]);
  if (tileId === 'C0') {
    const twin = path.join(outDir, 'master_swatch_5.25x_point.png');
    magick([boxPng, '-filter', 'Point', '-resize', `${GW}x${GH}!`, twin]);
    console.log(`Saved C0 Master Craft Twin -> ${twin}`);
  }
  const tile = readRGB(boxPng, TW, TH);

  let bestDx = 0, bestDy = 0, bestMae = 1e9, anchorPx = 0;
  for (let dy = -4; dy <= 4; dy++) {
    for (let dx = -4; dx <= 4; dx++) {
      let sum = 0, cnt = 0;
      for (let ty = 0; ty < TH; ty++) {
        const sy = ty - dy;
        if (sy < 0 || sy >= TH) continue;
        const my = t.y + ty;
        for (let tx = 0; tx < TW; tx++) {
          const sx = tx - dx;
          if (sx < 0 || sx >= TW) continue;
          const mx = t.x + tx;
          if (mask[my * W + mx] === 1) {
            const mi = (my * W + mx) * 3;
            const si = (sy * TW + sx) * 3;
            sum += Math.abs(master[mi]-tile[si]) + Math.abs(master[mi+1]-tile[si+1]) + Math.abs(master[mi+2]-tile[si+2]);
            cnt += 3;
          }
        }
      }
      if (cnt > 0) {
        const mae = sum / cnt;
        if (mae < bestMae) { bestMae = mae; bestDx = dx; bestDy = dy; anchorPx = cnt / 3; }
      }
    }
  }
  if (anchorPx === 0) { bestDx = 0; bestDy = 0; bestMae = 0; }
  const useDx = flags.dx !== undefined ? integer(flags.dx, '--dx') : bestDx;
  const useDy = flags.dy !== undefined ? integer(flags.dy, '--dy') : bestDy;
  console.log(`[VERIFY ${tileId}] Anchor=${anchorPx}px, Shift=(${bestDx>=0?'+'+bestDx:bestDx},${bestDy>=0?'+'+bestDy:bestDy}), MAE=${bestMae.toFixed(2)}, Applied=(${useDx},${useDy})`);

  let written = 0;
  for (let ty = 0; ty < TH; ty++) {
    const sy = Math.max(0, Math.min(TH - 1, ty - useDy));
    const my = t.y + ty;
    for (let tx = 0; tx < TW; tx++) {
      const sx = Math.max(0, Math.min(TW - 1, tx - useDx));
      const mx = t.x + tx;
      if (mx < 0 || mx >= W || my < 0 || my >= H) continue;
      if (mask[my * W + mx] === 0) {
        const mi = (my * W + mx) * 3;
        const si = (sy * TW + sx) * 3;
        master[mi] = tile[si]; master[mi+1] = tile[si+1]; master[mi+2] = tile[si+2];
        mask[my * W + mx] = 1;
        written++;
      }
    }
  }

  fs.writeFileSync(sp.masterRgb, master);
  fs.writeFileSync(sp.maskBin, mask);
  writeRGBtoPNG(master, W, H, sp.masterPng);
  magick([sp.masterPng, '-filter', 'Point', '-resize', '1920x1080!', sp.master3x]);
  let totalDone = 0;
  for (let i = 0; i < mask.length; i++) if (mask[i]) totalDone++;
  console.log(`[COMMIT ${tileId}] +${written}px -> Total coverage: ${(totalDone/(W*H)*100).toFixed(1)}%`);
}

function cmdSeamAudit(flags) {
  let outDir = flags.out;
  if (!outDir) throw new Error('seam-audit requires --out <dir>');
  outDir = filePath(outDir);
  const sp = statePaths(outDir);
  const pts = [
    ['TL', 132, 63], ['TR', 388, 63],
    ['BL', 132, 207], ['BR', 388, 207]
  ];
  const crops = pts.map(([n, x, y]) => {
    const p = path.join(outDir, `_seam_${n}.png`);
    magick([sp.masterPng, '-crop', `120x90+${x}+${y}`, '+repage', '-filter', 'Point', '-resize', '360x270!', p]);
    return p;
  });
  const top = path.join(outDir, '_seam_top.png'), bot = path.join(outDir, '_seam_bot.png');
  const outSheet = path.join(outDir, 'seam_audit_300pct.png');
  magick([crops[0], '-size', '12x270', 'xc:#141a23', crops[1], '+append', top]);
  magick([crops[2], '-size', '12x270', 'xc:#141a23', crops[3], '+append', bot]);
  magick([top, '-size', '732x12', 'xc:#141a23', bot, '-append', outSheet]);
  for (const f of [...crops, top, bot]) fs.unlinkSync(f);
  console.log('Saved 300% 4-junction seam audit ->', outSheet);
}

function cmdOverlay(flags) {
  if (!flags.a || !flags.b || !flags.out) throw new Error('overlay requires --a <imgA> --b <imgB> --out <overlay.png>');
  const pct = percentage(flags.pct ?? 50), out = filePath(flags.out);
  withTempDir((dir) => {
    const a = path.join(dir, 'a.png'), b = path.join(dir, 'b.png');
    magick([filePath(flags.a), '-resize', `${GW}x${GH}!`, a]);
    magick([filePath(flags.b), '-resize', `${GW}x${GH}!`, b]);
    magick([a, b, '-compose', 'blend', '-define', `compose:args=${pct}`, '-composite', out]);
  });
  console.log(`Saved ${pct}% alignment overlay -> ${out}`);
}

function cmdPatch(flags) {
  let masterPath = flags.master, rawPath = flags.raw, outPath = flags.out;
  if (!masterPath || !rawPath || !outPath || !flags.roi) throw new Error('patch requires --master, --raw, --roi and --out');
  masterPath = filePath(masterPath); rawPath = filePath(rawPath); outPath = filePath(outPath);
  const ox = integer(flags.ox, '--ox'), oy = integer(flags.oy, '--oy');
  if (ox < 0 || oy < 0 || ox + TW > W || oy + TH > H) throw new Error('patch offset is outside the master');
  const roi = String(flags.roi).split(',');
  if (roi.length !== 4) throw new Error('--roi must be x0,y0,x1,y1');
  const [x0, y0, x1, y1] = roi.map((v, i) => integer(v, `--roi${i}`));
  if (x0 < 0 || y0 < 0 || x1 >= TW || y1 >= TH || x0 > x1 || y0 > y1) throw new Error('ROI is outside the tile');
  const thresh = integer(flags.thresh ?? '14', '--thresh');
  if (thresh < 0) throw new Error('--thresh cannot be negative');

  const orig = readRGB(masterPath, W, H);
  const tile = withTempDir((dir) => {
    const tmp256 = path.join(dir, 'tile.png');
    magick([rawPath, '-filter', 'Box', '-resize', `${TW}x${TH}!`, tmp256]);
    return readRGB(tmp256, TW, TH);
  });

  // Measure shift against untouched pixels outside ROI
  let bestDx = 0, bestDy = 0, bestMae = 1e9;
  for (let dy = -3; dy <= 3; dy++) {
    for (let dx = -3; dx <= 3; dx++) {
      let sum = 0, cnt = 0;
      for (let ty = 0; ty < TH; ty++) {
        const sy = ty - dy;
        if (sy < 0 || sy >= TH) continue;
        for (let tx = 0; tx < TW; tx++) {
          const sx = tx - dx;
          if (sx < 0 || sx >= TW) continue;
          if (tx >= x0 && tx <= x1 && ty >= y0 && ty <= y1) continue;
          const mi = ((oy + ty) * W + (ox + tx)) * 3;
          const si = (sy * TW + sx) * 3;
          sum += Math.abs(orig[mi]-tile[si]) + Math.abs(orig[mi+1]-tile[si+1]) + Math.abs(orig[mi+2]-tile[si+2]);
          cnt += 3;
        }
      }
      const mae = cnt ? sum / cnt : 999;
      if (mae < bestMae) { bestMae = mae; bestDx = dx; bestDy = dy; }
    }
  }
  console.log(`[PATCH VERIFY] Untouched-bg shift=(${bestDx>=0?'+'+bestDx:bestDx},${bestDy>=0?'+'+bestDy:bestDy}), MAE=${bestMae.toFixed(2)}`);

  const diffMask = new Uint8Array(TW * TH);
  for (let ty = y0; ty <= y1; ty++) {
    for (let tx = x0; tx <= x1; tx++) {
      const sy = Math.max(0, Math.min(TH - 1, ty - bestDy));
      const sx = Math.max(0, Math.min(TW - 1, tx - bestDx));
      const mi = ((oy + ty) * W + (ox + tx)) * 3;
      const si = (sy * TW + sx) * 3;
      const d = Math.max(Math.abs(orig[mi]-tile[si]), Math.abs(orig[mi+1]-tile[si+1]), Math.abs(orig[mi+2]-tile[si+2]));
      if (d > thresh) diffMask[ty * TW + tx] = 1;
    }
  }
  const out = new Uint8Array(orig);
  let patched = 0;
  for (let ty = y0; ty <= y1; ty++) {
    for (let tx = x0; tx <= x1; tx++) {
      let hit = diffMask[ty * TW + tx];
      if (!hit) {
        for (let dy = -1; dy <= 1 && !hit; dy++)
          for (let dx = -1; dx <= 1 && !hit; dx++)
            if (ty+dy >= 0 && ty+dy < TH && tx+dx >= 0 && tx+dx < TW && diffMask[(ty+dy)*TW + (tx+dx)]) hit = 1;
      }
      if (hit) {
        const sy = Math.max(0, Math.min(TH - 1, ty - bestDy));
        const sx = Math.max(0, Math.min(TW - 1, tx - bestDx));
        const mi = ((oy + ty) * W + (ox + tx)) * 3;
        const si = (sy * TW + sx) * 3;
        out[mi] = tile[si]; out[mi+1] = tile[si+1]; out[mi+2] = tile[si+2];
        patched++;
      }
    }
  }
  writeRGBtoPNG(out, W, H, outPath);
  const out3x = outPath.replace(/\.png$/, '_1920x1080_3x.png');
  magick([outPath, '-filter', 'Point', '-resize', '1920x1080!', out3x]);
  console.log(`[PATCH COMMIT] Surgically patched ${patched} logical px (${(patched/(W*H)*100).toFixed(2)}%) -> ${outPath}`);

  if (flags.cmp) {
    const rw = x1 - x0 + 1, rh = y1 - y0 + 1;
    const w3 = rw * 3, h3 = rh * 3, cmpPath = filePath(flags.cmp);
    withTempDir((dir) => {
      const before = path.join(dir, 'before.png'), after = path.join(dir, 'after.png');
      magick([masterPath, '-crop', `${rw}x${rh}+${ox+x0}+${oy+y0}`, '+repage', '-filter', 'Point', '-resize', `${w3}x${h3}!`, before]);
      magick([outPath, '-crop', `${rw}x${rh}+${ox+x0}+${oy+y0}`, '+repage', '-filter', 'Point', '-resize', `${w3}x${h3}!`, after]);
      magick([before, '-size', `12x${h3}`, 'xc:#141a23', after, '+append', cmpPath]);
    });
    console.log(`Saved 300% before/after patch comparison -> ${cmpPath}`);
  }
}

function cmdQuantize(flags) {
  let inPath = flags.in, outPath = flags.out;
  if (!inPath || !outPath) throw new Error('quantize requires --in <png> --out <png> [--colors 64]');
  inPath = filePath(inPath); outPath = filePath(outPath);
  const colors = integer(flags.colors ?? '64', '--colors');
  if (colors < 1) throw new Error('--colors must be positive');
  const beforeK = magick([inPath, '-format', '%k', 'info:']).toString().trim();
  magick([inPath, '-colorspace', 'Lab', '+dither', '-colors', String(colors), '-colorspace', 'sRGB', outPath]);
  const afterK = magick([outPath, '-format', '%k', 'info:']).toString().trim();
  const dims = magick([outPath, '-format', '%wx%h', 'info:']).toString().trim();
  const [iw, ih] = dims.split('x').map(Number);
  const out3x = outPath.replace(/\.png$/, `_${iw*3}x${ih*3}_3x.png`);
  magick([outPath, '-filter', 'Point', '-resize', `${iw*3}x${ih*3}!`, out3x]);
  console.log(`[QUANTIZE] ${beforeK} -> ${afterK} Lab-clustered colors (no dither) -> ${outPath} (+ 3x: ${out3x})`);
}

const { pos, flags } = parseFlags(process.argv.slice(2));
const cmd = pos[0];
if (cmd === 'init') cmdInit(flags);
else if (cmd === 'guide') cmdGuide(pos[1], flags);
else if (cmd === 'commit') cmdCommit(pos[1], pos[2], flags);
else if (cmd === 'seam-audit') cmdSeamAudit(flags);
else if (cmd === 'overlay') cmdOverlay(flags);
else if (cmd === 'patch') cmdPatch(flags);
else if (cmd === 'quantize') cmdQuantize(flags);
else {
  console.log(`pixel-scene-from-greybox — 5.25x Hybrid Domino, Surgical Patch & Palette Cluster CLI
Usage:
  init       --guide <1344x756.png> --out <dir> [--c0 <256x144.png>]
  guide      <TILE_ID> --guide <1344x756.png> --out <dir>
  commit     <TILE_ID> <raw_img> --out <dir> [--dx N --dy N]
  seam-audit --out <dir>
  overlay    --a <imgA> --b <imgB> --out <overlay.png> [--pct 50]
  patch      --master <640x360.png> --raw <edited_img> --ox <x> --oy <y> --roi <x0,y0,x1,y1> [--thresh 14] --out <patched.png> [--cmp <cmp.png>]
  quantize   --in <logical.png> --out <out.png> [--colors 64]`);
}
