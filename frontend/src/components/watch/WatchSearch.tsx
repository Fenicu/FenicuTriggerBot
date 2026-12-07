import React, { useCallback, useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Eye, UserX } from 'lucide-react';
import { watchApi } from '../../api/client';
import { toast } from '../../store/store';
import type { PaginatedResponse, WatchOffender, WatchSummary, WatchSuspiciousUser } from '../../types';
import { chatsWord, moreLabel, usernameLabel, userTitle, watchChatsButtonLabel } from '../../lib/watch';
import Skeleton from '../Skeleton';
import UserAvatar from '../UserAvatar';
import Badge from '../ui/Badge';
import Button from '../ui/Button';
import SegmentControl from '../ui/SegmentControl';
import WatchChatRow from './WatchChatRow';

const PAGE_SIZE = 20;
const PATTERN_LABEL_MAX = 40;

type SearchMode = 'offenders' | 'names';

const UserHeader: React.FC<{
  user: { user_id: number; first_name?: string | null; last_name?: string | null; username?: string | null };
  subtitle: string;
  aside?: React.ReactNode;
}> = ({ user, subtitle, aside }) => {
  const navigate = useNavigate();
  const open = () => navigate(`/users/${user.user_id}`);
  return (
    <div className="flex items-center gap-3 mb-2">
      <UserAvatar userId={user.user_id} />
      <div
        onClick={open}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } }}
        role="button"
        tabIndex={0}
        className="min-w-0 flex-1 cursor-pointer"
      >
        <div className="font-bold truncate">{userTitle(user)}</div>
        <div className="text-hint text-sm truncate">{subtitle}</div>
      </div>
      {aside}
    </div>
  );
};

const OffenderCard: React.FC<{ offender: WatchOffender; onWatched: (ids: number[]) => void }> = ({
  offender,
  onWatched,
}) => {
  const [busy, setBusy] = useState(false);
  const left = offender.watchable_chats;

  const watchAll = async () => {
    setBusy(true);
    try {
      const res = await watchApi.watchOffenderChats(offender.user_id);
      toast.success(`Под наблюдение: ${res.watched.length} ${chatsWord(res.watched.length)}`);
      onWatched(res.watched);
    } catch {
      // Ошибку показал перехватчик
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-w-0 bg-surface border border-border rounded-[14px] p-3 flex flex-col">
      <UserHeader user={offender} subtitle={`${usernameLabel(offender.username)} · id ${offender.user_id}`} />
      <div className="text-[13px] text-hint mb-1">Забанены за его триггеры:</div>
      <div className="flex gap-1.5 flex-wrap mb-3">
        {offender.banned_chats.map((c) => (
          <Badge key={c.chat_id} variant="red" title={String(c.chat_id)}>
            {c.title || `Чат ${c.chat_id}`}
          </Badge>
        ))}
      </div>
      <div className="text-[13px] text-hint mb-1">Активен сейчас:</div>
      {offender.active_chats.length ? (
        <div className="bg-elevated/60 rounded-[10px] px-3 mb-3">
          {offender.active_chats.map((c) => (
            <WatchChatRow key={c.chat_id} chat={c} />
          ))}
        </div>
      ) : (
        <div className="text-hint text-[13px] mb-3">Других чатов с его триггерами нет</div>
      )}
      <Button
        variant={left > 0 ? 'primary' : 'secondary'}
        className="w-full !py-2.5 flex items-center justify-center gap-2 mt-auto"
        disabled={left <= 0 || busy}
        onClick={watchAll}
      >
        {left > 0 && <Eye size={16} />}
        {watchChatsButtonLabel(left)}
      </Button>
    </div>
  );
};

const shortPattern = (pattern: string) =>
  pattern.length > PATTERN_LABEL_MAX ? `${pattern.slice(0, PATTERN_LABEL_MAX - 1)}…` : pattern;

const SuspiciousCard: React.FC<{ user: WatchSuspiciousUser }> = ({ user }) => {
  const more = moreLabel(user.chats_total, user.chats.length);
  return (
    <div className="min-w-0 bg-surface border border-border rounded-[14px] p-3">
      <UserHeader
        user={user}
        subtitle={usernameLabel(user.username)}
        aside={<UserX size={18} className="text-hint shrink-0" />}
      />
      {user.pattern && (
        <div className="flex gap-1.5 flex-wrap mb-2">
          <Badge variant="purple" title={user.pattern} className="font-mono break-all">
            шаблон: {shortPattern(user.pattern)}
          </Badge>
        </div>
      )}
      {user.chats.length ? (
        <div className="bg-elevated/60 rounded-[10px] px-3">
          {user.chats.map((c) => (
            <WatchChatRow key={c.chat_id} chat={c} />
          ))}
          {more && <div className="text-hint text-xs py-2 border-t border-border">{more}</div>}
        </div>
      ) : (
        <div className="text-hint text-[13px]">Ни в одном чате с ботом не замечен</div>
      )}
    </div>
  );
};

function usePagedList<T>(fetchPage: (page: number) => Promise<PaginatedResponse<T>>) {
  const [items, setItems] = useState<T[]>([]);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);

  const load = useCallback(
    async (nextPage: number) => {
      setLoading(true);
      try {
        const res = await fetchPage(nextPage);
        setItems((prev) => (nextPage === 1 ? res.items : [...prev, ...res.items]));
        setTotal(res.pagination.total);
        setPage(nextPage);
      } catch {
        // Ошибку показал перехватчик
      } finally {
        setLoading(false);
      }
    },
    [fetchPage],
  );

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load(1);
  }, [load]);

  return { items, setItems, total, loading, hasMore: items.length < total, loadMore: () => load(page + 1) };
}

