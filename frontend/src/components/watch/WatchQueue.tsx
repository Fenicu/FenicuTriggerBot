import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Ban, Eye, EyeOff, ExternalLink, ShieldAlert } from 'lucide-react';
import { chatsApi, watchApi } from '../../api/client';
import { confirm, prompt, toast } from '../../store/store';
import type { WatchQueueFilter, WatchQueueItem, WatchSummary } from '../../types';
import { clearedLabel, mergeQueuePage, queueHasMore, sinceLabel } from '../../lib/watch';
import ChatAvatar from '../ChatAvatar';
import Skeleton from '../Skeleton';
import Badge from '../ui/Badge';
import Button from '../ui/Button';
import DataCell from '../ui/DataCell';
import FilterChip from '../ui/FilterChip';

const PAGE_SIZE = 20;

const EMPTY_TEXT: Record<WatchQueueFilter, string> = {
  pending: 'Чатов, ждущих решения, нет',
  watched: 'Под наблюдением нет чатов',
  cleared: 'Снятых с наблюдения чатов нет',
};

const ACTION_CLASS = '!px-2 !py-2.5 flex items-center justify-center gap-1.5';

interface QueueCardProps {
  item: WatchQueueItem;
  onOpen: () => void;
  onBan: () => void;
  onUnwatch: () => void;
  onRewatch: () => void;
}

const QueueCard: React.FC<QueueCardProps> = ({ item, onOpen, onBan, onUnwatch, onRewatch }) => {
  const cleared = item.watch_status === 'cleared';
  const title = item.title || (item.username ? `@${item.username}` : `Чат ${item.chat_id}`);

  return (
    <div className="min-w-0 bg-surface border border-border rounded-[14px] p-3 flex flex-col">
      <div className="flex items-center gap-3 mb-2.5">
        <ChatAvatar chatId={item.chat_id} photoId={item.photo_id} />
        <div className="min-w-0 flex-1">
          <div className="font-bold truncate">{title}</div>
          <div className="text-hint text-sm truncate">{cleared ? clearedLabel(item) : sinceLabel(item)}</div>
        </div>
        {cleared ? (
          <Badge variant="gray">Снято</Badge>
        ) : item.triggers_pending > 0 ? (
          <Badge variant="red">ждут {item.triggers_pending}</Badge>
        ) : (
          <Badge variant="orange">Под наблюдением</Badge>
        )}
      </div>
      {item.watch_reason && (
        <div className="bg-warning/10 text-warning text-[13px] rounded-[10px] px-3 py-2 mb-2.5 flex gap-2">
          <ShieldAlert size={16} className="shrink-0 mt-0.5" />
          <span className="break-words min-w-0">{item.watch_reason}</span>
        </div>
      )}
      <div className="grid grid-cols-3 gap-2 mb-3 mt-auto">
        <DataCell label="Триггеров" value={item.triggers_total} />
        <DataCell label="Новых" value={cleared ? '—' : item.triggers_new} />
        <DataCell
          label="Ждут решения"
          value={<span className={item.triggers_pending ? 'text-danger' : ''}>{item.triggers_pending}</span>}
        />
      </div>
      <div className="grid grid-cols-3 gap-2">
        <Button variant="secondary" className={ACTION_CLASS} onClick={onOpen}>
          <ExternalLink size={15} />Открыть
        </Button>
        <Button variant="danger" className={ACTION_CLASS} onClick={onBan}>
          <Ban size={15} />Бан
        </Button>
        {cleared ? (
          <Button variant="secondary" className={ACTION_CLASS} onClick={onRewatch}>
            <Eye size={15} />Вернуть
          </Button>
        ) : (
          <Button variant="secondary" className={ACTION_CLASS} onClick={onUnwatch}>
            <EyeOff size={15} />Снять
          </Button>
        )}
      </div>
    </div>
  );
};

interface WatchQueueProps {
  summary: WatchSummary | null;
  onChanged: () => void;
}

