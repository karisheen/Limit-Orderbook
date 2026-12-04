import assert from 'node:assert/strict';
import { inflateSync } from 'node:zlib';

// Run in the page. Intersect viewport and every clipping ancestor, not the
// layout bounding box of an offscreen element. No DOM/style mutation.
export function visibleRegion(node) {
  const bounds = node.getBoundingClientRect();
  let left = Math.max(0, bounds.left), top = Math.max(0, bounds.top);
  let right = Math.min(innerWidth, bounds.right), bottom = Math.min(innerHeight, bounds.bottom);
  for (let parent = node.parentElement; parent; parent = parent.parentElement) {
    const style = getComputedStyle(parent), box = parent.getBoundingClientRect();
    if (/(auto|scroll|hidden|clip)/.test(style.overflowX)) {
      left = Math.max(left, box.left + parent.clientLeft); right = Math.min(right, box.left + parent.clientLeft + parent.clientWidth);
    }
    if (/(auto|scroll|hidden|clip)/.test(style.overflowY)) {
      top = Math.max(top, box.top + parent.clientTop); bottom = Math.min(bottom, box.top + parent.clientTop + parent.clientHeight);
    }
    // A modal is painted in the top layer, outside its invoking pane's clips.
    if (parent.matches(':modal')) break;
  }
  return { x: Math.ceil(left), y: Math.ceil(top), width: Math.max(0, Math.floor(right) - Math.ceil(left)),
    height: Math.max(0, Math.floor(bottom) - Math.ceil(top)) };
}

// Decode the original Chromium RGB/RGBA PNG, preserving the original file.
// Pixel checks supplement (not replace) visible label and actual mark bounds.
export function inspectPNG(bytes, expectedWidth, expectedHeight, regions) {
  assert(bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])), 'Original PNG required');
  let width, height, channels, compressed = [], offset = 8;
  while (offset + 12 <= bytes.length) {
    const length = bytes.readUInt32BE(offset), kind = bytes.toString('ascii', offset + 4, offset + 8);
    assert(offset + length + 12 <= bytes.length, 'Truncated PNG');
    const body = bytes.subarray(offset + 8, offset + 8 + length);
    if (kind === 'IHDR') {
      width = body.readUInt32BE(0); height = body.readUInt32BE(4);
      assert.equal(body[8], 8); assert([2, 6].includes(body[9]));
      assert.equal(body[12], 0); channels = body[9] === 6 ? 4 : 3;
    } else if (kind === 'IDAT') compressed.push(body);
    offset += length + 12;
    if (kind === 'IEND') break;
  }
  assert.equal(width, expectedWidth, 'PNG width must match actual on-screen bounds');
  assert.equal(height, expectedHeight, 'PNG height must match actual on-screen bounds');
  if (Object.keys(regions).length === 0) return { width, height, regions: {} };
  const stride = width * channels;
  const raw = inflateSync(Buffer.concat(compressed), { maxOutputLength: (stride + 1) * height });
  assert.equal(raw.length, (stride + 1) * height);
  const pixels = Buffer.allocUnsafe(stride * height);
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)];
    assert(filter <= 4);
    for (let x = 0; x < stride; x++) {
      const index = y * stride + x, a = x >= channels ? pixels[index - channels] : 0;
      const b = y ? pixels[index - stride] : 0, c = y && x >= channels ? pixels[index - stride - channels] : 0;
      const p = a + b - c, pa = Math.abs(p - a), pb = Math.abs(p - b), pc = Math.abs(p - c);
      const predictor = filter === 0 ? 0 : filter === 1 ? a : filter === 2 ? b : filter === 3 ? Math.floor((a + b) / 2)
        : pa <= pb && pa <= pc ? a : pb <= pc ? b : c;
      pixels[index] = (raw[y * (stride + 1) + 1 + x] + predictor) & 255;
    }
  }
  const evidence = {};
  for (const [name, box] of Object.entries(regions)) {
    assert(box.width > 1 && box.height > 1 && box.x >= 0 && box.y >= 0
      && box.x + box.width <= width && box.y + box.height <= height, `${name}: pixels outside capture`);
    const colors = new Set();
    let min = 255, max = 0, chromatic = 0;
    for (let y = box.y; y < box.y + box.height; y++) for (let x = box.x; x < box.x + box.width; x++) {
      const index = (y * width + x) * channels;
      const r = pixels[index], g = pixels[index + 1], b = pixels[index + 2];
      min = Math.min(min, r, g, b); max = Math.max(max, r, g, b);
      if (Math.max(r, g, b) - Math.min(r, g, b) > 20) chromatic++;
      if (colors.size < 256) colors.add((r << 16) | (g << 8) | b);
    }
    assert(colors.size >= 8 && max - min >= 25, `${name}: captured region must contain painted content`);
    if (name === 'plot') assert(chromatic >= 12, 'Plot must contain visible colored marks, not an empty canvas');
    evidence[name] = { ...box, colors: colors.size, contrastRange: max - min, chromatic };
  }
  return { width, height, regions: evidence };
}
