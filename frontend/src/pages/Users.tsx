import React, { useEffect, useState, useCallback, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { usersApi } from '../api/client';
import type { User } from '../types';
import { ShieldAlert, Bot } from 'lucide-react';
import Breadcrumbs from '../components/Breadcrumbs';
import Skeleton from '../components/Skeleton';
import UserAvatar from '../components/UserAvatar';
import FilterBar from '../components/ui/FilterBar';
import FilterChip from '../components/ui/FilterChip';
import Badge from '../components/ui/Badge';
import { useTelegramBackButton } from '../hooks/useTelegramBackButton';
import { formatDate } from '../lib/dateFormat';

const STORAGE_KEY = 'users_filters';

const UsersPage: React.FC = () => {
  const navigate = useNavigate();
  // Корневая вкладка -- нативную кнопку "Назад" Telegram прячем
  useTelegramBackButton(false);
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState('');

  const getInitialState = () => {
    try {
      const saved = sessionStorage.getItem(STORAGE_KEY);
      if (saved) return JSON.parse(saved);
    } catch {
      // Ignore parse errors
    }
    return {
      sortBy: 'updated_at',
      sortOrder: 'desc',
      filterPremium: null,
      filterTrusted: null,
      filterModerator: null,
      filterSuspicious: null
    };
  };

  const [initialState] = useState(getInitialState);

  const [sortBy, setSortBy] = useState<string>(initialState.sortBy);
  const [sortOrder, setSortOrder] = useState<'asc' | 'desc'>(initialState.sortOrder);

  const [filterPremium, setFilterPremium] = useState<boolean | null>(initialState.filterPremium);
  const [filterTrusted, setFilterTrusted] = useState<boolean | null>(initialState.filterTrusted);
  const [filterModerator, setFilterModerator] = useState<boolean | null>(initialState.filterModerator);
  // Старая сессия без этого поля: undefined -> null
  const [filterSuspicious, setFilterSuspicious] = useState<boolean | null>(initialState.filterSuspicious === true ? true : null);

  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(true);

  useEffect(() => {
    const state = {
      sortBy,
      sortOrder,
      filterPremium,
      filterTrusted,
      filterModerator,
      filterSuspicious
    };
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  }, [sortBy, sortOrder, filterPremium, filterTrusted, filterModerator, filterSuspicious]);

  const resetFilters = () => {
    setSortBy('updated_at');
    setSortOrder('desc');
    setFilterPremium(null);
    setFilterTrusted(null);
    setFilterModerator(null);
    setFilterSuspicious(null);
    sessionStorage.removeItem(STORAGE_KEY);
  };

  const requestIdRef = useRef(0);

  const fetchUsers = useCallback(async (reset = false) => {
    if (loading && !reset) return;
    const requestId = ++requestIdRef.current;
    setLoading(true);
    try {
      const currentPage = reset ? 1 : page;
      const params: Parameters<typeof usersApi.getAll>[0] = {
        page: currentPage,
        limit: 20,
        query: query || undefined,
        sort_by: sortBy,
        sort_order: sortOrder,
      };

      if (filterPremium !== null) params.is_premium = filterPremium;
      if (filterTrusted !== null) params.is_trusted = filterTrusted;
      if (filterModerator !== null) params.is_bot_moderator = filterModerator;
      if (filterSuspicious !== null) params.suspicious_name = filterSuspicious;

      const res = await usersApi.getAll(params);

      // Игнорируем устаревший ответ, если за время запроса ушёл более новый
      if (requestIdRef.current !== requestId) return;

      if (reset) {
        setUsers(res.items);
      } else {
        setUsers((prev) => [...prev, ...res.items]);
      }

      setHasMore(currentPage < res.pagination.total_pages);
      setPage(currentPage + 1);
    } catch {
      // Error handled by interceptor
    } finally {
      if (requestIdRef.current === requestId) {
        setLoading(false);
      }
    }
  }, [page, query, sortBy, sortOrder, filterPremium, filterTrusted, filterModerator, filterSuspicious, loading]);

  useEffect(() => {
    const timer = setTimeout(() => {
      fetchUsers(true);
    }, 300);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, sortBy, sortOrder, filterPremium, filterTrusted, filterModerator, filterSuspicious]);

  const UserBadges = ({ user }: { user: User }) => (
    <div className="flex gap-1 flex-wrap">
      {user.is_bot && <Badge variant="gray" icon={Bot}>Бот</Badge>}
      {user.is_gban && <Badge variant="red" icon={ShieldAlert}>Глобальный бан</Badge>}
      {user.is_premium && <Badge variant="purple">Premium</Badge>}
      {user.is_trusted && <Badge variant="green">Доверенный</Badge>}
      {user.is_bot_moderator && <Badge variant="blue">Модератор</Badge>}
    </div>
  );

  return (
    <div className="p-4 max-w-7xl mx-auto">
      <Breadcrumbs />

      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-bold">Пользователи</h1>
      </div>

      <FilterBar
        search={query}
        onSearchChange={setQuery}
        searchPlaceholder="Поиск пользователей…"
        sortOrder={sortOrder}
        onSortOrderChange={(v) => setSortOrder(v)}
      >
        <FilterChip active={filterPremium === null && filterTrusted === null && filterModerator === null && filterSuspicious === null} onClick={resetFilters}>Все</FilterChip>
        <FilterChip active={filterPremium === true} onClick={() => setFilterPremium(filterPremium === true ? null : true)}>Premium</FilterChip>
        <FilterChip active={filterModerator === true} onClick={() => setFilterModerator(filterModerator === true ? null : true)}>Модератор</FilterChip>
        <FilterChip active={filterTrusted === true} onClick={() => setFilterTrusted(filterTrusted === true ? null : true)}>Доверенные</FilterChip>
        <FilterChip active={filterSuspicious === true} onClick={() => setFilterSuspicious(filterSuspicious === true ? null : true)}>Подозрительное имя</FilterChip>
        <select
          value={sortBy}
          onChange={(e) => setSortBy(e.target.value)}
          className="ml-auto px-2.5 py-1.5 rounded-full text-xs font-medium bg-elevated text-hint border border-border appearance-none cursor-pointer"
        >
          <option value="updated_at">По активности</option>
          <option value="created_at">По дате</option>
          <option value="badges">По значкам</option>
          <option value="username">По имени пользователя</option>
        </select>
      </FilterBar>

      {/* Desktop Table View */}
      <div className="hidden md:block bg-surface rounded-[14px] border border-border overflow-hidden">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-border text-hint text-sm">
              <th className="p-4 font-medium">Пользователь</th>
              <th className="p-4 font-medium">ID</th>
              <th className="p-4 font-medium">Значки</th>
              <th className="p-4 font-medium">Создан</th>
            </tr>
          </thead>
          <tbody>
            {loading && users.length === 0 ? (
              Array.from({ length: 5 }).map((_, i) => (
                <tr key={i} className="border-b border-border last:border-none">
                  <td className="p-4"><div className="flex items-center gap-3"><Skeleton className="w-10 h-10 rounded-full" /><div className="space-y-2"><Skeleton className="w-32 h-4" /><Skeleton className="w-20 h-3" /></div></div></td>
                  <td className="p-4"><Skeleton className="w-20 h-4" /></td>
                  <td className="p-4"><Skeleton className="w-40 h-6" /></td>
                  <td className="p-4"><Skeleton className="w-24 h-4" /></td>
                </tr>
              ))
            ) : (
              users.map((user) => (
                <tr
                  key={user.id}
                  onClick={() => navigate(`/users/${user.id}`)}
                  onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); navigate(`/users/${user.id}`); } }}
                  tabIndex={0}
                  className="border-b border-border last:border-none hover:bg-elevated/50 cursor-pointer transition-colors"
                >
                  <td className="p-4">
                    <div className="flex items-center gap-3">
                      <UserAvatar userId={user.id} photoId={user.photo_id} />
                      <div>
                        <div className="font-bold">{user.first_name} {user.last_name}</div>
                        <div className="text-xs text-hint">@{user.username || 'Без username'}</div>
                      </div>
                    </div>
                  </td>
                  <td className="p-4 text-sm font-mono text-hint">{user.id}</td>
                  <td className="p-4">
                    <UserBadges user={user} />
                  </td>
                  <td className="p-4 text-sm text-hint">
                    {formatDate(user.created_at)}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
        {users.length === 0 && !loading && (
          <div className="p-8 text-center text-hint">Пользователи не найдены</div>
        )}
      </div>

      {/* Mobile Card View */}
      <div className="md:hidden flex flex-col gap-2">
        {loading && users.length === 0 ? (
          Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="bg-surface border border-border p-3 rounded-[14px] space-y-3">
              <div className="flex items-center gap-3">
                <Skeleton className="w-10 h-10 rounded-full" />
                <div className="flex-1 space-y-2">
                  <Skeleton className="w-3/4 h-4" />
                  <Skeleton className="w-1/2 h-3" />
                </div>
              </div>
              <Skeleton className="w-full h-6" />
            </div>
          ))
        ) : (
          users.map((user) => (
            <div
              key={user.id}
              onClick={() => navigate(`/users/${user.id}`)}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); navigate(`/users/${user.id}`); } }}
              role="button"
              tabIndex={0}
              className="bg-surface p-3 rounded-[14px] cursor-pointer border border-border"
            >
              <div className="flex items-center gap-3 mb-2">
                <UserAvatar userId={user.id} photoId={user.photo_id} />
                <div>
                  <div className="font-bold">
                    {user.first_name} {user.last_name}
                  </div>
                  <div className="text-hint text-sm">
                    @{user.username || 'Без username'} | ID: {user.id}
                  </div>
                </div>
              </div>
              <div className="mt-2">
                <UserBadges user={user} />
              </div>
            </div>
          ))
        )}
      </div>

      {hasMore && (
        <button
          onClick={() => fetchUsers(false)}
          disabled={loading}
          className="w-full p-3 mt-4 text-button font-medium hover:bg-elevated/50 rounded-lg transition-colors"
        >
          {loading ? 'Загрузка…' : 'Показать ещё'}
        </button>
      )}
    </div>
  );
};

export default UsersPage;
