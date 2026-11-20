const test = require('node:test');
const assert = require('node:assert');
const { normalizeItem, toPerKg } = require('../src/lib/rates');

test('normalizeItem trims, lowercases and joins spaces', () => {
  assert.strictEqual(normalizeItem('  Green   Chilli '), 'green chilli');
});

test('toPerKg converts a maund price to a per-kg price', () => {
  assert.strictEqual(toPerKg(8000, 'maund'), 200);
});
