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
      setError('Enter a valid email address for AWS SNS alerts.');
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
        setError('AWS SNS alert endpoint is not enabled on this backend build yet.');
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
        <Bell className="h-4 w-4 text-slate-700" />
        <h2 className="text-sm font-bold text-slate-900">Delay &amp; Risk Alerts (AWS SNS)</h2>
      </div>

      {subscription ? (
        <div className="rounded-xl border border-emerald-200 bg-emerald-50 p-3.5 space-y-1.5">
          <div className="flex items-center gap-1.5 text-xs font-bold text-emerald-900">
            <CheckCircle2 className="h-4 w-4 text-emerald-600" />
            {subscription.status} · {subscription.threshold}
          </div>
          <p className="text-xs text-emerald-800">
            Destination: <span className="font-mono">{subscription.destination}</span>
          </p>
          <p className="text-[11px] text-emerald-700">{subscription.notice}</p>
        </div>
      ) : (
        <form onSubmit={handleSubmit} className="space-y-2.5">
          {error && <p className="text-xs text-red-600">{error}</p>}
          <input
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="passenger@example.com"
            aria-label="Alert email destination"
            className="w-full px-3 py-2 text-xs rounded-lg border border-slate-300 focus:outline-none focus:ring-2 focus:ring-slate-900/15"
          />
          <div className="flex items-center gap-2">
            <select
              value={threshold}
              onChange={(e) => setThreshold(e.target.value as 'AT_RISK' | 'HIGH_RISK')}
              aria-label="Alert risk threshold"
              className="flex-1 px-2.5 py-2 text-xs rounded-lg border border-slate-300 bg-white focus:outline-none"
            >
              <option value="AT_RISK">Notify at AT_RISK or worse</option>
              <option value="HIGH_RISK">Notify only at HIGH_RISK</option>
            </select>
            <button
              type="submit"
              disabled={isSubmitting}
              className="px-3 py-2 rounded-lg bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold inline-flex items-center gap-1.5 disabled:opacity-60 cursor-pointer"
            >
              {isSubmitting && <Loader2 className="h-3 w-3 animate-spin" />}
              Subscribe
            </button>
          </div>
          <p className="text-[11px] text-slate-500">
            Alert delivery depends on upstream update availability and SNS subscription confirmation.
          </p>
        </form>
      )}
    </section>
  );
}
