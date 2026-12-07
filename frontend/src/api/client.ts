import axios, { type InternalAxiosRequestConfig, type AxiosError } from 'axios';
import { retrieveLaunchParams } from '@telegram-apps/sdk-react';
import { resetCurrentUserCache } from '../lib/currentUserCache';
import { errorDetail } from '../lib/errors';
import { isSilentRequest } from '../lib/request';
import { toast } from '../store/store';

declare module 'axios' {
  interface AxiosRequestConfig {
    /** Не показывать глобальный тост об ошибке (фоновый опрос). */
    silent?: boolean;
  }
}
import type {
  AuditLogEntry,
  CaptchaResponse,
  Trigger,
  TriggerListResponse,
  TriggerQueueStatus,
  TriggerStatsResponse,
  TriggerCreatePayload,
  TriggerUpdatePayload,
  ModerationHistoryItem,
  ModerationHistoryResponse,
  TriggerAuthorChatsResponse,
  User,
  Chat,
  ChatUser,
  PaginatedResponse,
  StatsResponse,
  UpdateUserRoleRequest,
  BanChatRequest,
  ChatFullSettings,
  UpdateChatSettings,
  WelcomeMediaResponse,
  CurrentUser,
  WatchBackfillProgress,
  WatchDryRun,
  WatchOffender,
  WatchPattern,
  WatchPatternList,
  WatchPatternPreview,
  WatchQueueFilter,
  WatchQueueItem,
  WatchSummary,
  WatchSuspiciousUser,
} from '../types';

// ============ Axios Instance ============

const apiClient = axios.create({
  baseURL: import.meta.env.VITE_API_URL || '/api/v1',
});

// ============ Request Interceptor ============

apiClient.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  let initData = '';

  // Try to get initData from Telegram SDK
  try {
    const { initDataRaw } = retrieveLaunchParams();
    if (initDataRaw && typeof initDataRaw === 'string') {
      initData = initDataRaw;
    }
  } catch {
    // SDK not available, try window.Telegram
  }

  // Fallback to window.Telegram.WebApp
  if (!initData && window.Telegram?.WebApp?.initData) {
    initData = window.Telegram.WebApp.initData;
  }

  // Set authorization header
  if (initData) {
    config.headers.set('Authorization', `twa-init-data ${initData}`);
  } else {
    const storedToken = localStorage.getItem('auth_token');
    if (storedToken) {
      config.headers.set('Authorization', `Bearer ${storedToken}`);
    }
  }

  // Debug logging only in development
  if (import.meta.env.DEV) {
    console.log(`[API] ${config.method?.toUpperCase()} ${config.url}`);
  }

  return config;
});

// ============ Response Interceptor ============

apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError<{ detail?: unknown }>) => {
    // Отменённый/оборванный запрос (размонтирование компонента, устаревший запрос
    // при быстрой смене фильтров) — не ошибка пользователя, тост не нужен. У такого
    // запроса нет error.response, поэтому дальше он бы попал в общую ветку с
    // технической надписью "Request aborted" на экране.
    if (axios.isCancel(error) || error.code === 'ERR_CANCELED') {
      return Promise.reject(error);
    }

    // Handle 401 - redirect to login
    if (error.response?.status === 401) {
      localStorage.removeItem('auth_token');
      resetCurrentUserCache();
      if (!window.location.hash.includes('#/login') && !window.location.hash.includes('#/captcha')) {
        window.location.hash = '#/login';
      }
    }

    // Extract error message: используем detail от бэкенда, а если его нет -- понятный
    // русский текст вместо error.message (тот технический и на английском).
    // 422 detail — массив, его нельзя ни рендерить, ни класть в тост.
    const alreadyRunning = error.response?.status === 409 && error.config?.url === '/watch/backfill/run';
    const message = alreadyRunning
      ? 'Постановка на наблюдение уже идёт'
      : errorDetail(error.response?.data?.detail);

    // Don't show toast for:
    // - 401 (handled by redirect)
    // - 404 on photo endpoints (expected when no avatar)
    // - 403 on media token (не бот-админ: медиа в предпросмотре просто не показывается)
    const isPhotoRequest = error.config?.url?.endsWith('/photo');
    const isMediaTokenRequest = error.config?.url === '/media/token';
    // - 400 на живом предпросмотре шаблона: ошибка показывается под полем ввода
    const isPatternPreview = error.config?.url === '/watch/patterns/preview';
    const shouldShowToast = !isSilentRequest(error.config) &&
      error.response?.status !== 401 &&
      !(error.response?.status === 404 && isPhotoRequest) &&
      !(error.response?.status === 403 && isMediaTokenRequest) &&
      !(error.response?.status === 400 && isPatternPreview);

    if (shouldShowToast) {
      toast.error(message);
    }

    return Promise.reject(error);
  }
);

