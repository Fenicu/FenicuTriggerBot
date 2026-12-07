import { beforeEach, describe, expect, it, vi } from 'vitest';
import { loadCurrentUser, resetCurrentUserCache } from './currentUserCache';
import type { CurrentUser } from '../types';

const user = (id: number) => ({ user_id: id, is_bot_moderator: true }) as unknown as CurrentUser;

describe('current user cache', () => {
  beforeEach(() => resetCurrentUserCache());

  it('loads once for the same session', async () => {
    const loader = vi.fn().mockResolvedValue(user(1));

    expect(await loadCurrentUser(loader)).toEqual(user(1));
    expect(await loadCurrentUser(loader)).toEqual(user(1));
    expect(loader).toHaveBeenCalledTimes(1);
  });

  it('reloads after reset (logout, 401 or account switch)', async () => {
    const first = vi.fn().mockResolvedValue(user(1));
    const second = vi.fn().mockResolvedValue(user(2));

    await loadCurrentUser(first);
    resetCurrentUserCache();
    expect(await loadCurrentUser(second)).toEqual(user(2));
    expect(second).toHaveBeenCalledTimes(1);
  });

  it('does not cache a failed load', async () => {
    const failing = vi.fn().mockRejectedValueOnce(new Error('401')).mockResolvedValueOnce(user(7));

    await expect(loadCurrentUser(failing)).rejects.toThrow('401');
    expect(await loadCurrentUser(failing)).toEqual(user(7));
    expect(failing).toHaveBeenCalledTimes(2);
  });
});
