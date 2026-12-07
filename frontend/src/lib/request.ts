// Фоновый опрос значка не должен показывать тост при недоступном API и не
// должен работать во время скрытой вкладки.
export const shouldPollSummary = (hidden: boolean): boolean => !hidden;

export const isSilentRequest = (config?: { silent?: boolean }): boolean => Boolean(config?.silent);
