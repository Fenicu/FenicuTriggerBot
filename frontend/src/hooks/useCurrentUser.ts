import { useEffect, useState } from 'react';
import { usersApi } from '../api/client';
import { loadCurrentUser } from '../lib/currentUserCache';
import type { CurrentUser } from '../types';

export function useCurrentUser(): CurrentUser | null {
  const [user, setUser] = useState<CurrentUser | null>(null);

  useEffect(() => {
    let cancelled = false;
    loadCurrentUser(() => usersApi.getMe())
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
