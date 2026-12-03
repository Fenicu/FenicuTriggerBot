import React, { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { watchApi } from '../api/client';
import { setWatchPending } from '../store/store';
import type { WatchSummary } from '../types';
import Breadcrumbs from '../components/Breadcrumbs';
import SegmentControl from '../components/ui/SegmentControl';
import WatchQueue from '../components/watch/WatchQueue';
import WatchSearch from '../components/watch/WatchSearch';
import WatchRules from '../components/watch/WatchRules';
import { useTelegramBackButton } from '../hooks/useTelegramBackButton';

type Tab = 'queue' | 'search' | 'rules';

const TABS: { value: Tab; label: string }[] = [
  { value: 'queue', label: 'Очередь' },
  { value: 'search', label: 'Поиск' },
  { value: 'rules', label: 'Правила' },
];

const isTab = (v: string | null): v is Tab => v === 'queue' || v === 'search' || v === 'rules';

const WatchPage: React.FC = () => {
  // Корневая вкладка -- нативную кнопку "Назад" Telegram прячем
  useTelegramBackButton(false);
  const [params, setParams] = useSearchParams();
  const tabParam = params.get('tab');
  const tab: Tab = isTab(tabParam) ? tabParam : 'queue';
  const [summary, setSummary] = useState<WatchSummary | null>(null);

  const refreshSummary = useCallback(() => {
    watchApi
      .getSummary()
      .then((s) => {
        setSummary(s);
        setWatchPending(s.pending);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    refreshSummary();
  }, [refreshSummary]);

  const selectTab = (value: Tab) => setParams(value === 'queue' ? {} : { tab: value }, { replace: true });

  return (
    <div className="p-4 max-w-7xl mx-auto">
      <Breadcrumbs />
      <div className="flex items-center justify-between mb-4">
        <h1 className="text-2xl font-bold">Наблюдение</h1>
      </div>
      <div className="mb-4 md:max-w-md">
        <SegmentControl options={TABS} value={tab} onChange={selectTab} />
      </div>
      {tab === 'queue' && <WatchQueue summary={summary} onChanged={refreshSummary} />}
      {tab === 'search' && <WatchSearch summary={summary} onChanged={refreshSummary} />}
      {tab === 'rules' && <WatchRules onChanged={refreshSummary} />}
    </div>
  );
};

export default WatchPage;
