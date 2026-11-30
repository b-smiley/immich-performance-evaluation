// Checks that two Immich server images make identical thumbnails, using each
// image's own MediaRepository. Run with the node binary inside an immich-server image:
//
//   node thumbnail-quality.mjs inputs  <dir>         make the test photos once
//   node thumbnail-quality.mjs render  <dir> <out>   render them with this image
//   node thumbnail-quality.mjs compare <a> <b>       exit 1 unless every output matches

import { mkdir, readdir, readFile, writeFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { join } from 'node:path';

const APP = '/usr/src/app/server';
const sharp = createRequire(`${APP}/package.json`)('sharp');

// Same options MediaService.generateImageThumbnails uses with the default config.
const PREVIEW = { format: 'jpeg', size: 1440, quality: 80, progressive: false, decodingTier: 0 };
const THUMBNAIL = { format: 'webp', size: 250, quality: 80, progressive: false, decodingTier: 4 };
const COLORSPACES = ['srgb', 'p3'];
const PHOTOS = { '1080p': [1920, 1080], '4k': [3840, 2160], '12mp': [4032, 3024], '12mp-portrait': [3024, 4032], '48mp': [8064, 6048] };

async function inputs(dir) {
  await mkdir(dir, { recursive: true });
  for (const [name, [width, height]] of Object.entries(PHOTOS)) {
    // Noise has detail at every scale, so any change to the resample shows up.
    await sharp({ create: { width, height, channels: 3, noise: { type: 'gaussian', mean: 128, sigma: 40 } } })
      .jpeg({ quality: 90 })
      .toFile(join(dir, `${name}.jpg`));
  }
}

async function render(dir, out) {
  const { MediaRepository } = await import(`${APP}/dist/repositories/media.repository.js`);
  const repo = new MediaRepository({ setContext() {}, log() {}, warn() {}, error() {}, debug() {}, verbose() {} });
  await mkdir(out, { recursive: true });
  for (const file of (await readdir(dir)).sort()) {
    for (const colorspace of COLORSPACES) {
      const name = `${file.replace('.jpg', '')}-${colorspace}`;
      const base = { colorspace, processInvalidImages: false, edits: [] };
      const decoded = await repo.decodeImage(join(dir, file), { ...base, size: PREVIEW.size });
      const [thumbhash] = await Promise.all([
        repo.generateThumbhash(decoded, base),
        repo.generateThumbnail(decoded, { ...THUMBNAIL, ...base }, join(out, `${name}-thumbnail.webp`)),
        repo.generateThumbnail(decoded, { ...PREVIEW, ...base }, join(out, `${name}-preview.jpg`)),
      ]);
      await writeFile(join(out, `${name}-thumbhash.bin`), thumbhash);
    }
  }
}

async function pixels(path) {
  return sharp(path).raw().toBuffer({ resolveWithObject: true });
}

async function compare(a, b) {
  const files = (await readdir(a)).sort();
  let failed = files.length === 0 || files.join() !== (await readdir(b)).sort().join();
  for (const file of files) {
    if (file.endsWith('.bin')) {
      const same = (await readFile(join(a, file))).equals(await readFile(join(b, file)));
      failed ||= !same;
      console.log(`${file.padEnd(36)} thumbhash ${same ? 'identical' : 'DIFFERENT'}`);
      continue;
    }
    const [x, y] = await Promise.all([pixels(join(a, file)), pixels(join(b, file))]);
    const size = `${x.info.width}x${x.info.height}`;
    if (size !== `${y.info.width}x${y.info.height}` || x.data.length !== y.data.length) {
      failed = true;
      console.log(`${file.padEnd(36)} DIMENSIONS DIFFER ${size} vs ${y.info.width}x${y.info.height}`);
      continue;
    }
    let maxDiff = 0;
    for (let i = 0; i < x.data.length; i++) {
      maxDiff = Math.max(maxDiff, Math.abs(x.data[i] - y.data[i]));
    }
    failed ||= maxDiff > 0;
    console.log(`${file.padEnd(36)} ${size.padEnd(10)} max diff ${maxDiff}`);
  }
  process.exitCode = failed ? 1 : 0;
}

const [command, ...args] = process.argv.slice(2);
await { inputs, render, compare }[command](...args);
