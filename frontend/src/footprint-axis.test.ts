import { test } from 'node:test';
import assert from 'node:assert/strict';
import { layoutFootprintAxis, type FootprintAxisLabel, type FootprintAxisPlacement } from './footprint-axis.ts';

function badge(id: string, observationY: number, priority: number, width = 56): FootprintAxisLabel {
  return { id, observationY, priority, width, height: 30, movable: true };
}

function assertSeparated(result: FootprintAxisPlacement[], top: number, bottom: number) {
  const placed = result.filter(item => item.labelY !== null).sort((a, b) => a.labelY! - b.labelY!);
  for (let i = 0; i < placed.length; i++) {
    const item = placed[i]!;
    assert.ok(item.labelY! - item.label.height / 2 >= top);
    assert.ok(item.labelY! + item.label.height / 2 <= bottom);
    if (i) {
      const previous = placed[i - 1]!;
      assert.ok(item.labelY! - item.label.height / 2 >= previous.labelY! + previous.label.height / 2 + 3);
    }
  }
}

test('close D1672 VWAP, POC, VA and last labels retain observations without collisions', () => {
  // 59,994.8 VWAP and 59,990 POC on an 18px / 10 price-unit ladder.
  const labels = [badge('last', 120, 1), badge('vwap', 190.56, 2), badge('poc', 199.2, 3), badge('vah', 181.2, 4), badge('val', 235.2, 4)];
  const result = layoutFootprintAxis(labels, 20, 360, 68);
  assertSeparated(result, 20, 360);
  assert.ok(result.every(item => item.overflow === null));
  assert.equal(result.find(item => item.label.id === 'vwap')!.label.observationY, 190.56);
  assert.equal(result.find(item => item.label.id === 'poc')!.label.observationY, 199.2);
  assert.notEqual(result.find(item => item.label.id === 'poc')!.labelY, 199.2);
  assert.deepEqual(layoutFootprintAxis([...labels].reverse(), 20, 360, 68), result);
});

test('keyboard selection has first claim while overlapping ticks go to the reachable key', () => {
  const labels = [badge('poc', 50, 3), badge('selected', 50, 0), badge('last', 50, 1),
    { ...badge('tick', 50, 10), height: 14, movable: false }];
  const result = layoutFootprintAxis(labels, 20, 90, 68);
  assert.equal(result[0]!.label.id, 'selected');
  assert.equal(result[0]!.labelY, 50);
  assert.equal(result.find(item => item.label.id === 'tick')!.overflow, 'space');
  assert.equal(result.length, labels.length); // Nothing is silently discarded.
  assertSeparated(result, 20, 90);
});

test('measured narrow width never truncates financial digits, including selected prices', () => {
  const selected = badge('selected', 80, 0, 120);
  const result = layoutFootprintAxis([selected, badge('vwap', 80, 2)], 20, 200, 67.5);
  assert.equal(result[0]!.label, selected);
  assert.equal(result[0]!.labelY, null);
  assert.equal(result[0]!.overflow, 'width');
  assert.equal(result[1]!.labelY, 80);
});

test('edge, outside, equal-price semantic labels and insufficient height remain distinguishable', () => {
  const labels = [badge('selected', 20, 0), badge('last', 20, 1), badge('poc', 200, 3), badge('vwap', 200, 2), badge('val', 201, 4)];
  const result = layoutFootprintAxis(labels, 20, 200, 68);
  assertSeparated(result, 20, 200);
  assert.equal(result[0]!.labelY, 35);
  assert.equal(result.find(item => item.label.id === 'val')!.overflow, 'outside');
  assert.equal(result.filter(item => item.labelY !== null).length, 4);
  const tiny = layoutFootprintAxis(labels, 20, 40, 68);
  assert.ok(tiny.every(item => item.labelY === null && item.overflow !== null));
});

test('fractional CSS-pixel bounds keep complete labels without backing-store rounding', () => {
  const labels = [badge('selected', 90.25, 0), badge('vwap', 90.25, 2), badge('poc', 90.5, 3)];
  const baseline = layoutFootprintAxis(labels, 20, 180.5, 65.25);
  assert.equal(baseline[0]!.labelY, 90.25);
  assert.ok(baseline.every(item => item.labelY !== null));
  assertSeparated(baseline, 20, 180.5);
});