// ============ Captcha API ============

export const captchaApi = {
  check: async (initData?: string, token?: string | null) => {
    const config = {
      ...(initData ? { headers: { Authorization: `twa-init-data ${initData}` } } : {}),
      ...(token ? { params: { token } } : {}),
    };
    const response = await apiClient.get<CaptchaResponse>('/captcha/check', config);
    return response.data;
  },

  solve: async (initData?: string, token?: string | null) => {
    const config = initData ? { headers: { Authorization: `twa-init-data ${initData}` } } : {};
    const response = await apiClient.post<CaptchaResponse>('/captcha/solve', token ? { token } : {}, config);
    return response.data;
  },
};

// ============ Triggers API ============

export interface GetTriggersParams {
  page?: number;
  limit?: number;
  status?: string;
  search?: string;
  chat_id?: number;
  created_by?: number;
  sort_by?: 'created_at' | 'key_phrase' | 'usage_count';
  order?: 'asc' | 'desc';
  active_only?: boolean;
}

// Эндпоинт списка триггеров конкретного чата (list_chat_triggers) валидирует sort_by
// паттерном ^(created_at|key_phrase)$ — usage_count там даёт 422, поэтому сужаем отдельно
export type GetChatTriggersParams = Omit<GetTriggersParams, 'sort_by'> & {
  sort_by?: 'created_at' | 'key_phrase';
};

export const triggersApi = {
  getAll: async (params: GetTriggersParams) => {
    const response = await apiClient.get<TriggerListResponse>('/triggers', { params });
    return response.data;
  },

  create: async (data: TriggerCreatePayload) => {
    const response = await apiClient.post<Trigger>('/triggers', data);
    return response.data;
  },

  update: async (id: number, data: TriggerUpdatePayload) => {
    const response = await apiClient.patch<Trigger>(`/triggers/${id}`, data);
    return response.data;
  },

  getStats: async (activeOnly = true) => {
    const response = await apiClient.get<TriggerStatsResponse>('/triggers/stats', {
      params: { active_only: activeOnly },
    });
    return response.data;
  },

  getById: async (id: number) => {
    const response = await apiClient.get<Trigger>(`/triggers/${id}`);
    return response.data;
  },

  getQueueStatus: async (id: number) => {
    const response = await apiClient.get<TriggerQueueStatus>(`/triggers/${id}/queue-status`);
    return response.data;
  },

  approve: async (id: number) => {
    const response = await apiClient.post<Trigger>(`/triggers/${id}/approve`);
    return response.data;
  },

  requeue: async (id: number) => {
    const response = await apiClient.post<Trigger>(`/triggers/${id}/requeue`);
    return response.data;
  },

  delete: async (id: number) => {
    const response = await apiClient.delete<{ status: string }>(`/triggers/${id}`);
    return response.data;
  },

  startBulkRemoderate: async () => {
    const response = await apiClient.post<{ status: string; total: number }>('/triggers/bulk/remoderate-safe');
    return response.data;
  },

  getBulkRemodProgress: async () => {
    const response = await apiClient.get<{
      status: string;
      total: number;
      processed: number;
      flagged: number;
      safe: number;
    }>('/triggers/bulk/remoderate-progress');
    return response.data;
  },

  getModerationHistory: async (id: number) => {
    const response = await apiClient.get<ModerationHistoryResponse>(`/triggers/${id}/moderation-history`);
    return response.data;
  },

  // Чаты, где userId создавал триггеры (карточка пользователя)
  getAuthorChats: async (userId: number) => {
    const response = await apiClient.get<TriggerAuthorChatsResponse>(`/triggers/authors/${userId}/chats`);
    return response.data;
  },

  streamModerationHistory: (id: number, onMessage: (data: ModerationHistoryItem) => void) => {
    let authData = '';
    let authType = '';
    try {
      const { initDataRaw } = retrieveLaunchParams();
      if (initDataRaw && typeof initDataRaw === 'string') {
        authData = initDataRaw;
        authType = 'twa';
      }
    } catch {
      // Ignore JSON parse errors for initDataRaw
    }
    if (!authData && window.Telegram?.WebApp?.initData) {
      authData = window.Telegram.WebApp.initData;
      authType = 'twa';
    }
    if (!authData) {
      const storedToken = localStorage.getItem('auth_token');
      if (storedToken) {
        authData = storedToken;
        authType = 'token';
      }
    }

    const baseUrl = import.meta.env.VITE_API_URL || '/api/v1';
    const params = new URLSearchParams();
    if (authData) {
      params.set('auth', authData);
      params.set('auth_type', authType);
    }
    const url = `${baseUrl}/triggers/${id}/moderation-history/stream?${params.toString()}`;

    const eventSource = new EventSource(url);

    eventSource.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data) as ModerationHistoryItem;
        onMessage(data);
      } catch (e) {
        console.error('Failed to parse SSE message:', e);
      }
    };

    eventSource.onerror = (e) => {
      console.error('SSE error:', e);
    };

    return () => eventSource.close();
  },
};

