import type { CurrentUser } from '../types';

// Роль текущего пользователя запрашивается один раз за сессию вебаппа.
// Кэш сбрасывается при выходе и на 401, иначе после смены аккаунта без
// перезагрузки страницы права остались бы от прежнего пользователя.
let cached: Promise<CurrentUser> | null = null;

export function loadCurrentUser(loader: () => Promise<CurrentUser>): Promise<CurrentUser> {
  if (!cached) {
    cached = loader().catch((error) => {
      cached = null;
      throw error;
    });
  }
  return cached;
}

export function resetCurrentUserCache(): void {
  cached = null;
}
