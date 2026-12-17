import { useState, type FormEvent } from 'react';
import { CloudCog, Search, TrainFront, User } from 'lucide-react';
import { apiClient } from '../../api/client';

interface NavbarProps {
  roleMode: 'passenger' | 'admin';
  onChangeRole: (mode: 'passenger' | 'admin') => void;
  onLookupJourney: (journeyId: string) => void;
  onGoHome: () => void;
  showHomeLink?: boolean;
}

export function Navbar({
  roleMode,
  onChangeRole,
  onLookupJourney,
  onGoHome,
  showHomeLink = false,
}: NavbarProps) {
  const [lookupId, setLookupId] = useState('');

  const handleLookup = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = lookupId.trim();
    if (!trimmed) return;
    onLookupJourney(trimmed);
    setLookupId('');
  };

  return (
    <header className="border-b border-slate-200 bg-white sticky top-0 z-30">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 py-3 flex flex-wrap items-center justify-between gap-3">
        <button
          type="button"
          onClick={onGoHome}
          className="flex items-center gap-3 text-left group focus:outline-none cursor-pointer"
        >
          <div className="h-9 w-9 rounded-xl bg-slate-900 text-white flex items-center justify-center group-hover:bg-slate-800 transition-colors">
            <TrainFront className="h-5 w-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-lg font-bold tracking-tight text-slate-900">RailETA</span>
              <span className="text-[11px] font-medium px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200">
                {apiClient.isMockMode ? 'Simulated Demo' : 'Live AWS'}
              </span>
            </div>
            <p className="text-xs text-slate-500">Simple Train Delay &amp; Connection Checker</p>
          </div>
        </button>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* Passenger vs Admin Mode Switcher */}
          <div
            role="group"
            aria-label="View mode"
            className="inline-flex rounded-lg border border-slate-200 bg-slate-100 p-0.5"
          >
            <button
              type="button"
              onClick={() => onChangeRole('passenger')}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-semibold rounded-md transition-colors cursor-pointer ${
                roleMode === 'passenger'
                  ? 'bg-white text-slate-900 shadow-xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <User className="h-3.5 w-3.5" />
              Passenger
            </button>
            <button
              type="button"
              onClick={() => onChangeRole('admin')}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-semibold rounded-md transition-colors cursor-pointer ${
                roleMode === 'admin'
                  ? 'bg-amber-500 text-white shadow-xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              <CloudCog className="h-3.5 w-3.5" />
              Admin Weather
            </button>
          </div>

          {roleMode === 'passenger' && (
            <form onSubmit={handleLookup} className="flex items-center gap-1.5">
              <div className="relative">
                <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={lookupId}
                  onChange={(e) => setLookupId(e.target.value)}
                  placeholder="Saved Trip ID (jr_abc123)"
                  aria-label="Load saved trip by ID"
                  className="w-40 sm:w-48 pl-8 pr-2.5 py-1.5 text-xs rounded-lg border border-slate-200 bg-slate-50 focus:bg-white focus:outline-none focus:ring-2 focus:ring-slate-900/15"
                />
              </div>
              <button
                type="submit"
                className="px-2.5 py-1.5 text-xs font-medium rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 border border-slate-200 transition-colors cursor-pointer"
              >
                Open Trip
              </button>
            </form>
          )}

          {showHomeLink && roleMode === 'passenger' && (
            <button
              type="button"
              onClick={onGoHome}
              className="px-3 py-1.5 text-xs font-semibold rounded-lg bg-slate-900 text-white hover:bg-slate-800 transition-colors cursor-pointer"
            >
              Check Another Train
            </button>
          )}
        </div>
      </div>
    </header>
  );
}
