import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { resetCurrentUserCache } from '../lib/currentUserCache';

// ============ Types ============

export type ToastType = 'success' | 'error' | 'warning' | 'info';

export interface Toast {
  id: string;
  message: string;
  type: ToastType;
  duration?: number;
}

export interface ConfirmModal {
  isOpen: boolean;
  title: string;
  message: string;
  confirmText?: string;
  cancelText?: string;
  variant?: 'danger' | 'warning' | 'default';
  onConfirm: () => void;
  onCancel: () => void;
}

export interface PromptModalState {
  isOpen: boolean;
  title: string;
  message?: string;
  placeholder?: string;
  defaultValue?: string;
  maxLength?: number;
  confirmText?: string;
  cancelText?: string;
  onConfirm: (value: string) => void;
  onCancel: () => void;
}

export interface AuthState {
  isAuthenticated: boolean;
  authType: 'webapp' | 'token' | null;
  userId: number | null;
  username: string | null;
}

export interface Stats {
  totalUsers: number;
  totalChats: number;
  activeChats: number;
  totalTriggers: number;
}

// ============ Store Interface ============

interface AppState {
  // Auth
  auth: AuthState;
  setAuth: (auth: Partial<AuthState>) => void;
  logout: () => void;

  // Stats
  stats: Stats | null;
  setStats: (stats: Stats) => void;

  // Чаты под наблюдением, ждущие решения (значок в навигации)
  watchPending: number | null;
  setWatchPending: (count: number) => void;

  // Toasts
  toasts: Toast[];
  addToast: (message: string, type?: ToastType, duration?: number) => void;
  removeToast: (id: string) => void;

  // Confirm Modal
  confirmModal: ConfirmModal;
  showConfirm: (options: {
    title: string;
    message: string;
    confirmText?: string;
    cancelText?: string;
    variant?: 'danger' | 'warning' | 'default';
    onConfirm: () => void;
    onCancel?: () => void;
  }) => void;
  hideConfirm: () => void;

  // Prompt Modal (замена window.prompt(), который в Telegram WebView не работает)
  promptModal: PromptModalState;
  showPromptModal: (options: {
    title: string;
    message?: string;
    placeholder?: string;
    defaultValue?: string;
    maxLength?: number;
    confirmText?: string;
    cancelText?: string;
    onConfirm: (value: string) => void;
    onCancel?: () => void;
  }) => void;
  hidePromptModal: () => void;

  // Loading states
  globalLoading: boolean;
  setGlobalLoading: (loading: boolean) => void;
}

// ============ Initial States ============

const initialAuthState: AuthState = {
  isAuthenticated: false,
  authType: null,
  userId: null,
  username: null,
};

const initialConfirmModal: ConfirmModal = {
  isOpen: false,
  title: '',
  message: '',
  confirmText: 'Подтвердить',
  cancelText: 'Отмена',
  variant: 'default',
  onConfirm: () => {},
  onCancel: () => {},
};

const initialPromptModal: PromptModalState = {
  isOpen: false,
  title: '',
  message: undefined,
  placeholder: undefined,
  defaultValue: undefined,
  confirmText: 'Отправить',
  cancelText: 'Отмена',
  onConfirm: () => {},
  onCancel: () => {},
};

// ============ Store ============

