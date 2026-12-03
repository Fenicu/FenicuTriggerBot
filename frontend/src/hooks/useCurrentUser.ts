import { useEffect, useState } from 'react';
import { usersApi } from '../api/client';
import type { CurrentUser } from '../types';

// Роли текущего пользователя запрашиваются один раз за сессию вебаппа
let cached: Promise<CurrentUser> | null = null;

function loadCurrentUser(): Promise<CurrentUser> {
  if (!cached) {
    cached = usersApi.getMe().catch((e) => {
      cached = null;
      throw e;
    });
  }
  return cached;
}

export function useCurrentUser(): CurrentUser | null {
  const [user, setUser] = useState<CurrentUser | null>(null);

  useEffect(() => {
    let cancelled = false;
    loadCurrentUser()
      .then((u) => {
        if (!cancelled) setUser(u);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  return user;
}
