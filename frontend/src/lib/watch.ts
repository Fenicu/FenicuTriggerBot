// Подписи страницы «Наблюдение»: склонения, даты, статусы чатов.

import { formatDate } from './dateFormat';

export function chatsWord(n: number): string {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return 'чат';
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 'чата';
  return 'чатов';
}

export function watchChatsButtonLabel(left: number): string {
  if (left <= 0) return 'Все чаты уже под наблюдением';
  return `Поставить ${left} ${chatsWord(left)} на наблюдение`;
}

/** дд.мм в текущем году, иначе дд.мм.гггг */
export function shortDate(value: string | null | undefined, now: Date = new Date()): string {
  if (!value) return '—';
  const date = new Date(value);
  if (isNaN(date.getTime())) return '—';
  if (date.getFullYear() !== now.getFullYear()) return formatDate(date);
  return date.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' });
}

export function sinceLabel(
  item: { watched_at?: string | null; watched_by?: string | null },
  now: Date = new Date(),
): string {
  const how = item.watched_by ? `вручную (${item.watched_by})` : 'автоматически';
  return `с ${shortDate(item.watched_at, now)} · ${how}`;
}

export function clearedLabel(
  item: { cleared_at?: string | null; cleared_by?: string | null },
  now: Date = new Date(),
): string {
  if (!item.cleared_at) return 'снято';
  const who = item.cleared_by ? ` · ${item.cleared_by}` : '';
  return `снято ${shortDate(item.cleared_at, now)}${who}`;
}

export type ChatRefStatus = 'banned' | 'watched' | 'cleared' | 'clean';

export function chatRefStatus(ref: { is_banned: boolean; watch_status?: string | null }): ChatRefStatus {
  if (ref.is_banned) return 'banned';
  if (ref.watch_status === 'watched') return 'watched';
  if (ref.watch_status === 'cleared') return 'cleared';
  return 'clean';
}

export function userTitle(user: { user_id: number; first_name?: string | null; last_name?: string | null }): string {
  const name = [user.first_name, user.last_name].filter(Boolean).join(' ');
  return name || `id ${user.user_id}`;
}

export function usernameLabel(username: string | null | undefined): string {
  return username ? `@${username}` : 'без username';
}

/** Текст красного счётчика в навигации; null — счётчик не показывается */
export function badgeCount(n: number | null | undefined): string | null {
  if (!n || n <= 0) return null;
  return n > 99 ? '99+' : String(n);
}

export function moreLabel(total: number, shown: number): string | null {
  const rest = total - shown;
  return rest > 0 ? `и ещё ${rest}` : null;
}

/** Слить страницу очереди: первая страница заменяет список, следующие — добавляются. */
export function mergeQueuePage<T>(previous: T[], page: number, items: T[]): T[] {
  return page === 1 ? items : [...previous, ...items];
}

/**
 * Показывать ли «Показать ещё». Пустая страница означает конец списка, даже
 * если total успел вырасти; иначе кнопка бесконечно тянет пустые страницы.
 */
export function queueHasMore(loaded: number, total: number, lastPageItems: number): boolean {
  return lastPageItems > 0 && loaded < total;
}

