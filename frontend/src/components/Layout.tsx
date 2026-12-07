import React, { useEffect } from 'react';
import { Outlet, useNavigate, useLocation } from 'react-router-dom';
import { Users, MessageSquare, BarChart3, Zap, Eye } from 'lucide-react';
import { MAIN_SCROLL_ELEMENT_ID } from '../lib/chatsListSnapshot';
import { watchApi } from '../api/client';
import { setWatchPending, useWatchPending } from '../store/store';
import { badgeCount } from '../lib/watch';
import { shouldPollSummary } from '../lib/request';

const WATCH_POLL_MS = 60_000;

const CountBadge: React.FC<{ value: string; className: string }> = ({ value, className }) => (
  <span
    className={`min-w-[18px] h-[18px] px-1 rounded-full bg-danger text-white text-[10px] font-bold flex items-center justify-center ${className}`}
  >
    {value}
  </span>
);

const Layout: React.FC = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const watchBadge = badgeCount(useWatchPending());

  // Счётчик значка: при смене страницы и раз в минуту
  useEffect(() => {
    let cancelled = false;
    const refresh = () => {
      if (!shouldPollSummary(document.hidden)) return;
      watchApi
        .getSummary({ silent: true })
        .then((s) => {
          if (!cancelled) setWatchPending(s.pending);
        })
        .catch(() => {});
    };
    refresh();
    const timer = setInterval(refresh, WATCH_POLL_MS);
    // Вернулись на вкладку — обновляем значок сразу, не ждём минуту
    document.addEventListener('visibilitychange', refresh);
    return () => {
      cancelled = true;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [location.pathname]);

  const tabs = [
    { path: '/', icon: BarChart3, label: 'Главная' },
    { path: '/users', icon: Users, label: 'Пользователи' },
    { path: '/chats', icon: MessageSquare, label: 'Чаты' },
    { path: '/triggers', icon: Zap, label: 'Триггеры' },
    { path: '/watch', icon: Eye, label: 'Наблюдение', badge: watchBadge },
  ];

  return (
    <div className="flex h-screen overflow-hidden bg-bg text-text">
      {/* Desktop Sidebar */}
      <aside className="hidden md:flex flex-col w-64 bg-surface border-r border-border">
        <div className="p-6 border-b border-border">
          <h1 className="text-xl font-bold flex items-center gap-2">
            <Zap className="text-button" size={24} />
            <span>Trigger App</span>
          </h1>
        </div>
        <nav className="flex-1 p-4 space-y-2">
          {tabs.map((tab) => {
            const isActive = location.pathname === tab.path;
            return (
              <button
                key={tab.path}
                onClick={() => navigate(tab.path)}
                className={`w-full flex items-center gap-3 px-4 py-3 rounded-lg transition-colors ${
                  isActive
                    ? 'bg-button text-button-text'
                    : 'bg-elevated/50 text-text border border-border hover:bg-elevated'
                }`}
              >
                <tab.icon size={20} />
                <span className="font-medium">{tab.label}</span>
                {tab.badge && <CountBadge value={tab.badge} className="ml-auto" />}
              </button>
            );
          })}
        </nav>
      </aside>

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col min-w-0 relative">
        <main id={MAIN_SCROLL_ELEMENT_ID} className="flex-1 overflow-y-auto overflow-x-hidden pb-20 md:pb-0">
          <div className="max-w-7xl mx-auto w-full">
            <Outlet />
          </div>
        </main>

        {/* Mobile Bottom Navigation */}
        <div className="md:hidden fixed bottom-0 left-0 right-0 bg-surface border-t border-border flex justify-around py-2 z-50 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
          {tabs.map((tab) => {
            const isActive = location.pathname === tab.path;
            return (
              <button
                key={tab.path}
                onClick={() => navigate(tab.path)}
                className={`flex flex-col items-center bg-transparent w-full py-1 ${
                  isActive ? 'text-button' : 'text-hint'
                }`}
              >
                <span className="relative">
                  <tab.icon size={24} />
                  {tab.badge && <CountBadge value={tab.badge} className="absolute -top-1.5 -right-2.5" />}
                </span>
                <span className="text-[10px] mt-1">{tab.label}</span>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
};

export default Layout;
