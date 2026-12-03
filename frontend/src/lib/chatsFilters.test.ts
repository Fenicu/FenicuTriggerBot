import { describe, expect, it } from 'vitest';

import {
  chatsFiltersSignature,
  chatsListSignature,
  DEFAULT_CHATS_FILTERS,
  parseStoredChatsFilters,
  parseTrustFilter,
  trustFilterToParam,
  type ChatsFiltersState,
} from './chatsFilters';

describe('parseTrustFilter', () => {
  it('распознаёт новый строковый формат', () => {
    expect(parseTrustFilter('trusted')).toBe('trusted');
    expect(parseTrustFilter('untrusted')).toBe('untrusted');
    expect(parseTrustFilter('all')).toBe('all');
  });

  it('распознаёт старый бинарный формат (true/false/null)', () => {
    expect(parseTrustFilter(true)).toBe('trusted');
    expect(parseTrustFilter(false)).toBe('untrusted');
    expect(parseTrustFilter(null)).toBe('all');
  });

  it('незнакомое значение -- "all"', () => {
    expect(parseTrustFilter(undefined)).toBe('all');
    expect(parseTrustFilter('garbage')).toBe('all');
    expect(parseTrustFilter(42)).toBe('all');
  });
});

describe('trustFilterToParam', () => {
  it('trusted -> true, untrusted -> false, all -> undefined', () => {
    expect(trustFilterToParam('trusted')).toBe(true);
    expect(trustFilterToParam('untrusted')).toBe(false);
    expect(trustFilterToParam('all')).toBeUndefined();
  });
});

describe('parseStoredChatsFilters', () => {
  it('возвращает дефолты для пустого/некорректного значения', () => {
    expect(parseStoredChatsFilters(null)).toEqual(DEFAULT_CHATS_FILTERS);
    expect(parseStoredChatsFilters(undefined)).toEqual(DEFAULT_CHATS_FILTERS);
    expect(parseStoredChatsFilters('garbage')).toEqual(DEFAULT_CHATS_FILTERS);
    expect(parseStoredChatsFilters(42)).toEqual(DEFAULT_CHATS_FILTERS);
  });

  it('читает новый формат с полем trustFilter', () => {
    const stored = {
      sortBy: 'title',
      sortOrder: 'asc',
      includePrivate: true,
      filterActive: false,
      trustFilter: 'untrusted',
      filterBanned: true,
      filterWatched: true,
      filterType: 'group',
    };
    expect(parseStoredChatsFilters(stored)).toEqual<ChatsFiltersState>({
      sortBy: 'title',
      sortOrder: 'asc',
      includePrivate: true,
      filterActive: false,
      trustFilter: 'untrusted',
      filterBanned: true,
      filterWatched: true,
      filterType: 'group',
    });
  });

  it('старая сессия с filterTrusted: true (до фичи "без доверия") читается как trusted', () => {
    const oldShape = {
      sortBy: 'updated_at',
      sortOrder: 'desc',
      includePrivate: false,
      filterActive: null,
      filterTrusted: true,
      filterBanned: null,
      filterType: null,
    };
    expect(parseStoredChatsFilters(oldShape).trustFilter).toBe('trusted');
  });

  it('старая сессия с filterTrusted: null читается как all', () => {
    const oldShape = { filterTrusted: null };
    expect(parseStoredChatsFilters(oldShape).trustFilter).toBe('all');
  });

  it('новое поле trustFilter имеет приоритет над старым filterTrusted, если оба есть', () => {
    const mixed = { trustFilter: 'trusted', filterTrusted: false };
    expect(parseStoredChatsFilters(mixed).trustFilter).toBe('trusted');
  });

  it('сессия без filterWatched (до фичи наблюдения) читается как без фильтра', () => {
    expect(parseStoredChatsFilters({ filterBanned: true }).filterWatched).toBeNull();
    expect(parseStoredChatsFilters({ filterWatched: 'yes' }).filterWatched).toBeNull();
  });

  it('подставляет дефолты для отсутствующих полей', () => {
    const partial = { filterType: 'channel' };
    expect(parseStoredChatsFilters(partial)).toEqual<ChatsFiltersState>({
      ...DEFAULT_CHATS_FILTERS,
      filterType: 'channel',
    });
  });

  it('валидный sortBy из пяти опций селекта проходит как есть', () => {
    for (const sortBy of ['updated_at', 'created_at', 'users_count', 'triggers_count', 'title']) {
      expect(parseStoredChatsFilters({ sortBy }).sortBy).toBe(sortBy);
    }
  });

  it('мусорный sortBy (не одна из опций селекта) -- дефолт, а не 422 на каждой загрузке', () => {
    expect(parseStoredChatsFilters({ sortBy: 'garbage' }).sortBy).toBe(DEFAULT_CHATS_FILTERS.sortBy);
    expect(parseStoredChatsFilters({ sortBy: '' }).sortBy).toBe(DEFAULT_CHATS_FILTERS.sortBy);
    expect(parseStoredChatsFilters({ sortBy: 'id' }).sortBy).toBe(DEFAULT_CHATS_FILTERS.sortBy);
  });
});

describe('chatsFiltersSignature', () => {
  it('одинаковые фильтры дают одинаковую подпись', () => {
    const a: ChatsFiltersState = { ...DEFAULT_CHATS_FILTERS, filterType: 'group' };
    const b: ChatsFiltersState = { ...DEFAULT_CHATS_FILTERS, filterType: 'group' };
    expect(chatsFiltersSignature(a)).toBe(chatsFiltersSignature(b));
  });

  it('разные фильтры дают разную подпись', () => {
    const a: ChatsFiltersState = { ...DEFAULT_CHATS_FILTERS, trustFilter: 'trusted' };
    const b: ChatsFiltersState = { ...DEFAULT_CHATS_FILTERS, trustFilter: 'untrusted' };
    expect(chatsFiltersSignature(a)).not.toBe(chatsFiltersSignature(b));
  });
});

describe('watched filter', () => {
  it('фильтр "под наблюдением" меняет обе подписи', () => {
    const watched: ChatsFiltersState = { ...DEFAULT_CHATS_FILTERS, filterWatched: true };
    expect(chatsFiltersSignature(watched)).not.toBe(chatsFiltersSignature(DEFAULT_CHATS_FILTERS));
    expect(chatsListSignature('', watched)).not.toBe(chatsListSignature('', DEFAULT_CHATS_FILTERS));
  });

  it('по умолчанию фильтр выключен', () => {
    expect(DEFAULT_CHATS_FILTERS.filterWatched).toBeNull();
  });
});

describe('chatsListSignature', () => {
  it('одинаковые поиск+фильтры дают одинаковую подпись', () => {
    const filters: ChatsFiltersState = { ...DEFAULT_CHATS_FILTERS, filterType: 'group' };
    expect(chatsListSignature('alpha', filters)).toBe(chatsListSignature('alpha', { ...filters }));
  });

  it('разный поиск при тех же фильтрах -- разная подпись', () => {
    expect(chatsListSignature('alpha', DEFAULT_CHATS_FILTERS)).not.toBe(
      chatsListSignature('beta', DEFAULT_CHATS_FILTERS),
    );
  });

  it('разные фильтры при том же поиске -- разная подпись', () => {
    const a: ChatsFiltersState = { ...DEFAULT_CHATS_FILTERS, trustFilter: 'trusted' };
    const b: ChatsFiltersState = { ...DEFAULT_CHATS_FILTERS, trustFilter: 'untrusted' };
    expect(chatsListSignature('alpha', a)).not.toBe(chatsListSignature('alpha', b));
  });
});
