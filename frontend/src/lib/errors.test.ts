import { describe, expect, it } from 'vitest';
import { DEFAULT_ERROR_MESSAGE, errorDetail } from './errors';

describe('errorDetail', () => {
  it('keeps a string detail', () => {
    expect(errorDetail('Шаблон уже есть')).toBe('Шаблон уже есть');
  });

  it('takes msg from the first FastAPI 422 item', () => {
    expect(
      errorDetail([
        { type: 'string_too_long', loc: ['body', 'pattern'], msg: 'String should have at most 200 characters' },
        { msg: 'second' },
      ]),
    ).toBe('String should have at most 200 characters');
  });

  it('falls back for empty and object-shaped details', () => {
    expect(errorDetail(undefined)).toBe(DEFAULT_ERROR_MESSAGE);
    expect(errorDetail('   ')).toBe(DEFAULT_ERROR_MESSAGE);
    expect(errorDetail({ unexpected: true })).toBe(DEFAULT_ERROR_MESSAGE);
    expect(errorDetail([], 'custom fallback')).toBe('custom fallback');
  });
});
