import { test } from 'node:test';
import assert from 'node:assert/strict';
import { exact, compact, timestamp, formatDisplayDecimal } from './format.ts';

test('economic values never pass through binary floating point', () => {
  const price = '9007199254740993.123456789012345678901234567890';
  assert.equal(exact(price), price);
  assert.equal(compact(price, 22), '9007199254740993.1234…');
  assert.equal(exact('0.00000000000000000000000000000000000001'), '0.00000000000000000000000000000000000001');
});

test('missing observations are not fabricated zero values', () => {
  assert.equal(exact(null), '—');
  assert.equal(exact(undefined), '—');
  assert.equal(exact('0'), '0');
  assert.equal(compact(null), '—');
});

test('nanosecond identities remain exact until bounded display-only date conversion', () => {
  assert.equal(timestamp('1735689600123456789'), '00:00:00.123');
  assert.equal(timestamp(null), '—');
  assert.equal(timestamp('9000000000000000000000000'), '9000000000000000000000000');
});

test('display precision defaults preserve every native character', () => {
  for (const value of ['9007199254740993.123456789012345678901234567890', '0.00000000000000000000000000000000000001', '12.3400', '1.2300e-40', '+0.000', '-0', 'not-a-decimal']) {
    assert.equal(formatDisplayDecimal(value, 'exact'), value);
  }
  assert.equal(formatDisplayDecimal(null, 'exact'), '—');
  assert.equal(formatDisplayDecimal(undefined, '8'), '—');
});

test('display rounding is decimal and ties are away from zero', () => {
  assert.equal(formatDisplayDecimal('1.005', '2'), '≈ 1.01');
  assert.equal(formatDisplayDecimal('-1.005', '2'), '≈ -1.01');
  assert.equal(formatDisplayDecimal('1.00499999999999999999999999', '2'), '≈ 1.00');
  assert.equal(formatDisplayDecimal('9.999999999', '8'), '≈ 10.00000000');
  assert.equal(formatDisplayDecimal('9007199254740993.125', '2'), '≈ 9007199254740993.13');
  assert.equal(formatDisplayDecimal('123456789012345678901234567890.123456789', '8'), '≈ 123456789012345678901234567890.12345679');
});

test('tiny nonzero values never become apparent measured zero', () => {
  assert.equal(formatDisplayDecimal('0.000000000000000000000000000001', '2'), '≈ <0.01');
  assert.equal(formatDisplayDecimal('-1e-1000', '8'), '≈ >-0.00000001');
  assert.equal(formatDisplayDecimal('0.00005', '4'), '≈ 0.0001');
  assert.equal(formatDisplayDecimal('-0.00005', '4'), '≈ -0.0001');
  assert.equal(formatDisplayDecimal('0', '2'), '0.00');
  assert.equal(formatDisplayDecimal('-0.000000000', '4'), '-0.0000');
});

test('representable values, trailing zeros and scientific inputs are not falsely approximate', () => {
  assert.equal(formatDisplayDecimal('12.3400000', '2'), '12.34');
  assert.equal(formatDisplayDecimal('12.34', '8'), '12.34000000');
  assert.equal(formatDisplayDecimal('12345e-4', '4'), '1.2345');
  assert.equal(formatDisplayDecimal('1.25e+3', '2'), '1250.00');
  assert.equal(formatDisplayDecimal('1e30', '2'), '1000000000000000000000000000000.00');
  assert.equal(formatDisplayDecimal('1.2345e-2', '4'), '≈ 0.0123');
});

test('unsupported or excessive precision retains native evidence with an honest label', () => {
  for (const value of ['NaN', 'Infinity', '1,234.56', '.5', '1e1001', '1e-99999', '1e99999999999999999999', '1'.repeat(2049)]) {
    assert.equal(formatDisplayDecimal(value, '2'), `${value} (native; precision unavailable)`);
  }
});