// ============ Users API ============

export interface GetUsersParams {
  page?: number;
  limit?: number;
  query?: string;
  sort_by?: string;
  sort_order?: 'asc' | 'desc';
  is_premium?: boolean;
  is_trusted?: boolean;
  is_bot_moderator?: boolean;
  suspicious_name?: boolean;
}

export const usersApi = {
  getMe: async () => {
    const response = await apiClient.get<CurrentUser>('/users/me');
    return response.data;
  },

  getAll: async (params: GetUsersParams) => {
    const response = await apiClient.get<PaginatedResponse<User>>('/users', { params });
    return response.data;
  },

  getById: async (id: number) => {
    const response = await apiClient.get<User>(`/users/${id}`);
    return response.data;
  },

  getPhoto: async (id: number) => {
    const response = await apiClient.get(`/users/${id}/photo`, { responseType: 'blob' });
    return response.data;
  },

  updateRole: async (id: number, data: UpdateUserRoleRequest) => {
    const response = await apiClient.post<User>(`/users/${id}/role`, data);
    return response.data;
  },

  delete: async (id: number) => {
    const response = await apiClient.delete<{ status: string }>(`/users/${id}`);
    return response.data;
  },
};

// ============ Chats API ============

export interface GetChatsParams {
  page?: number;
  limit?: number;
  query?: string;
  sort_by?: string;
  sort_order?: 'asc' | 'desc';
  is_active?: boolean;
  is_trusted?: boolean;
  is_banned?: boolean;
  is_watched?: boolean;
  chat_type?: string;
}

export const chatsApi = {
  getAll: async (params: GetChatsParams) => {
    const response = await apiClient.get<PaginatedResponse<Chat>>('/chats', { params });
    return response.data;
  },

  getById: async (id: number) => {
    const response = await apiClient.get<Chat>(`/chats/${id}`);
    return response.data;
  },

  getPhoto: async (id: number) => {
    const response = await apiClient.get(`/chats/${id}/photo`, { responseType: 'blob' });
    return response.data;
  },

  getUsers: async (id: number, params?: { page?: number; limit?: number }) => {
    const response = await apiClient.get<PaginatedResponse<ChatUser>>(`/chats/${id}/users`, { params });
    return response.data;
  },

  getTriggers: async (id: number, params?: GetChatTriggersParams) => {
    const response = await apiClient.get<PaginatedResponse<Trigger>>(`/chats/${id}/triggers`, { params });
    return response.data;
  },

  ban: async (id: number, data: BanChatRequest) => {
    const response = await apiClient.post<{ status: string }>(`/chats/${id}/ban`, data);
    return response.data;
  },

  unban: async (id: number) => {
    const response = await apiClient.post<{ status: string }>(`/chats/${id}/unban`);
    return response.data;
  },

  watch: async (id: number, reason?: string) => {
    const response = await apiClient.post<Chat>(`/chats/${id}/watch`, reason ? { reason } : {});
    return response.data;
  },

  unwatch: async (id: number) => {
    const response = await apiClient.post<Chat>(`/chats/${id}/unwatch`);
    return response.data;
  },

  updateSettings: async (id: number, settings: Partial<Chat>) => {
    const response = await apiClient.post<Chat>(`/chats/${id}/settings`, settings);
    return response.data;
  },

  getFullSettings: async (id: number) => {
    const response = await apiClient.get<ChatFullSettings>(`/chats/${id}/full-settings`);
    return response.data;
  },

  updateFullSettings: async (id: number, settings: UpdateChatSettings) => {
    const response = await apiClient.patch<ChatFullSettings>(`/chats/${id}/full-settings`, settings);
    return response.data;
  },

  uploadWelcomeMedia: async (chatId: number, file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    const response = await apiClient.post<WelcomeMediaResponse>(
      `/chats/${chatId}/welcome-media`,
      formData,
      { headers: { 'Content-Type': 'multipart/form-data' } }
    );
    return response.data;
  },

  testWelcome: async (chatId: number) => {
    const response = await apiClient.post<{ status: string }>(`/chats/${chatId}/welcome-test`);
    return response.data;
  },

  getAuditLog: async (id: number, params?: { page?: number; limit?: number }) => {
    const response = await apiClient.get<PaginatedResponse<AuditLogEntry>>(`/chats/${id}/audit-log`, { params });
    return response.data;
  },
};

