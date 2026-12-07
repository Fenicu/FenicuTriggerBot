// FastAPI отдаёт detail строкой или массивом ошибок валидации. Массив нельзя
// рендерить как React-ребёнка и нельзя показать в toast, поэтому приводим его
// к одной строке в одном месте.
export const DEFAULT_ERROR_MESSAGE = 'Не удалось выполнить запрос. Попробуйте ещё раз.';

const firstMessage = (item: unknown): string | null => {
  if (typeof item === 'string' && item.trim()) return item;
  if (item && typeof item === 'object' && 'msg' in item) {
    const msg = (item as { msg?: unknown }).msg;
    if (typeof msg === 'string' && msg.trim()) return msg;
  }
  return null;
};

export function errorDetail(detail: unknown, fallback: string = DEFAULT_ERROR_MESSAGE): string {
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    for (const item of detail) {
      const message = firstMessage(item);
      if (message) return message;
    }
  }
  const message = firstMessage(detail);
  return message ?? fallback;
}
