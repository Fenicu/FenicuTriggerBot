import React, { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import { Database, ListFilter, Lock, Pencil, Play, Plus, Save, Trash2 } from 'lucide-react';
import { watchApi } from '../../api/client';
import { confirm, prompt, toast } from '../../store/store';
import type {
  WatchBackfillProgress,
  WatchDryRun,
  WatchPattern,
  WatchPatternList,
  WatchPatternPreview,
} from '../../types';
import { errorDetail } from '../../lib/errors';
import { chatsWord, moreLabel, usernameLabel } from '../../lib/watch';
import { formatDateTime } from '../../lib/dateFormat';
import Skeleton from '../Skeleton';
import Button from '../ui/Button';
import Card from '../ui/Card';
import DataCell from '../ui/DataCell';
import Toggle from '../ui/Toggle';

const PREVIEW_DEBOUNCE_MS = 400;
const PROGRESS_POLL_MS = 2000;
const DRY_RUN_SHOWN = 30;

const PatternRow: React.FC<{
  pattern: WatchPattern;
  canEdit: boolean;
  onToggle: (value: boolean) => void;
  onEdit: () => void;
  onDelete: () => void;
}> = ({ pattern, canEdit, onToggle, onEdit, onDelete }) => (
  <div className="flex items-center gap-3 py-2.5 border-t border-border">
    <div className="min-w-0 flex-1">
      <code
        className={`block text-[13px] font-mono break-all ${pattern.is_enabled ? 'text-text' : 'text-hint line-through'}`}
      >
        {pattern.pattern}
      </code>
      <div className="text-hint text-xs mt-0.5">совпадает: {pattern.matched_users} польз.</div>
    </div>
    {canEdit && (
      <>
        <button type="button" onClick={onEdit} className="p-1.5 text-hint hover:text-text" aria-label="Изменить шаблон">
          <Pencil size={16} />
        </button>
        <button type="button" onClick={onDelete} className="p-1.5 text-hint hover:text-danger" aria-label="Удалить шаблон">
          <Trash2 size={16} />
        </button>
        <Toggle value={pattern.is_enabled} onChange={onToggle} ariaLabel="Включить шаблон" />
      </>
    )}
  </div>
);

const DryRunResult: React.FC<{ result: WatchDryRun; onClose: () => void }> = ({ result, onClose }) => {
  const shown = result.items.slice(0, DRY_RUN_SHOWN);
  const more = moreLabel(result.total, shown.length);
  return (
    <Card icon={Play} title={`Пробный прогон: ${result.total} ${chatsWord(result.total)}`}>
      <div className="text-hint text-[13px] mb-2">
        Столько чатов встанет под наблюдение по включённым шаблонам, черновику и рецидивистам. Ничего не изменено.
      </div>
      {shown.length > 0 && (
        <div className="bg-elevated/60 rounded-[10px] px-3 mb-3">
          {shown.map((c) => (
            <div key={c.chat_id} className="py-2 border-t border-border first:border-t-0">
              <div className="text-sm truncate">
                {c.title || `Чат ${c.chat_id}`} <span className="text-hint text-xs">· триггеров: {c.triggers}</span>
              </div>
              <div className="text-hint text-xs break-words">{c.reason}</div>
            </div>
          ))}
          {more && <div className="text-hint text-xs py-2 border-t border-border">{more}</div>}
        </div>
      )}
      <Button variant="secondary" className="w-full !py-2.5" onClick={onClose}>
        Скрыть
      </Button>
    </Card>
  );
};

const progressText = (p: WatchBackfillProgress): string => {
  if (p.status === 'running') {
    return p.total ? `Идёт: обработано ${p.processed} из ${p.total}, поставлено ${p.watched}` : 'Идёт подсчёт чатов…';
  }
  if (p.status === 'completed') {
    const when = p.finished_at ? ` · ${formatDateTime(p.finished_at)}` : '';
    return `Готово: поставлено ${p.watched} из ${p.total}${when}`;
  }
  if (p.status === 'interrupted') {
    return `Прогон прерван (перезапуск API): поставлено ${p.watched} из ${p.total}. Можно запустить заново`;
  }
  if (p.status === 'failed') return `Прогон прервался: поставлено ${p.watched} из ${p.total}. Подробности в логах API`;
  return '';
};

const ApplyCard: React.FC<{ onChanged: () => void }> = ({ onChanged }) => {
  const [progress, setProgress] = useState<WatchBackfillProgress | null>(null);
  const [starting, setStarting] = useState(false);
  const running = progress?.status === 'running';

  useEffect(() => {
    watchApi.getBackfillProgress().then(setProgress).catch(() => {});
  }, []);

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      watchApi
        .getBackfillProgress()
        .then((p) => {
          setProgress(p);
          if (p.status !== 'running') onChanged();
        })
        .catch(() => {});
    }, PROGRESS_POLL_MS);
    return () => clearInterval(timer);
  }, [running, onChanged]);

  const apply = async () => {
    setStarting(true);
    try {
      const dry = await watchApi.dryRun();
      if (dry.total === 0) {
        toast.info('Новых чатов для наблюдения нет');
        return;
      }
      const confirmed = await confirm({
        title: 'Применить к базе',
        message: `Под наблюдение встанут ${dry.total} ${chatsWord(dry.total)}. На каждый в канал модерации уйдёт карточка, с паузой между ними. Продолжить?`,
        confirmText: 'Применить',
        cancelText: 'Отмена',
        variant: 'warning',
      });
      if (!confirmed) return;
      setProgress(await watchApi.runBackfill());
      toast.success('Постановка на наблюдение запущена');
    } catch (e) {
      if (axios.isAxiosError(e) && e.response?.status === 409) {
        // Уже идёт другой запуск: показываем его прогресс и включаем опрос
        setProgress(await watchApi.getBackfillProgress());
      }
      // Остальные ошибки показал перехватчик
    } finally {
      setStarting(false);
    }
  };

  const percent = progress && progress.total ? Math.round((progress.processed / progress.total) * 100) : 0;

  return (
    <Card icon={Database} title="Применить к базе">
      <div className="text-hint text-[13px] mb-3">
        Поставит на наблюдение чаты, где авторы триггеров подходят под включённые шаблоны или уже попадались в
        забаненных чатах. Снятые модераторами и забаненные чаты не трогаются.
      </div>
      {progress && progress.status !== 'idle' && (
        <div className="bg-elevated/60 rounded-[10px] p-3 mb-3">
          <div className={`text-[13px] ${progress.status === 'failed' ? 'text-danger' : ''}`}>{progressText(progress)}</div>
          {running && (
            <div className="h-1.5 rounded-full bg-elevated mt-2 overflow-hidden">
              <div className="h-full bg-button transition-all" style={{ width: `${percent}%` }} />
            </div>
          )}
          {progress.started_by && <div className="text-hint text-xs mt-1">Запустил {progress.started_by}</div>}
        </div>
      )}
      <Button
        variant="secondary"
        className="w-full !py-2.5 flex items-center justify-center gap-1.5"
        disabled={running || starting}
        onClick={apply}
      >
        <Database size={15} />
        {running ? 'Идёт постановка…' : 'Применить к базе'}
      </Button>
    </Card>
  );
};

