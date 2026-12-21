'use strict';
const { test } = require('node:test');
const assert = require('node:assert');

function add(a, b) { return a + b; }
function mul(a, b) { return a * b; }

test('add two numbers', () => {
  assert.strictEqual(add(2, 3), 6);
});

test('mul by zero', () => {
  assert.strictEqual(mul(5, 0), 1);
});

test('mul identity', () => {
  assert.strictEqual(mul(3, 1), 3);
});