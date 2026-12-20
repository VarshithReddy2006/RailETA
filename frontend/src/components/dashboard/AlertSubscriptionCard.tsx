import { useState, type FormEvent } from 'react';
import { Bell, CheckCircle2, Loader2 } from 'lucide-react';
import { ApiClientError } from '../../api/client';
import type { AlertSubscriptionRequest, AlertSubscriptionResponse } from '../../types/api';

interface AlertSubscriptionCardProps {
  onSubscribe: (payload: AlertSubscriptionRequest) => Promise<AlertSubscriptionResponse>;
}

export function AlertSubscriptionCard({ onSubscribe }: AlertSubscriptionCardProps) {
  const [email, setEmail] = useState('');
  const [threshold, setThreshold] = useState<'AT_RISK' | 'HIGH_RISK'>('AT_RISK');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [subscription, setSubscription] = useState<AlertSubscriptionResponse | null>(null);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const trimmed = email.trim();
    if (!trimmed || !trimmed.includes('@')) {
      setError('Enter a valid email address to receive alerts.');
      return;
    }
    setIsSubmitting(true);
    try {
      const res = await onSubscribe({
        destination: trimmed,
        channel: 'EMAIL',
        threshold,
      });
      setSubscription(res);
    } catch (err) {
      if (err instanceof ApiClientError && err.status === 404) {
        setError('Email alerts are temporarily unavailable.');
      } else {
        setError(err instanceof Error ? err.message : 'Failed to subscribe to alerts.');
      }
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <section className="bg-white rounded-2xl border border-slate-200 p-5 shadow-xs space-y-3">
      <div className="flex items-center gap-2">
        <Bell className="h-4 w-4 text-blue-700" />
        <h2 className="text-sm font-bold text-slate-900">Get Delay Alerts</h2>
      </div>

      {subscription ? (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3.5 space-y-1">
          <div className="flex items-center gap-1.5 text-xs font-bold text-emerald-900">
            <CheckCircle2 className="h-4 w-4 text-emerald-600" />
            Alert subscribed for {subscription.destination}
          </div>
          <p className="text-[11px] text-emerald-800">
            We will email you if your arrival risk increases.
          </p>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-2.5">
          {error && <p className="text-xs text-red-600">{error}</p>}
          <div className="flex items-center gap-2">
            <input
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="passenger@example.com"
              aria-label="Alert email destination"
              className="flex-1 min-w-0 px-3 py-2 text-xs rounded-lg border border-slate-300 focus:outline-none focus:ring-2 focus:ring-blue-600/20 focus:border-blue-600"
            />
            <button
              type="submit"
              disabled={isSubmitting}
              className="px-3.5 py-2 rounded-lg bg-blue-700 hover:bg-blue-800 text-white text-xs font-semibold inline-flex items-center gap-1.5 disabled:opacity-60 cursor-pointer shrink-0"
            >
              {isSubmitting && <Loader2 className="h-3 w-3 animate-spin" />}
              Notify Me
            </button>
          </div>
          <div className="flex items-center justify-between gap-2 text-[11px] text-slate-500">
            <label htmlFor="alertThreshold" className="sr-only">
              Alert preference
            </label>
            <select
              id="alertThreshold"
              value={threshold}
              onChange={(e) => setThreshold(e.target.value as 'AT_RISK' | 'HIGH_RISK')}
              aria-label="Alert risk threshold"
              className="px-2 py-1 text-[11px] rounded-md border border-slate-200 bg-slate-50 text-slate-700 focus:outline-none"
            >
              <option value="AT_RISK">Alert if connection is tight or missed</option>
              <option value="HIGH_RISK">Alert only if connection is likely missed</option>
            </select>
          </div>
        </form>
      )}
    </section>
  );
}
