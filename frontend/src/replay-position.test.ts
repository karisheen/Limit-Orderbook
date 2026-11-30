import { test } from 'node:test';
import assert from 'node:assert/strict';
import { deliveryInteger, ownedSeekIntent, previewDelivery, previewKeyDelivery, previewMaximum, previewPosition, replayOwnerKey, replayScopeKey, replaySpeeds, seekTargetError } from './integration/replay-position.ts';

const huge = '9007199254740993';
const maximum = '99999999999999999999';

test('seek accepts exact native decimal strings including zero and twenty digits', () => {
  for (const value of ['0', '00', '000123', huge, maximum]) assert.equal(deliveryInteger(value), BigInt(value));
  for (const value of ['', '-1', '+1', '1.0', '1e3', ' 1', '1 ', '1\n', '١', '100000000000000000000']) assert.equal(deliveryInteger(value), null, value);
});

test('seek validation fences malformed and above-total targets without rounding', () => {
  for (const target of ['0', '00', huge]) assert.equal(seekTargetError(huge, target), null);
  assert.equal(seekTargetError(huge, '9007199254740994'), `Delivery must be from 0 to ${huge}.`);
  assert.equal(seekTargetError('7', '8'), 'Delivery must be from 0 to 7.');
  assert.equal(seekTargetError('0', '0'), null);
  assert.equal(seekTargetError('0', '1'), 'Delivery must be from 0 to 0.');
  for (const target of ['', '-1', '1.5', '1e3', ' 1', '100000000000000000000']) {
    assert.equal(seekTargetError(huge, target), `Enter 1–20 decimal digits, from 0 to ${huge}.`);
  }
  assert.equal(seekTargetError('invalid', '0'), 'Native delivery bounds unavailable.');
});

test('pointer preview endpoints retain every digit beyond Number precision', () => {
  for (const total of ['0', '1', '9999', '10000', '10001', huge, maximum]) {
    const ticks = previewMaximum(total);
    assert.equal(previewDelivery(total, '0'), '0');
    assert.equal(previewDelivery(total, String(ticks)), total);
    assert.equal(previewPosition(total, '0'), 0);
    assert.equal(previewPosition(total, total), ticks);
  }
  assert.equal(previewMaximum(huge), 10000);
  assert.equal(previewDelivery(huge, '5000'), '4503599627370496');
  assert.equal(previewDelivery(maximum, '3333'), '33329999999999999999');
  assert.equal(previewPosition(huge, '4503599627370496'), 5000);
});

test('small sources expose each exact delivery and empty sources stay empty', () => {
  assert.equal(previewMaximum('7'), 7);
  for (let tick = 0; tick <= 7; tick++) {
    assert.equal(previewDelivery('7', String(tick)), String(tick));
    assert.equal(previewPosition('7', String(tick)), tick);
  }
  assert.equal(previewMaximum('0'), 0);
  assert.equal(previewDelivery('0', '1'), null);
  assert.equal(previewPosition('0', '1'), null);
  for (const key of ['Home', 'End', 'ArrowRight', 'ArrowLeft', 'PageUp', 'PageDown']) assert.equal(previewKeyDelivery('0', '0', key), '0');
});

test('preview mapping rejects invalid and out-of-bounds input without clamping seek text', () => {
  for (const tick of ['-1', '10001', '0.5', '', 'NaN']) assert.equal(previewDelivery(huge, tick), null);
  for (const target of ['-1', '9007199254740994', '1.5', '']) assert.equal(previewPosition(huge, target), null);
  assert.equal(previewMaximum('invalid'), 0);
  assert.equal(previewDelivery('invalid', '0'), null);
  assert.equal(previewPosition('invalid', '0'), null);
  assert.equal(previewKeyDelivery('invalid', '0', 'End'), null);
  assert.equal(previewKeyDelivery('7', '8', 'Home'), null);
  assert.equal(deliveryInteger('8'), 8n); // Parsing is distinct from the native-total submit guard.
});

test('keyboard preview moves exact single deliveries above 2^53 and respects boundaries', () => {
  assert.equal(previewKeyDelivery(maximum, huge, 'ArrowRight'), '9007199254740994');
  assert.equal(previewKeyDelivery(maximum, huge, 'ArrowLeft'), '9007199254740992');
  assert.equal(previewKeyDelivery(maximum, huge, 'ArrowUp'), '9007199254740994');
  assert.equal(previewKeyDelivery(maximum, huge, 'ArrowDown'), '9007199254740992');
  assert.equal(previewKeyDelivery(maximum, huge, 'Home'), '0');
  assert.equal(previewKeyDelivery(maximum, huge, 'End'), maximum);
  assert.equal(previewKeyDelivery(maximum, maximum, 'ArrowRight'), maximum);
  assert.equal(previewKeyDelivery(maximum, '0', 'ArrowLeft'), '0');
  assert.equal(previewKeyDelivery(maximum, '0', 'PageUp'), '9999999999999999999');
  assert.equal(previewKeyDelivery(maximum, huge, 'PageDown'), '0');
  assert.equal(previewKeyDelivery('7', '0', 'PageUp'), '1');
  assert.equal(previewKeyDelivery('7', '7', 'PageUp'), '7');
  assert.equal(previewKeyDelivery('7', '0', 'Enter'), null);
});

test('staged intent is exact and fenced by session, generation, source, and instrument', () => {
  const owner = { sessionId: 'session', generation: huge, sourceId: 'source', instrumentId: 'instrument' };
  const scope = replayScopeKey(owner);
  const intent = { ...owner, delivery: '0009007199254740993' };
  assert.equal(ownedSeekIntent(scope, intent), intent.delivery);
  assert.equal(ownedSeekIntent(scope, { ...intent, delivery: '0' }), '0');
  for (const changed of [{ sessionId: 'replacement' }, { generation: '9007199254740992' }, { sourceId: 'other' }, { instrumentId: 'other' }]) {
    assert.equal(ownedSeekIntent(replayScopeKey({ ...owner, ...changed }), intent), null);
  }
  assert.equal(ownedSeekIntent(null, intent), null);
  assert.equal(ownedSeekIntent(scope, null), null);
  assert.equal(ownedSeekIntent(scope, undefined), null);
  assert.equal(ownedSeekIntent(scope, { ...intent, delivery: '-1' }), null);
  assert.notEqual(replayScopeKey({ sessionId: 'a:b', generation: '1', sourceId: 'c', instrumentId: 'd' }), replayScopeKey({ sessionId: 'a', generation: 'b:1', sourceId: 'c', instrumentId: 'd' }));
});

test('local intent owner survives generation changes while actionable drafts do not', () => {
  const origin = { sessionId: 'session', generation: huge, sourceId: 'source', instrumentId: 'instrument' };
  const admitted = { ...origin, generation: '9007199254740994' };
  assert.equal(replayOwnerKey(origin), replayOwnerKey(admitted));
  assert.notEqual(replayScopeKey(origin), replayScopeKey(admitted));
  assert.equal(ownedSeekIntent(replayScopeKey(admitted), { ...origin, delivery: '592' }), null);
  for (const changed of [{ sessionId: 'replacement' }, { sourceId: 'other' }, { instrumentId: 'other' }]) {
    assert.notEqual(replayOwnerKey(origin), replayOwnerKey({ ...origin, ...changed }));
  }
});

test('speed commands retain the six exact public strings', () => {
  assert.deepEqual(replaySpeeds, ['0.25', '0.5', '1', '2', '4', '8']);
});
