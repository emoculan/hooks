import { test } from 'node:test';
import { strict as assert } from 'node:assert';
import { chmodSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { readKey } from '../session-panel.mjs';

test('control plane only accepts a private, valid service key', t => {
  const dir = mkdtempSync(join(tmpdir(), 'hindsight-test-key-'));
  t.after(() => rmSync(dir, {recursive: true}));
  const key = join(dir, 'key');
  const sample = 'a'.repeat(64);
  writeFileSync(key, sample, {mode: 0o600});
  assert.equal(readKey(key), sample);
  symlinkSync(key, key + '.ln');
  assert.throws(() => readKey(key + '.ln'));
  chmodSync(key, 0o644);
  assert.throws(() => readKey(key));
  chmodSync(key, 0o600);
  writeFileSync(key, 'invalid');
  assert.throws(() => readKey(key));
});
