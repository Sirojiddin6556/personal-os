'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { apiRequest } from '@/lib/api-client';

interface EnglishProgress {
  xp?: number;
  rank?: string | null;
  streak?: number;
  best_streak?: number;
  days_completed?: number;
  words_total?: number;
  words_learned?: number;
  words_due?: number;
  week?: number;
  percent?: number;
  end_date?: string | null;
  level?: string | null;
  week_title?: string | null;
  topic?: string | null;
  study_day?: boolean;
  today_completed?: boolean;
  questions_answered?: number;
  questions_total?: number;
}

interface EnglishStatus {
  status: 'connected' | 'disconnected' | 'error';
  base_url?: string | null;
  progress?: EnglishProgress | null;
  last_synced_at?: string | null;
  sync_error?: string | null;
}

const inputCls =
  'w-full text-xs px-3 py-2.5 bg-surface-muted border border-border rounded-xl text-text-primary focus:outline-none focus:ring-1 focus:ring-primary';
const btnCls =
  'px-4 py-2 rounded-xl bg-primary hover:bg-primary/90 text-white text-xs font-semibold disabled:opacity-50 transition-colors';

function Stat({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="p-3 rounded-xl bg-surface-muted border border-border">
      <div className="text-[11px] text-text-muted">{label}</div>
      <div className="text-sm font-bold text-text-primary mt-0.5">{value}</div>
    </div>
  );
}

/**
 * Telegram English tutor (apps/english-bot). Personal OS pulls the bot's progress
 * every 10 minutes: completed study days tick the "🇬🇧 English" habit and the
 * morning digest gets a line about the course. The API token is stored encrypted.
 */
export function EnglishBotCard() {
  const [state, setState] = useState<EnglishStatus>({ status: 'disconnected' });
  const [baseUrl, setBaseUrl] = useState('http://english_bot:8085');
  const [token, setToken] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    apiRequest<EnglishStatus>('GET', '/integrations/english/status')
      .then(setState)
      .catch(() => {});
  }, []);

  useEffect(load, [load]);

  const run = async (fn: () => Promise<EnglishStatus | void>) => {
    setBusy(true);
    setError(null);
    try {
      const res = await fn();
      if (res) setState(res);
      else load();
    } catch (err: any) {
      setError(err?.message || 'Не удалось выполнить действие');
    } finally {
      setBusy(false);
    }
  };

  const connect = (e: React.FormEvent) => {
    e.preventDefault();
    run(() =>
      apiRequest<EnglishStatus, { base_url: string; token: string }>('POST', '/integrations/english/connect', {
        body: { base_url: baseUrl.trim(), token: token.trim() },
      })
    ).then(() => setToken(''));
  };

  const sync = () => run(() => apiRequest<EnglishStatus>('POST', '/integrations/english/sync'));

  const disconnect = () => {
    if (!confirm('Отключить бота английского? Привычка и её история останутся.')) return;
    run(async () => {
      await apiRequest<void>('DELETE', '/integrations/english');
      setState({ status: 'disconnected' });
    });
  };

  const connected = state.status === 'connected';
  const p = state.progress || {};

  return (
    <div className="p-6 rounded-2xl bg-surface border border-border space-y-4 shadow-xs">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div className="flex items-center gap-3.5">
          <div className="w-12 h-12 rounded-xl bg-red-500/10 border border-red-500/20 flex items-center justify-center shrink-0 text-2xl">
            🇬🇧
          </div>
          <div>
            <h3 className="text-base font-bold text-text-primary flex items-center gap-2 flex-wrap">
              <span>Английский — Telegram-репетитор</span>
              <span
                className={`text-[11px] font-semibold px-2 py-0.5 rounded-full ${
                  connected ? 'bg-status-success/15 text-status-success' : 'bg-text-muted/15 text-text-muted'
                }`}
              >
                {connected ? 'Подключен' : 'Не подключен'}
              </span>
            </h3>
            <p className="text-xs text-text-muted mt-0.5">
              Закрытые учебные дни отмечают привычку «🇬🇧 English», прогресс курса попадает в утреннюю сводку.
            </p>
          </div>
        </div>
        {connected && (
          <div className="flex items-center gap-2 self-start sm:self-auto">
            <button onClick={sync} disabled={busy} className={btnCls}>
              {busy ? 'Обновление...' : 'Обновить'}
            </button>
            <button
              onClick={disconnect}
              disabled={busy}
              className="px-3 py-1.5 rounded-xl border border-status-error/20 bg-status-error/5 hover:bg-status-error/10 text-xs font-semibold text-status-error transition-colors"
            >
              Отключить
            </button>
          </div>
        )}
      </div>

      {connected && (
        <div className="pt-4 border-t border-border space-y-3">
          {p.week ? (
            <p className="text-xs text-text-secondary">
              Неделя <b>{p.week}</b>/55{p.level ? ` · ${p.level}` : ''}
              {p.week_title ? ` · ${p.week_title}` : ''}
              {p.topic ? (
                <>
                  {' '}
                  — сегодня: <b>{p.topic}</b>
                </>
              ) : null}
            </p>
          ) : (
            <p className="text-xs text-text-secondary">Курс ещё не начался — старт 7 декабря 2026.</p>
          )}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            <Stat label="Серия" value={`${p.streak ?? 0} 🔥 (рекорд ${p.best_streak ?? 0})`} />
            <Stat label="Опыт" value={`${p.xp ?? 0} XP`} />
            <Stat label="Слова" value={`${p.words_total ?? 0} · выучено ${p.words_learned ?? 0}`} />
            <Stat label="Курс пройден" value={`${p.percent ?? 0}%`} />
          </div>
          {p.study_day && (
            <p className="text-xs text-text-secondary">
              Сегодня: вопросы {p.questions_answered ?? 0}/{p.questions_total ?? 0}
              {p.today_completed ? ' · ✅ день закрыт' : ''}
              {p.words_due ? ` · слов к повторению: ${p.words_due}` : ''}
            </p>
          )}
          <p className="text-[11px] text-text-muted">
            Бот: {state.base_url}
            {state.last_synced_at ? ` · обновлено ${new Date(state.last_synced_at).toLocaleString('ru-RU')}` : ''}
          </p>
          {state.sync_error && <p className="text-xs text-status-error font-medium">⚠️ {state.sync_error}</p>}
        </div>
      )}

      {!connected && (
        <form onSubmit={connect} className="pt-4 border-t border-border space-y-3">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-text-primary">Адрес API бота</label>
              <input className={inputCls} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} required />
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-text-primary">API-токен</label>
              <input
                type="password"
                className={`${inputCls} font-mono`}
                placeholder="ENGLISH_BOT_API_TOKEN из .env"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                required
              />
            </div>
          </div>
          <button type="submit" disabled={busy || !token.trim() || !baseUrl.trim()} className={btnCls}>
            {busy ? 'Проверка...' : 'Подключить'}
          </button>
          <p className="text-[11px] text-text-muted">
            💡 Бот запускается вместе с Personal OS: <code className="px-1 py-0.5 rounded bg-surface-muted border border-border font-mono">docker compose --profile english up -d</code>.
            Перед подключением отправьте боту /start в Telegram.
          </p>
        </form>
      )}

      {error && <p className="text-xs text-status-error font-medium">⚠️ {error}</p>}
    </div>
  );
}