const fetchOffenders = (page: number) => watchApi.getOffenders({ page, limit: PAGE_SIZE });
const fetchSuspicious = (page: number) => watchApi.getSuspiciousUsers({ page, limit: PAGE_SIZE });

const ListSkeleton: React.FC = () => (
  <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
    {Array.from({ length: 2 }).map((_, i) => (
      <div key={i} className="bg-surface border border-border rounded-[14px] p-3 space-y-3">
        <div className="flex items-center gap-3">
          <Skeleton className="w-10 h-10 rounded-full" />
          <div className="flex-1 space-y-2">
            <Skeleton className="w-2/3 h-4" />
            <Skeleton className="w-1/2 h-3" />
          </div>
        </div>
        <Skeleton className="w-full h-20" />
      </div>
    ))}
  </div>
);

const MoreButton: React.FC<{ loading: boolean; onClick: () => void }> = ({ loading, onClick }) => (
  <button
    onClick={onClick}
    disabled={loading}
    className="w-full p-3 mt-3 text-button font-medium hover:bg-elevated/50 rounded-lg transition-colors"
  >
    {loading ? 'Загрузка…' : 'Показать ещё'}
  </button>
);

const OffendersList: React.FC<{ onChanged: () => void }> = ({ onChanged }) => {
  const { items, setItems, loading, hasMore, loadMore } = usePagedList(fetchOffenders);

  const markWatched = (userId: number, ids: number[]) => {
    const watched = new Set(ids);
    setItems((prev) =>
      prev.map((o) => {
        if (o.user_id !== userId && !o.active_chats.some((c) => watched.has(c.chat_id))) return o;
        const active = o.active_chats.map((c) => (watched.has(c.chat_id) ? { ...c, watch_status: 'watched' } : c));
        return { ...o, active_chats: active, watchable_chats: active.filter((c) => !c.watch_status).length };
      }),
    );
    onChanged();
  };

  if (loading && items.length === 0) return <ListSkeleton />;
  if (items.length === 0) {
    return <div className="bg-surface border border-border rounded-[14px] p-8 text-center text-hint">Рецидивистов нет</div>;
  }
  return (
    <>
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
        {items.map((o) => (
          <OffenderCard key={o.user_id} offender={o} onWatched={(ids) => markWatched(o.user_id, ids)} />
        ))}
      </div>
      {hasMore && <MoreButton loading={loading} onClick={loadMore} />}
    </>
  );
};

const SuspiciousList: React.FC = () => {
  const { items, loading, hasMore, loadMore } = usePagedList(fetchSuspicious);

  return (
    <>
      <div className="text-hint text-[13px] mb-3">
        Люди, чьё имя совпало с шаблонами. Участие в чате без своих триггеров не учитывается при постановке на
        наблюдение, но видно здесь.
      </div>
      {loading && items.length === 0 ? (
        <ListSkeleton />
      ) : items.length === 0 ? (
        <div className="bg-surface border border-border rounded-[14px] p-8 text-center text-hint">
          Совпадений с шаблонами нет
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2 lg:items-start">
          {items.map((u) => (
            <SuspiciousCard key={u.user_id} user={u} />
          ))}
        </div>
      )}
      {hasMore && <MoreButton loading={loading} onClick={loadMore} />}
    </>
  );
};

const WatchSearch: React.FC<{ summary: WatchSummary | null; onChanged: () => void }> = ({ summary, onChanged }) => {
  const [params, setParams] = useSearchParams();
  const mode: SearchMode = params.get('mode') === 'names' ? 'names' : 'offenders';
  const setMode = (value: SearchMode) =>
    setParams(value === 'names' ? { tab: 'search', mode: 'names' } : { tab: 'search' }, { replace: true });
  const count = (n?: number) => (n !== undefined ? ` · ${n}` : '');

  return (
    <>
      <div className="mb-4 md:max-w-xl">
        <SegmentControl
          options={[
            { value: 'offenders' as SearchMode, label: `Рецидивисты${count(summary?.offenders)}` },
            { value: 'names' as SearchMode, label: `Подозрительные имена${count(summary?.suspicious_users)}` },
          ]}
          value={mode}
          onChange={setMode}
        />
      </div>
      {mode === 'offenders' ? <OffendersList onChanged={onChanged} /> : <SuspiciousList />}
    </>
  );
};

export default WatchSearch;
