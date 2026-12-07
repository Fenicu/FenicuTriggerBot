import { describe, expect, it } from 'vitest';
import { isSilentRequest, shouldPollSummary } from './request';

describe('summary polling', () => {
  it('polls only while the page is visible', () => {
    expect(shouldPollSummary(false)).toBe(true);
    expect(shouldPollSummary(true)).toBe(false);
  });

  it('recognises silent requests', () => {
    expect(isSilentRequest({ silent: true })).toBe(true);
    expect(isSilentRequest({ silent: false })).toBe(false);
    expect(isSilentRequest(undefined)).toBe(false);
  });
});