export const useAppStore = create<AppState>()(
  persist(
    (set, get) => ({
      // Auth
      auth: initialAuthState,
      setAuth: (auth) =>
        set((state) => ({
          auth: { ...state.auth, ...auth },
        })),
      logout: () => {
        localStorage.removeItem('auth_token');
        resetCurrentUserCache();
        set({ auth: initialAuthState });
      },

      // Stats
      stats: null,
      setStats: (stats) => set({ stats }),

      watchPending: null,
      setWatchPending: (count) => set({ watchPending: count }),

      // Toasts
      toasts: [],
      addToast: (message, type = 'info', duration = 3000) => {
        const id = `toast-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
        set((state) => ({
          toasts: [...state.toasts, { id, message, type, duration }],
        }));

        // Auto-remove after duration
        if (duration > 0) {
          setTimeout(() => {
            get().removeToast(id);
          }, duration);
        }
      },
      removeToast: (id) =>
        set((state) => ({
          toasts: state.toasts.filter((t) => t.id !== id),
        })),

      // Confirm Modal
      confirmModal: initialConfirmModal,
      showConfirm: ({ title, message, confirmText, cancelText, variant, onConfirm, onCancel }) =>
        set({
          confirmModal: {
            isOpen: true,
            title,
            message,
            confirmText: confirmText || 'Подтвердить',
            cancelText: cancelText || 'Отмена',
            variant: variant || 'default',
            onConfirm,
            onCancel: onCancel || (() => get().hideConfirm()),
          },
        }),
      hideConfirm: () =>
        set({
          confirmModal: initialConfirmModal,
        }),

      // Prompt Modal
      promptModal: initialPromptModal,
      showPromptModal: ({
        title,
        message,
        placeholder,
        defaultValue,
        maxLength,
        confirmText,
        cancelText,
        onConfirm,
        onCancel,
      }) =>
        set({
          promptModal: {
            isOpen: true,
            title,
            message,
            placeholder,
            defaultValue,
            maxLength,
            confirmText: confirmText || 'Отправить',
            cancelText: cancelText || 'Отмена',
            onConfirm,
            onCancel: onCancel || (() => get().hidePromptModal()),
          },
        }),
      hidePromptModal: () =>
        set({
          promptModal: initialPromptModal,
        }),

      // Loading
      globalLoading: false,
      setGlobalLoading: (loading) => set({ globalLoading: loading }),
    }),
    {
      name: 'trigger-app-storage',
      partialize: (state) => ({
        // Only persist auth state
        auth: state.auth,
      }),
    }
  )
);

// ============ Selectors (for better performance) ============

export const useAuth = () => useAppStore((state) => state.auth);
export const useToasts = () => useAppStore((state) => state.toasts);
export const useConfirmModal = () => useAppStore((state) => state.confirmModal);
export const usePromptModal = () => useAppStore((state) => state.promptModal);
export const useStats = () => useAppStore((state) => state.stats);
export const useWatchPending = () => useAppStore((state) => state.watchPending);

// ============ Actions (for cleaner imports) ============

export const {
  addToast,
  removeToast,
  showConfirm,
  hideConfirm,
  showPromptModal,
  hidePromptModal,
  setAuth,
  logout,
  setStats,
  setWatchPending,
  setGlobalLoading,
} = useAppStore.getState();

// Helper functions for common toast types
export const toast = {
  success: (message: string, duration?: number) => useAppStore.getState().addToast(message, 'success', duration),
  error: (message: string, duration?: number) => useAppStore.getState().addToast(message, 'error', duration ?? 5000),
  warning: (message: string, duration?: number) => useAppStore.getState().addToast(message, 'warning', duration),
  info: (message: string, duration?: number) => useAppStore.getState().addToast(message, 'info', duration),
};

// Helper function for confirm dialog (returns Promise)
export const confirm = (options: {
  title: string;
  message: string;
  confirmText?: string;
  cancelText?: string;
  variant?: 'danger' | 'warning' | 'default';
}): Promise<boolean> => {
  return new Promise((resolve) => {
    useAppStore.getState().showConfirm({
      ...options,
      onConfirm: () => {
        useAppStore.getState().hideConfirm();
        resolve(true);
      },
      onCancel: () => {
        useAppStore.getState().hideConfirm();
        resolve(false);
      },
    });
  });
};

// Helper function for prompt dialog -- замена window.prompt(), заблокированного в
// Telegram WebView (нативный диалог молча возвращает null). Возвращает Promise:
// строка при подтверждении, null при отмене.
export const prompt = (options: {
  title: string;
  message?: string;
  placeholder?: string;
  defaultValue?: string;
  maxLength?: number;
  confirmText?: string;
  cancelText?: string;
}): Promise<string | null> => {
  return new Promise((resolve) => {
    useAppStore.getState().showPromptModal({
      ...options,
      onConfirm: (value) => {
        useAppStore.getState().hidePromptModal();
        resolve(value);
      },
      onCancel: () => {
        useAppStore.getState().hidePromptModal();
        resolve(null);
      },
    });
  });
};