const WatchQueue: React.FC<WatchQueueProps> = ({ summary, onChanged }) => {
  const navigate = useNavigate();
  const [filter, setFilter] = useState<WatchQueueFilter>('pending');
  const [items, setItems] = useState<WatchQueueItem[]>([]);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  // Быстрое переключение фильтров: ответ на устаревший запрос отбрасываем
  const requestIdRef = useRef(0);

  const load = useCallback(async (nextPage: number, current: WatchQueueFilter) => {
    const requestId = ++requestIdRef.current;
    setLoading(true);
    try {
      const res = await watchApi.getQueue({ filter: current, page: nextPage, limit: PAGE_SIZE });
      if (requestId !== requestIdRef.current) return;
      setItems((prev) => mergeQueuePage(prev, nextPage, res.items));
      // Пустая страница — конец списка: кнопка не должна тянуть пустые страницы
      setHasMore(queueHasMore((nextPage - 1) * PAGE_SIZE + res.items.length, res.pagination.total, res.items.length));
      setPage(nextPage);
    } catch {
      // Ошибку показал перехватчик
    } finally {
      if (requestId === requestIdRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load(1, filter);
  }, [filter, load]);

  // После решения перечитываем фильтр с первой страницы: локальное удаление
  // сдвигало page и «Показать ещё» пропускало чат, а новые наблюдения по бану
  // (другие чаты нарушителя) иначе не появлялись вовсе.
  const reload = async () => {
    onChanged();
    await load(1, filter);
  };

  const ban = async (item: WatchQueueItem) => {
    const reason = await prompt({
      title: 'Бан чата',
      message: 'Укажите причину бана',
      placeholder: 'Причина…',
      defaultValue: item.watch_reason || '',
      confirmText: 'Забанить',
    });
    if (!reason) return;
    try {
      await chatsApi.ban(item.chat_id, { reason });
      toast.success('Чат забанен');
      await reload();
    } catch {
      // Ошибку показал перехватчик
    }
  };

  const unwatch = async (item: WatchQueueItem) => {
    const confirmed = await confirm({
      title: 'Снять наблюдение',
      message: 'Автоматически чат больше не попадёт под наблюдение. Продолжить?',
      confirmText: 'Снять',
      cancelText: 'Отмена',
      variant: 'warning',
    });
    if (!confirmed) return;
    try {
      await chatsApi.unwatch(item.chat_id);
      toast.success('Наблюдение снято');
      await reload();
    } catch {
      // Ошибку показал перехватчик
    }
  };

  const rewatch = async (item: WatchQueueItem) => {
    const reason = await prompt({
      title: 'Наблюдение за чатом',
      message: 'Новые триггеры чата будут уходить модераторам даже при чистом вердикте модели. Укажите причину.',
      placeholder: 'Причина…',
      defaultValue: item.watch_reason || '',
      maxLength: 1000,
      confirmText: 'Поставить',
    });
    if (!reason) return;
    try {
      await chatsApi.watch(item.chat_id, reason);
      toast.success('Чат под наблюдением');
      await reload();
    } catch {
      // Ошибку показал перехватчик
    }
  };

  const chip = (value: WatchQueueFilter, label: string, count?: number) => (
    <FilterChip active={filter === value} onClick={() => setFilter(value)}>
      {label}{count !== undefined ? ` · ${count}` : ''}
    </FilterChip>
  );

  return (
    <>
      <div className="flex gap-2 flex-wrap mb-4">
        {chip('pending', 'Ждут решения', summary?.pending)}
        {chip('watched', 'Все под наблюдением', summary?.watched)}
        {chip('cleared', 'Снятые', summary?.cleared)}
      </div>

      {loading && items.length === 0 ? (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 2xl:grid-cols-3">
          {Array.from({ length: 3 }).map((_, i) => (
            <div key={i} className="bg-surface border border-border rounded-[14px] p-3 space-y-3">
              <div className="flex items-center gap-3">
                <Skeleton className="w-10 h-10 rounded-full" />
                <div className="flex-1 space-y-2">
                  <Skeleton className="w-3/4 h-4" />
                  <Skeleton className="w-1/2 h-3" />
                </div>
              </div>
              <Skeleton className="w-full h-12" />
              <Skeleton className="w-full h-10" />
            </div>
          ))}
        </div>
      ) : items.length === 0 ? (
        <div className="bg-surface border border-border rounded-[14px] p-8 text-center text-hint">{EMPTY_TEXT[filter]}</div>
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 2xl:grid-cols-3">
          {items.map((item) => (
            <QueueCard
              key={item.chat_id}
              item={item}
              onOpen={() => navigate(`/chats/${item.chat_id}`)}
              onBan={() => ban(item)}
              onUnwatch={() => unwatch(item)}
              onRewatch={() => rewatch(item)}
            />
          ))}
        </div>
      )}

      {hasMore && (
        <button
          onClick={() => load(page + 1, filter)}
          disabled={loading}
          className="w-full p-3 mt-3 text-button font-medium hover:bg-elevated/50 rounded-lg transition-colors"
        >
          {loading ? 'Загрузка…' : 'Показать ещё'}
        </button>
      )}
    </>
  );
};

export default WatchQueue;
