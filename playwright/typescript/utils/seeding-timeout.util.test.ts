import { test, describe } from 'node:test';
import { strict as assert } from 'node:assert';
import { ensureSeedingTimeout, SEEDING_TEST_TIMEOUT_MS } from './seeding-timeout.util.ts';

// Mirrors Playwright's TestInfo, where setTimeout() replaces the limit even when it is 0.
function fakeTestInfo(timeout: number) {
  return {
    timeout,
    setTimeout(value: number) {
      this.timeout = value;
    },
  };
}

describe('ensureSeedingTimeout', () => {
  test('raises the 30 s Playwright default to 90 s', () => {
    const testInfo = fakeTestInfo(30_000);
    ensureSeedingTimeout(testInfo);
    assert.equal(testInfo.timeout, 90_000);
  });

  test('keeps a longer limit set by the test itself', () => {
    const testInfo = fakeTestInfo(SEEDING_TEST_TIMEOUT_MS + 1);
    ensureSeedingTimeout(testInfo);
    assert.equal(testInfo.timeout, SEEDING_TEST_TIMEOUT_MS + 1);
  });

  test('keeps a disabled timeout disabled', () => {
    const testInfo = fakeTestInfo(0);
    ensureSeedingTimeout(testInfo);
    assert.equal(testInfo.timeout, 0);
  });

  test('does not add up when a test seeds several hits', () => {
    const testInfo = fakeTestInfo(30_000);
    ensureSeedingTimeout(testInfo);
    ensureSeedingTimeout(testInfo);
    assert.equal(testInfo.timeout, SEEDING_TEST_TIMEOUT_MS);
  });
});
