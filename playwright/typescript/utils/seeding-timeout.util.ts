import type { TestInfo } from '@fixtures/base.fixture';

// Seeding a hit takes several page loads plus the /scripts/drain.php wait, which
// exceeds Playwright's default 30 s test limit when staging is slow but healthy.
export const SEEDING_TEST_TIMEOUT_MS = 90_000;

// Raises the running test's limit to the seeding budget without shortening a longer one.
// A limit of 0 means "no timeout" (e.g. debug mode); setTimeout() would re-enable it.
export function ensureSeedingTimeout(testInfo: Pick<TestInfo, 'timeout' | 'setTimeout'>): void {
  if (testInfo.timeout === 0) return;
  testInfo.setTimeout(Math.max(testInfo.timeout, SEEDING_TEST_TIMEOUT_MS));
}
