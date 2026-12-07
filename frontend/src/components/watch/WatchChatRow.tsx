import React from 'react';
import { useNavigate } from 'react-router-dom';
import ChatAvatar from '../ChatAvatar';
import Badge from '../ui/Badge';
import { chatRefStatus } from '../../lib/watch';
import type { WatchChatRef } from '../../types';

const STATUS_BADGE = {
  watched: <Badge variant="orange">Под наблюдением</Badge>,
  banned: <Badge variant="red">Забанен</Badge>,
  cleared: <Badge variant="gray">Снято</Badge>,
  clean: <Badge variant="gray">Без наблюдения</Badge>,
};

const WatchChatRow: React.FC<{ chat: WatchChatRef }> = ({ chat }) => {
  const navigate = useNavigate();
  const open = () => navigate(`/chats/${chat.chat_id}`);
  const memberOnly = chat.is_member && chat.triggers === 0;

  return (
    <div
      onClick={open}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } }}
      role="button"
      tabIndex={0}
      className="flex min-w-0 items-center gap-2.5 py-2 border-t border-border first:border-t-0 cursor-pointer"
    >
      <ChatAvatar chatId={chat.chat_id} photoId={chat.photo_id} className="w-7 h-7" />
      <div className="min-w-0 flex-1">
        <div className="text-sm truncate">{chat.title || `Чат ${chat.chat_id}`}</div>
        <div className="text-hint text-xs">
          триггеров: {chat.triggers}
          {memberOnly && ' · только участник'}
        </div>
      </div>
      <div className="min-w-0 max-w-[50%] shrink-0">{STATUS_BADGE[chatRefStatus(chat)]}</div>
    </div>
  );
};

export default WatchChatRow;
