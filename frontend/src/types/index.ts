export interface Pagination {
  page: number;
  limit: number;
  total: number;
  total_pages: number;
}

export interface PaginatedResponse<T> {
  items: T[];
  pagination: Pagination;
}

export interface User {
  id: number;
  username?: string;
  first_name?: string;
  last_name?: string;
  language_code?: string;
  is_premium?: boolean;
  photo_id?: string;
  is_bot: boolean;
  is_bot_moderator: boolean;
  is_trusted: boolean;
  can_edit_watch_rules?: boolean;
  is_gban: boolean;
  created_at: string;
}

export interface CurrentUser extends User {
  is_bot_admin: boolean;
}

export interface Chat {
  id: number;
  title?: string;
  username?: string;
  type?: string;
  description?: string;
  invite_link?: string;
  photo_id?: string;
  admins_only_add: boolean;
  language_code: string;
  warn_limit: number;
  warn_punishment: string;
  warn_duration: number;
  is_trusted: boolean;
  is_active: boolean;
  timezone: string;
  module_triggers: boolean;
  module_moderation: boolean;
  captcha_enabled: boolean;
  captcha_type: string;
  captcha_timeout: number;
  gban_enabled: boolean;
  welcome_enabled: boolean;
  tags_enabled: boolean;
  created_at: string;
  is_banned: boolean;
  ban_reason?: string;
  /** null — не под наблюдением, 'cleared' — модератор снял наблюдение. */
  watch_status?: 'watched' | 'cleared' | null;
  watch_reason?: string;
  watched_at?: string | null;
  triggers_count: number;
  users_count: number;
}

export interface UserChat {
  chat: Chat;
  is_active: boolean;
  is_admin: boolean;
  created_at: string;
  updated_at: string;
}

export interface ChatUser {
  user: User;
  is_active: boolean;
  is_admin: boolean;
  created_at: string;
  updated_at: string;
}

export interface UpdateUserRoleRequest {
  is_trusted?: boolean;
  is_bot_moderator?: boolean;
  can_edit_watch_rules?: boolean;
}

export interface BanChatRequest {
  reason: string;
}

export interface SendMessageRequest {
  text: string;
}

export interface Trigger {
  id: number;
  chat_id: number;
  key_phrase: string;
  content: Record<string, unknown>;
  match_type: string;
  is_case_sensitive: boolean;
  access_level: string;
  usage_count: number;
  created_by: number | null;
  moderation_status: 'pending' | 'safe' | 'flagged';
  moderation_reason: string | null;
  moderation_category: string | null;
  moderation_confidence: number | null;
  is_template: boolean;
  rich: boolean;
  is_deleted: boolean;
  deleted_at: string | null;
  chat_title: string | null;
  preview_url: string | null;
  created_at: string;
  updated_at: string;
}

export interface TriggerCreatePayload {
  chat_id: number;
  key_phrase: string;
  content: Record<string, unknown>;
  match_type?: string;
  is_case_sensitive?: boolean;
  access_level?: string;
  is_template?: boolean;
  rich?: boolean;
}

export type TriggerUpdatePayload = Partial<Omit<TriggerCreatePayload, 'chat_id'>>;

export interface TriggerListResponse {
  items: Trigger[];
  total: number;
}

// Чаты, где конкретный пользователь создавал триггеры (карточка пользователя)
export interface TriggerAuthorChat {
  chat_id: number;
  chat_title: string | null;
  trigger_count: number;
  last_created_at: string;
}

export interface TriggerAuthorChatsResponse {
  items: TriggerAuthorChat[];
}

export interface TriggerQueueStatus {
  is_processing: boolean;
}

export interface TriggerStatsResponse {
  safe: number;
  pending: number;
  flagged: number;
  deleted: number;
  banned_chat: number;
}

export interface ModerationHistoryItem {
  id: number;
  trigger_id: number;
  step: string;
  details: Record<string, unknown> | null;
  actor_id: number | null;
  created_at: string;
}

export interface ModerationHistoryResponse {
  items: ModerationHistoryItem[];
  current_step: string;
}

export interface DailyActivity {
  date: string;
  count: number;
}

export interface StatsResponse {
  total_users: number;
  total_chats: number;
  active_chats_24h: number;
  total_triggers: number;
  new_users_last_30_days: DailyActivity[];
  new_chats_last_30_days: DailyActivity[];
  message_activity: DailyActivity[];
  trigger_usage_activity: DailyActivity[];
}

export type CaptchaSessionKind = 'chat' | 'join_request';

export interface CaptchaResponse {
  ok: boolean;
  status?: 'pending' | 'no_session' | 'expired';
  session_id?: number;
  chat_id?: number;
  kind?: CaptchaSessionKind;
}

export interface AutodeleteTypeConfig {
  enabled: boolean;
  delay: number;
}