// ============ Watch API ============

export const watchApi = {
  getSummary: async (options?: { silent?: boolean }) => {
    const response = await apiClient.get<WatchSummary>('/watch/summary', { silent: options?.silent });
    return response.data;
  },

  getQueue: async (params: { filter: WatchQueueFilter; page?: number; limit?: number }) => {
    const response = await apiClient.get<PaginatedResponse<WatchQueueItem>>('/watch/queue', { params });
    return response.data;
  },

  getOffenders: async (params: { page?: number; limit?: number }) => {
    const response = await apiClient.get<PaginatedResponse<WatchOffender>>('/watch/offenders', { params });
    return response.data;
  },

  watchOffenderChats: async (userId: number) => {
    const response = await apiClient.post<{ watched: number[] }>(`/watch/offenders/${userId}/watch`);
    return response.data;
  },

  getSuspiciousUsers: async (params: { page?: number; limit?: number }) => {
    const response = await apiClient.get<PaginatedResponse<WatchSuspiciousUser>>('/watch/suspicious-users', { params });
    return response.data;
  },

  getPatterns: async () => {
    const response = await apiClient.get<WatchPatternList>('/watch/patterns');
    return response.data;
  },

  createPattern: async (pattern: string) => {
    const response = await apiClient.post<WatchPattern>('/watch/patterns', { pattern });
    return response.data;
  },

  updatePattern: async (id: number, data: { pattern?: string; is_enabled?: boolean }) => {
    const response = await apiClient.patch<WatchPattern>(`/watch/patterns/${id}`, data);
    return response.data;
  },

  deletePattern: async (id: number) => {
    await apiClient.delete(`/watch/patterns/${id}`);
  },

  previewPattern: async (pattern: string, signal?: AbortSignal) => {
    const response = await apiClient.post<WatchPatternPreview>('/watch/patterns/preview', { pattern }, { signal });
    return response.data;
  },

  dryRun: async (pattern?: string) => {
    const response = await apiClient.post<WatchDryRun>('/watch/backfill/dry-run', pattern ? { pattern } : {});
    return response.data;
  },

  runBackfill: async () => {
    const response = await apiClient.post<WatchBackfillProgress>('/watch/backfill/run');
    return response.data;
  },

  getBackfillProgress: async () => {
    const response = await apiClient.get<WatchBackfillProgress>('/watch/backfill/progress');
    return response.data;
  },
};

// ============ Stats API ============

export const statsApi = {
  get: async () => {
    const response = await apiClient.get<StatsResponse>('/stats');
    return response.data;
  },
};

// ============ System API ============

export const systemApi = {
  getConfig: async () => {
    const response = await apiClient.get<{ telegram_oidc_enabled: boolean }>('/system/config');
    return response.data;
  },
};

// ============ Media API ============

export const mediaApi = {
  getSticker: async (fileId: string) => {
    const response = await apiClient.get('/media/sticker', {
      params: { file_id: fileId },
      responseType: 'blob',
    });
    return response.data;
  },

  getVideo: async (fileId: string) => {
    const response = await apiClient.get('/media/video', {
      params: { file_id: fileId },
      responseType: 'blob',
    });
    return response.data;
  },

  // /media/proxy и /media/info теперь требуют авторизации — обычный <img>/<video> src
  // не умеет слать заголовок Authorization. Поэтому сначала (авторизованным запросом)
  // выпускаем короткоживущий подписанный токен на конкретный file_id, а затем строим
  // готовый URL с этим токеном в query — его уже можно подставлять напрямую в src.
  getProxyUrl: async (fileId: string): Promise<string> => {
    const response = await apiClient.get<{ token: string; expires_in: number }>('/media/token', {
      params: { file_id: fileId },
    });
    const base = import.meta.env.VITE_API_URL || '/api/v1';
    const params = new URLSearchParams({ file_id: fileId, token: response.data.token });
    return `${base}/media/proxy?${params.toString()}`;
  },
};

// ============ Legacy exports (for backwards compatibility) ============

export const checkCaptcha = captchaApi.check;
export const solveCaptcha = captchaApi.solve;
export const getTriggers = triggersApi.getAll;
export const getTriggerQueueStatus = triggersApi.getQueueStatus;
export const approveTrigger = triggersApi.approve;
export const requeueTrigger = triggersApi.requeue;
export const deleteTrigger = triggersApi.delete;

export default apiClient;
