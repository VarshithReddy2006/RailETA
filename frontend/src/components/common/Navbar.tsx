import { useState, type FormEvent } from 'react';
import { Bell, Headphones, Mic, Plus, Search, TrainFront } from 'lucide-react';
import { apiClient } from '../../api/client';

interface NavbarProps {
  roleMode: 'passenger' | 'admin';
  showAdminSwitcher: boolean;
  isAdminUnlocked?: boolean;
  onChangeRole: (mode: 'passenger' | 'admin') => void;
  onLookupJourney: (journeyId: string) => void;
  onGoHome: () => void;
  showHomeLink?: boolean;
  onOpenVoice: () => void;
  isVoiceActive: boolean;
  onOpenHelpline: () => void;
  adminSearchQuery: string;
  onAdminSearchChange: (q: string) => void;
  onOpenAddTrain: () => void;
  onToggleThreatFilter: () => void;
  threatCount: number;
}

export function Navbar({
  roleMode,
  showAdminSwitcher,
  isAdminUnlocked = false,
  onChangeRole,
  onLookupJourney,
  onGoHome,
  showHomeLink = false,
  onOpenVoice,
  isVoiceActive,
  onOpenHelpline,
  adminSearchQuery,
  onAdminSearchChange,
  onOpenAddTrain,
  onToggleThreatFilter,
  threatCount,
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
    <header className="border-b border-slate-200 bg-white sm:sticky sm:top-0 z-30">
      <div className="max-w-7xl mx-auto px-3 sm:px-6 py-2 sm:py-3 flex flex-wrap items-center justify-between gap-2 sm:gap-3">
        {/* Left Brand + Provenance */}
        <button
          type="button"
          onClick={onGoHome}
          className="flex items-center gap-2 text-left group focus:outline-none cursor-pointer"
        >
          <div className="h-8 w-8 sm:h-9 sm:w-9 rounded-xl bg-slate-900 text-white flex items-center justify-center group-hover:bg-slate-800 transition-colors">
            <TrainFront className="h-4 w-4 sm:h-5 sm:w-5" />
          </div>
          <div className="flex items-center gap-1.5 sm:gap-2">
            <span className="text-base sm:text-lg font-bold tracking-tight text-slate-900">RailETA</span>
            <span className="text-[10px] sm:text-[11px] font-bold px-2 sm:px-2.5 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200 whitespace-nowrap">
              {roleMode === 'admin'
                ? 'OPEN-METEO LIVE GRID'
                : apiClient.isMockMode
                  ? 'Simulated Demo'
                  : apiClient.isLocalBackend
                    ? 'Local Backend'
                    : 'Live AWS'}
            </span>
          </div>
        </button>

        {/* Center Role Switcher — hidden unless VITE_ENABLE_ADMIN=true or an X-Admin-Key is stored */}
        {showAdminSwitcher && (
          <div
            role="group"
            aria-label="View mode"
            className="inline-flex rounded-xl border border-slate-200 bg-slate-100 p-0.5"
          >
            <button
              type="button"
              onClick={() => onChangeRole('passenger')}
              className={`px-2.5 sm:px-3.5 py-1 sm:py-1.5 text-xs font-semibold rounded-lg transition-colors cursor-pointer ${
                roleMode === 'passenger'
                  ? 'bg-white text-slate-900 shadow-xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Passenger
            </button>
            <button
              type="button"
              onClick={() => onChangeRole('admin')}
              className={`px-2.5 sm:px-3.5 py-1 sm:py-1.5 text-xs font-semibold rounded-lg transition-colors cursor-pointer ${
                roleMode === 'admin'
                  ? 'bg-amber-500 text-white shadow-xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Admin Control
            </button>
          </div>
        )}

        {/* Right Controls: Admin Search + Bell + Add New Train OR Passenger Trip Loader */}
        {roleMode === 'admin' ? (
          isAdminUnlocked ? (
            <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={adminSearchQuery}
                onChange={(e) => onAdminSearchChange(e.target.value)}
                placeholder="Search trains or routes..."
                aria-label="Search trains in fleet"
                className="w-40 sm:w-52 pl-8 pr-2.5 py-1.5 text-xs rounded-xl border border-slate-200 bg-slate-50 focus:bg-white focus:outline-none focus:ring-2 focus:ring-slate-900/15"
              />
            </div>

            <button
              type="button"
              onClick={onToggleThreatFilter}
              className="relative p-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-600 cursor-pointer"
              title={`${threatCount} connections threatened (click to filter)`}
              aria-label="Filter threatened connections"
            >
              <Bell className="h-4 w-4" />
              {threatCount > 0 && (
                <span className="absolute -top-1 -right-1 h-4 min-w-4 px-1 rounded-full bg-red-600 text-white text-[10px] font-bold flex items-center justify-center">
                  {threatCount}
                </span>
              )}
            </button>

            <button
              type="button"
              onClick={onOpenHelpline}
              className="px-3 py-1.5 text-xs font-semibold rounded-xl bg-emerald-50 text-emerald-800 border border-emerald-200 hover:bg-emerald-100 inline-flex items-center gap-1.5 cursor-pointer"
            >
              <Headphones className="h-3.5 w-3.5" />
              Helpline 139
            </button>

            <button
              type="button"
              onClick={onOpenAddTrain}
              className="px-3 py-1.5 sm:px-3.5 sm:py-2 text-xs font-semibold rounded-xl bg-slate-900 hover:bg-slate-800 text-white inline-flex items-center gap-1.5 transition-colors cursor-pointer"
            >
              <Plus className="h-3.5 w-3.5" />
              Add New Train
            </button>
            </div>
          ) : (
            <span className="text-[11px] font-semibold px-2.5 py-1 rounded-full bg-slate-100 text-slate-600 border border-slate-200">
              Admin Portal Locked
            </span>
          )
        ) : (
          <div className="flex flex-wrap items-center gap-1.5 sm:gap-2.5 w-full sm:w-auto">
            <button
              type="button"
              onClick={onOpenVoice}
              aria-pressed={isVoiceActive}
              className={`px-2.5 sm:px-3 py-1.5 text-xs font-semibold rounded-lg inline-flex items-center gap-1.5 border transition-colors cursor-pointer shrink-0 ${
                isVoiceActive
                  ? 'bg-slate-900 text-white border-slate-900'
                  : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-50'
              }`}
            >
              <Mic className="h-3.5 w-3.5" />
              <span className="sm:hidden">Voice</span>
              <span className="hidden sm:inline">Voice Assistant</span>
            </button>
            <button
              type="button"
              onClick={onOpenHelpline}
              className="px-2.5 sm:px-3 py-1.5 text-xs font-semibold rounded-lg bg-emerald-50 text-emerald-800 border border-emerald-200 hover:bg-emerald-100 inline-flex items-center gap-1.5 transition-colors cursor-pointer shrink-0"
            >
              <Headphones className="h-3.5 w-3.5" />
              <span className="sm:hidden">139</span>
              <span className="hidden sm:inline">Helpline 139</span>
            </button>
            <form onSubmit={handleLookup} className="flex items-center gap-1.5 flex-1 sm:flex-initial min-w-0">
              <div className="relative flex-1 sm:flex-initial min-w-0">
                <Search className="h-3.5 w-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  value={lookupId}
                  onChange={(e) => setLookupId(e.target.value)}
                  placeholder="Saved Trip ID (jr_...)"
                  aria-label="Load saved trip by ID"
                  className="w-full sm:w-44 pl-8 pr-2 py-1.5 text-xs rounded-lg border border-slate-200 bg-slate-50 focus:bg-white focus:outline-none focus:ring-2 focus:ring-slate-900/15"
                />
              </div>
              <button
                type="submit"
                className="px-2.5 py-1.5 text-xs font-medium rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 border border-slate-200 transition-colors cursor-pointer shrink-0"
              >
                Open Trip
              </button>
            </form>

            {showHomeLink && (
              <button
                type="button"
                onClick={onGoHome}
                className="px-2.5 sm:px-3 py-1.5 text-xs font-semibold rounded-lg bg-slate-900 text-white hover:bg-slate-800 transition-colors cursor-pointer shrink-0"
              >
                <span className="sm:hidden">New Trip</span>
                <span className="hidden sm:inline">Check Another Train</span>
              </button>
            )}
          </div>
        )}
      </div>
    </header>
  );
}