export interface AutodeleteSettingsMap {
  captcha_timeout?: AutodeleteTypeConfig;
  captcha_success?: AutodeleteTypeConfig;
  moderation?: AutodeleteTypeConfig;
  gban?: AutodeleteTypeConfig;
  welcome?: AutodeleteTypeConfig;
  service_join?: AutodeleteTypeConfig;
  service_leave?: AutodeleteTypeConfig;
}

export interface ChatFullSettings {
  // General
  language_code: string;
  timezone: string;

  // Captcha
  captcha_enabled: boolean;
  captcha_type: string;
  captcha_timeout: number;
  captcha_max_attempts: number;
  captcha_ban_duration: number;

  // Moderation
  module_moderation: boolean;
  warn_limit: number;
  warn_punishment: string;
  warn_duration: number;

  // Triggers
  module_triggers: boolean;
  admins_only_add: boolean;

  // Tags
  tags_enabled: boolean;
  tags_preset: string;
  tags_custom: Record<string, string> | null;
  tags_thresholds: number[] | null;
  tags_weight_reactions: number;
  tags_weight_replies: number;
  tags_weight_messages: number;
  tags_daily_message_limit: number;
  tags_daily_reaction_limit: number;

  // Welcome
  welcome_enabled: boolean;
  welcome_message: WelcomeMessage | null;

  // Autodelete
  autodelete_settings: AutodeleteSettingsMap | null;

  // Gban
  gban_enabled: boolean;

  // Trust
  is_trusted: boolean;

  // Section locks
  settings_locked_sections: string[] | null;
  is_creator: boolean;
}

export interface AuditLogEntry {
  id: number;
  chat_id: number;
  user_id: number;
  section: string;
  changes: Array<{ field: string; old: unknown; new: unknown }>;
  created_at: string;
}

export type UpdateChatSettings = Partial<ChatFullSettings>;

export interface WelcomeButton {
  text: string;
  url: string;
}

export interface WelcomeMessage {
  text?: string;
  caption?: string;
  photo?: Array<{ file_id: string }>;
  video?: { file_id: string };
  animation?: { file_id: string };
  reply_markup?: {
    inline_keyboard: WelcomeButton[][];
  };
  is_template?: boolean;
  rich?: boolean;
}

export interface WelcomeMediaResponse {
  file_id: string;
  file_type: 'photo' | 'video' | 'animation';
}

declare global {
  interface Window {
    Telegram?: {
      WebApp?: {
        initData?: string;
        initDataUnsafe?: {
          start_param?: string;
        };
        close?: () => void;
        HapticFeedback?: {
          impactOccurred?: (style: 'light' | 'medium' | 'heavy' | 'rigid' | 'soft') => void;
          notificationOccurred?: (type: 'error' | 'success' | 'warning') => void;
          selectionChanged?: () => void;
        };
      };
    };
  }
}

// ============ Наблюдение ============

export type WatchQueueFilter = 'pending' | 'watched' | 'cleared';

export interface WatchSummary {
  pending: number;
  watched: number;
  cleared: number;
  offenders: number;
  suspicious_users: number;
  can_edit_rules: boolean;
}

export interface WatchQueueItem {
  chat_id: number;
  title?: string | null;
  username?: string | null;
  photo_id?: string | null;
  watch_status?: string | null;
  watch_reason?: string | null;
  watched_at?: string | null;
  watched_by?: string | null;
  cleared_by?: string | null;
  cleared_at?: string | null;
  triggers_total: number;
  triggers_new: number;
  triggers_pending: number;
}

export interface WatchChatRef {
  chat_id: number;
  title?: string | null;
  photo_id?: string | null;
  watch_status?: string | null;
  is_banned: boolean;
  triggers: number;
  is_member: boolean;
}

export interface WatchOffender {
  user_id: number;
  first_name?: string | null;
  last_name?: string | null;
  username?: string | null;
  banned_chats: WatchChatRef[];
  active_chats: WatchChatRef[];
  watchable_chats: number;
}

export interface WatchSuspiciousUser {
  user_id: number;
  first_name?: string | null;
  last_name?: string | null;
  username?: string | null;
  pattern?: string | null;
  chats: WatchChatRef[];
  chats_total: number;
}

export interface WatchPattern {
  id: number;
  pattern: string;
  is_enabled: boolean;
  created_by?: number | null;
  created_at: string;
  matched_users: number;
}

export interface WatchPatternList {
  items: WatchPattern[];
  can_edit: boolean;
}

export interface WatchPatternPreview {
  matched_users: number;
  samples: { user_id: number; name: string; username?: string | null }[];
  new_chats: number;
}

export interface WatchDryRunItem {
  chat_id: number;
  title?: string | null;
  triggers: number;
  reason: string;
}

export interface WatchDryRun {
  items: WatchDryRunItem[];
  total: number;
}

export interface WatchBackfillProgress {
  status: 'idle' | 'running' | 'completed' | 'failed' | 'interrupted';
  total: number;
  processed: number;
  watched: number;
  started_by?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
}
