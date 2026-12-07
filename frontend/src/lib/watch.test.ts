import { describe, expect, it } from 'vitest';
import {
  badgeCount,
  chatRefStatus,
  chatsWord,
  clearedLabel,
  mergeQueuePage,
  moreLabel,
  queueHasMore,
  shortDate,
  sinceLabel,
  usernameLabel,
  userTitle,
  watchChatsButtonLabel,
} from './watch';

describe('chatsWord', () => {
  it.each([
    [1, 'чат'],
    [2, 'чата'],
    [4, 'чата'],
    [5, 'чатов'],
    [11, 'чатов'],
    [12, 'чатов'],
    [21, 'чат'],
    [22, 'чата'],
    [111, 'чатов'],
    [0, 'чатов'],
  ])('%i -> %s', (n, word) => {
    expect(chatsWord(n)).toBe(word);
  });
});

describe('queue pagination', () => {
  it('replaces items on the first page and appends later pages', () => {
    expect(mergeQueuePage([1, 2], 1, [3, 4])).toEqual([3, 4]);
    expect(mergeQueuePage([1, 2], 2, [3, 4])).toEqual([1, 2, 3, 4]);
  });

  it('hides "show more" when a page came back empty', () => {
    // 40 загружено, total 50, но страница пустая — дальше тянуть нечего
    expect(queueHasMore(40, 50, 0)).toBe(false);
    expect(queueHasMore(40, 50, 10)).toBe(true);
    expect(queueHasMore(50, 50, 10)).toBe(false);
  });
});

describe('watchChatsButtonLabel', () => {
  it('counts chats left to watch', () => {
    expect(watchChatsButtonLabel(1)).toBe('Поставить 1 чат на наблюдение');
    expect(watchChatsButtonLabel(3)).toBe('Поставить 3 чата на наблюдение');
  });

  it('says everything is watched when nothing is left', () => {
    expect(watchChatsButtonLabel(0)).toBe('Все чаты уже под наблюдением');
  });
});

describe('shortDate', () => {
  const now = new Date(2026, 11, 3, 12);

  it('omits the year for the current year', () => {
    expect(shortDate(new Date(2026, 11, 3, 9).toISOString(), now)).toBe('03.12');
  });

  it('keeps the year for older dates', () => {
    expect(shortDate(new Date(2025, 0, 7).toISOString(), now)).toBe('07.01.2025');
  });

  it('handles missing dates', () => {
    expect(shortDate(null, now)).toBe('—');
  });
});

describe('sinceLabel and clearedLabel', () => {
  const now = new Date(2026, 11, 3, 12);
  const watchedAt = new Date(2026, 11, 3, 9).toISOString();

  it('marks automatic watch', () => {
    expect(sinceLabel({ watched_at: watchedAt, watched_by: null }, now)).toBe('с 03.12 · автоматически');
  });

  it('names who watched manually', () => {
    expect(sinceLabel({ watched_at: watchedAt, watched_by: '@mod' }, now)).toBe('с 03.12 · вручную (@mod)');
  });

  it('names who cleared and when', () => {
    expect(clearedLabel({ cleared_at: watchedAt, cleared_by: '@mod' }, now)).toBe('снято 03.12 · @mod');
    expect(clearedLabel({ cleared_at: null, cleared_by: null }, now)).toBe('снято');
  });
});

describe('chatRefStatus', () => {
  it('prefers ban over watch state', () => {
    expect(chatRefStatus({ is_banned: true, watch_status: 'watched' })).toBe('banned');
    expect(chatRefStatus({ is_banned: false, watch_status: 'watched' })).toBe('watched');
    expect(chatRefStatus({ is_banned: false, watch_status: 'cleared' })).toBe('cleared');
    expect(chatRefStatus({ is_banned: false, watch_status: null })).toBe('clean');
  });
});

describe('user labels', () => {
  it('builds a display name', () => {
    expect(userTitle({ user_id: 5, first_name: 'Ищу', last_name: 'курьера' })).toBe('Ищу курьера');
    expect(userTitle({ user_id: 5, first_name: null, last_name: null })).toBe('id 5');
  });

  it('shows username or its absence', () => {
    expect(usernameLabel('shop')).toBe('@shop');
    expect(usernameLabel(null)).toBe('без username');
  });
});

describe('counters', () => {
  it('caps the nav badge', () => {
    expect(badgeCount(0)).toBeNull();
    expect(badgeCount(7)).toBe('7');
    expect(badgeCount(120)).toBe('99+');
  });

  it('describes hidden samples', () => {
    expect(moreLabel(12, 3)).toBe('и ещё 9');
    expect(moreLabel(3, 3)).toBeNull();
  });
});