const NewPatternCard: React.FC<{ onSaved: (p: WatchPattern) => void; onDryRun: (r: WatchDryRun) => void }> = ({
  onSaved,
  onDryRun,
}) => {
  const [draft, setDraft] = useState('');
  const [preview, setPreview] = useState<WatchPatternPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const text = draft.trim();

  useEffect(() => {
    if (!text) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      watchApi
        .previewPattern(text, controller.signal)
        .then((p) => {
          setPreview(p);
          setError(null);
        })
        .catch((e) => {
          if (axios.isCancel(e)) return;
          setPreview(null);
          setError(errorDetail(axios.isAxiosError(e) ? e.response?.data?.detail : undefined, 'Не удалось проверить шаблон'));
        });
    }, PREVIEW_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [text]);

  const change = (value: string) => {
    setDraft(value);
    if (!value.trim()) {
      setPreview(null);
      setError(null);
    }
  };

  const dryRun = async () => {
    setBusy(true);
    try {
      onDryRun(await watchApi.dryRun(text || undefined));
    } catch {
      // Ошибку показал перехватчик
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    setBusy(true);
    try {
      const created = await watchApi.createPattern(text);
      toast.success('Шаблон сохранён');
      change('');
      onSaved(created);
    } catch {
      // Ошибку показал перехватчик
    } finally {
      setBusy(false);
    }
  };

  const more = preview ? moreLabel(preview.matched_users, preview.samples.length) : null;

  return (
    <Card icon={Plus} title="Новый шаблон">
      <input
        value={draft}
        onChange={(e) => change(e.target.value)}
        placeholder="например: ищу\s*(водител|дроп)"
        maxLength={200}
        spellCheck={false}
        autoCapitalize="off"
        autoCorrect="off"
        className={`w-full bg-elevated rounded-[10px] px-3 py-2.5 font-mono text-[13px] mb-3 border outline-none ${
          error ? 'border-danger' : 'border-border focus:border-button'
        }`}
      />
      {error && <div className="text-danger text-[13px] mb-3">{error}</div>}
      {preview && !error && (
        <div className="bg-elevated/60 rounded-[10px] p-3 mb-3">
          <div className="grid grid-cols-2 gap-2 mb-3">
            <DataCell label="Совпадёт людей" value={preview.matched_users} />
            <DataCell
              label="Встанут под наблюдение"
              value={
                <span className={preview.new_chats ? 'text-warning' : ''}>
                  {preview.new_chats} {chatsWord(preview.new_chats)}
                </span>
              }
            />
          </div>
          {preview.samples.length > 0 && (
            <>
              <div className="text-[13px] text-hint mb-1.5">Примеры совпадений:</div>
              <div className="space-y-1 text-[13px]">
                {preview.samples.map((s) => (
                  <div key={s.user_id} className="truncate">
                    {s.name} · <span className="text-hint">{usernameLabel(s.username)}</span>
                  </div>
                ))}
                {more && <div className="text-hint">{more}</div>}
              </div>
            </>
          )}
        </div>
      )}
      <div className="grid grid-cols-2 gap-2">
        <Button
          variant="secondary"
          className="!px-2 flex items-center justify-center gap-1.5"
          disabled={busy || Boolean(error)}
          onClick={dryRun}
        >
          <Play size={15} />Пробный прогон
        </Button>
        <Button
          className="!px-2 flex items-center justify-center gap-1.5"
          disabled={busy || !text || Boolean(error)}
          onClick={save}
        >
          <Save size={15} />Сохранить
        </Button>
      </div>
    </Card>
  );
};

const WatchRules: React.FC<{ onChanged: () => void }> = ({ onChanged }) => {
  const [list, setList] = useState<WatchPatternList | null>(null);
  const [dryRun, setDryRun] = useState<WatchDryRun | null>(null);

  const load = useCallback(() => {
    watchApi.getPatterns().then(setList).catch(() => {});
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const replace = (updated: WatchPattern) =>
    setList((prev) => prev && { ...prev, items: prev.items.map((p) => (p.id === updated.id ? updated : p)) });

  const toggle = async (p: WatchPattern, value: boolean) => {
    try {
      replace(await watchApi.updatePattern(p.id, { is_enabled: value }));
      onChanged();
    } catch {
      // Ошибку показал перехватчик
    }
  };

  const edit = async (p: WatchPattern) => {
    const value = await prompt({
      title: 'Изменить шаблон',
      message: 'Регулярное выражение без учёта регистра',
      defaultValue: p.pattern,
      maxLength: 200,
      confirmText: 'Сохранить',
    });
    if (!value || value.trim() === p.pattern) return;
    try {
      replace(await watchApi.updatePattern(p.id, { pattern: value }));
      toast.success('Шаблон изменён');
      onChanged();
    } catch {
      // Ошибку показал перехватчик
    }
  };

  const remove = async (p: WatchPattern) => {
    const confirmed = await confirm({
      title: 'Удалить шаблон',
      message: `Шаблон «${p.pattern}» перестанет ставить чаты на наблюдение. Уже поставленные чаты останутся под наблюдением.`,
      confirmText: 'Удалить',
      cancelText: 'Отмена',
      variant: 'danger',
    });
    if (!confirmed) return;
    try {
      await watchApi.deletePattern(p.id);
      setList((prev) => prev && { ...prev, items: prev.items.filter((i) => i.id !== p.id) });
      toast.success('Шаблон удалён');
      onChanged();
    } catch {
      // Ошибку показал перехватчик
    }
  };

  if (!list) {
    return (
      <div className="bg-surface border border-border rounded-[14px] p-4 space-y-3">
        <Skeleton className="w-1/3 h-5" />
        <Skeleton className="w-full h-10" />
        <Skeleton className="w-full h-10" />
      </div>
    );
  }

  const canEdit = list.can_edit;
  const patternsCard = (
    <Card icon={canEdit ? ListFilter : Lock} title="Шаблоны имён">
      <div className="text-hint text-[13px] mb-3">
        {canEdit
          ? 'Без учёта регистра, по строке «имя фамилия username». Выключенный шаблон не ставит чаты на наблюдение.'
          : 'Без учёта регистра. Менять может только владелец и назначенные модераторы.'}
      </div>
      {list.items.length === 0 && <div className="text-hint text-[13px] py-2.5 border-t border-border">Шаблонов нет</div>}
      {list.items.map((p) => (
        <PatternRow
          key={p.id}
          pattern={p}
          canEdit={canEdit}
          onToggle={(v) => toggle(p, v)}
          onEdit={() => edit(p)}
          onDelete={() => remove(p)}
        />
      ))}
    </Card>
  );

  if (!canEdit) return <div className="lg:max-w-2xl">{patternsCard}</div>;

  return (
    <div className="lg:grid lg:grid-cols-2 lg:gap-4 lg:items-start">
      <div>{patternsCard}</div>
      <div>
        <NewPatternCard
          onSaved={(created) => {
            setList((prev) => prev && { ...prev, items: [...prev.items, created] });
            onChanged();
          }}
          onDryRun={setDryRun}
        />
        {dryRun && <DryRunResult result={dryRun} onClose={() => setDryRun(null)} />}
        <ApplyCard onChanged={onChanged} />
      </div>
    </div>
  );
};

export default WatchRules;
