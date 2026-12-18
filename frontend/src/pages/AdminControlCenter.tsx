import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  CloudFog,
  CloudRain,
  KeyRound,
  Loader2,
  Lock,
  RefreshCw,
  Send,
  Sun,
  Wind,
} from 'lucide-react';
import {
  ApiClientError,
  apiClient,
  clearStoredAdminKey,
  getStoredAdminKey,
  hasAdminAccessConfigured,
  setStoredAdminKey,
} from '../api/client';
import { fetchLiveCorridorWeather } from '../api/weatherApi';
import { AddTrainModal } from '../components/admin/AddTrainModal';
import { AdminFleetMap } from '../components/admin/AdminFleetMap';
import { SelectedTrainInspector } from '../components/admin/SelectedTrainInspector';
import type {
  AdminFleetResponse,
  AdminWeatherUpdateRequest,
  FleetTrainCreateRequest,
  PaceStatus,
  RiskBand,
  ScenarioInput,
  ScenarioPresetId,
} from '../types/api';
import { formatLocalTime, formatSignedMinutes } from '../utils/timeFormat';

interface AdminControlCenterProps {
  searchQuery: string;
  isAddTrainOpen: boolean;
  onCloseAddTrain: () => void;
  onThreatCountChange: (count: number) => void;
  onBroadcastToApp: (
    scenario: ScenarioInput,
    fleet?: AdminFleetResponse,
    applyToPassenger?: boolean
  ) => Promise<void>;
  onAdminAuthChange: () => void;
  onExitAdmin: () => void;
  focusThreatenedSignal: number;
}

const WEATHER_BUTTONS: Array<{
  id: ScenarioPresetId;
  label: string;
  delay: number;
  factor: number;
  summary: string;
  visibilityKm: number;
  tempC: number;
  icon: typeof Sun;
}> = [
  {
    id: 'clear',
    label: 'Clear',
    delay: 0,
    factor: 1.0,
    summary: 'Clear Sky · 26°C · 10.0 km vis',
    visibilityKm: 10.0,
    tempC: 26,
    icon: Sun,
  },
  {
    id: 'moderate_delay',
    label: 'Light Rain',
    delay: 20,
    factor: 1.1,
    summary: 'Light Rain · 21°C · 4.2 km vis',
    visibilityKm: 4.2,
    tempC: 21,
    icon: CloudRain,
  },
  {
    id: 'winter_fog',
    label: 'Winter Fog',
    delay: 35,
    factor: 1.25,
    summary: 'Winter Fog · 16°C · 1.4 km vis',
    visibilityKm: 1.4,
    tempC: 16,
    icon: CloudFog,
  },
  {
    id: 'severe_fog',
    label: 'Severe Fog',
    delay: 35,
    factor: 1.5,
    summary: 'Dense Fog · 14°C · 0.6 km vis',
    visibilityKm: 0.6,
    tempC: 14,
    icon: Wind,
  },
];

const PACE_PILL: Record<PaceStatus, { label: string; cls: string }> = {
  FAST: { label: 'FAST', cls: 'bg-emerald-100 text-emerald-800' },
  NORMAL: { label: 'NORMAL', cls: 'bg-emerald-100 text-emerald-800' },
  SLOW: { label: 'SLOW', cls: 'bg-amber-100 text-amber-900' },
  FOG_CRAWL: { label: 'FOG CRAWL', cls: 'bg-red-100 text-red-800' },
};

const RISK_PILL: Record<RiskBand, { label: string; cls: string }> = {
  SAFE: { label: 'ON TIME / SAFE', cls: 'bg-emerald-100 text-emerald-800' },
  AT_RISK: { label: 'AT RISK', cls: 'bg-amber-100 text-amber-900' },
  HIGH_RISK: { label: 'HIGH RISK', cls: 'bg-red-100 text-red-800' },
  DEPARTED: { label: 'DEPARTED', cls: 'bg-slate-200 text-slate-700' },
};

export function AdminControlCenter({
  searchQuery,
  isAddTrainOpen,
  onCloseAddTrain,
  onThreatCountChange,
  onBroadcastToApp,
  onAdminAuthChange,
  onExitAdmin,
  focusThreatenedSignal,
}: AdminControlCenterProps) {
  const [fleet, setFleet] = useState<AdminFleetResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Admin Key prompt gating state
  const [needsAdminKey, setNeedsAdminKey] = useState<boolean>(() => !hasAdminAccessConfigured());
  const [adminKeyInput, setAdminKeyInput] = useState('');
  const [authError, setAuthError] = useState<string | null>(null);

  const [selectedTrainId, setSelectedTrainId] = useState<string | null>(null);
  const [onlyThreatened, setOnlyThreatened] = useState(false);

  // Weather & Corridor Broadcast form state
  const hasInitializedFormRef = useRef(false);
  const [presetId, setPresetId] = useState<ScenarioPresetId>('severe_fog');
  const [delayMinutes, setDelayMinutes] = useState(35);
  const [customSummary, setCustomSummary] = useState<string | undefined>(undefined);
  const [customVisibility, setCustomVisibility] = useState<number | undefined>(undefined);
  const [customTemp, setCustomTemp] = useState<number | undefined>(undefined);
  const [simulateStale, setSimulateStale] = useState(false);
  const [applyToPassengerView, setApplyToPassengerView] = useState(false);

  const [isSyncingWeather, setIsSyncingWeather] = useState(false);
  const [isBroadcasting, setIsBroadcasting] = useState(false);
  const [broadcastBanner, setBroadcastBanner] = useState<string | null>(null);

  const handleAuthFailure = useCallback(
    (err: unknown): boolean => {
      if (err instanceof ApiClientError && (err.status === 401 || err.status === 403)) {
        clearStoredAdminKey();
        onAdminAuthChange();
        setNeedsAdminKey(true);
        setAuthError(
          err.status === 401
            ? `Authentication required (401): ${err.message}`
            : `Access denied (403): ${err.message}`
        );
        return true;
      }
      return false;
    },
    [onAdminAuthChange]
  );

  const loadFleet = useCallback(
    async (silent = false) => {
      if (!hasAdminAccessConfigured()) {
        setNeedsAdminKey(true);
        setIsLoading(false);
        return;
      }
      if (!silent) {
        setIsLoading(true);
      }
      setError(null);
      try {
        const data = await apiClient.getAdminFleet();
        setNeedsAdminKey(false);
        setAuthError(null);
        setFleet(data);
        if (!hasInitializedFormRef.current) {
          setPresetId(data.weather.preset_id);
          setDelayMinutes(data.weather.initial_delay_minutes);
          setSimulateStale(data.weather.simulate_stale);
          hasInitializedFormRef.current = true;
        }
        onThreatCountChange(data.summary.threatened_connections_count);
      } catch (err) {
        if (!handleAuthFailure(err)) {
          setError(err instanceof Error ? err.message : 'Failed to load fleet telemetry.');
        }
      } finally {
        if (!silent) {
          setIsLoading(false);
        }
      }
    },
    [handleAuthFailure, onThreatCountChange]
  );

  useEffect(() => {
    void loadFleet(false);
  }, [loadFleet]);

  // Periodic refresh every 20s, paused while the browser tab is hidden
  useEffect(() => {
    if (needsAdminKey) return;
    const intervalId = window.setInterval(() => {
      if (!document.hidden) {
        void loadFleet(true);
      }
    }, 20_000);
    const onVisibilityChange = () => {
      if (!document.hidden) {
        void loadFleet(true);
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      window.clearInterval(intervalId);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [loadFleet, needsAdminKey]);

  const handleSubmitAdminKey = async (e: FormEvent) => {
    e.preventDefault();
    const clean = adminKeyInput.trim();
    if (!clean) {
      setAuthError('Enter your Admin API Key to unlock the Operations Control Center.');
      return;
    }
    setStoredAdminKey(clean);
    onAdminAuthChange();
    setAuthError(null);
    setAdminKeyInput('');
    await loadFleet(false);
  };

  const handleLockAdmin = () => {
    clearStoredAdminKey();
    hasInitializedFormRef.current = false;
    onAdminAuthChange();
    setFleet(null);
    setNeedsAdminKey(true);
    setAuthError(null);
  };

  useEffect(() => {
    if (focusThreatenedSignal > 0) {
      setOnlyThreatened((v) => !v);
    }
  }, [focusThreatenedSignal]);

  const filteredTrains = useMemo(() => {
    if (!fleet) return [];
    const q = searchQuery.trim().toLowerCase();
    return fleet.trains.filter((t) => {
      if (onlyThreatened && t.risk_band !== 'AT_RISK' && t.risk_band !== 'HIGH_RISK') {
        return false;
      }
      if (!q) return true;
      return (
        t.train_id.toLowerCase().includes(q) ||
        t.train_name.toLowerCase().includes(q) ||
        t.origin_station.toLowerCase().includes(q) ||
        t.destination_station.toLowerCase().includes(q) ||
        t.next_station_name.toLowerCase().includes(q)
      );
    });
  }, [fleet, searchQuery, onlyThreatened]);

  const selectedTrain = useMemo(
    () => fleet?.trains.find((t) => t.train_id === selectedTrainId) ?? null,
    [fleet, selectedTrainId]
  );

  const handleSelectWeatherButton = (btn: (typeof WEATHER_BUTTONS)[number]) => {
    setPresetId(btn.id);
    setDelayMinutes(btn.delay);
    setCustomSummary(btn.summary);
    setCustomVisibility(btn.visibilityKm);
    setCustomTemp(btn.tempC);
    setBroadcastBanner(null);
  };

  const handleSyncLiveWeather = async () => {
    setIsSyncingWeather(true);
    setError(null);
    setBroadcastBanner(null);
    try {
      // Sample midpoint (Kanpur / Central North India fog belt or selected train position)
      const targetLat = selectedTrain?.current_lat ?? 26.4499;
      const targetLng = selectedTrain?.current_lng ?? 80.3319;
      const report = await fetchLiveCorridorWeather(targetLat, targetLng);
      setPresetId(report.recommendedPreset);
      setDelayMinutes(report.recommendedDelayMinutes);
      setCustomSummary(report.summary);
      setCustomVisibility(Number((report.visibilityMeters / 1000).toFixed(1)));
      setCustomTemp(Math.round(report.temperatureC));
      setBroadcastBanner(`Synced live Open-Meteo weather: ${report.summary}. Click Broadcast to apply.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to sync Open-Meteo weather.');
    } finally {
      setIsSyncingWeather(false);
    }
  };

  const activePresetMeta = WEATHER_BUTTONS.find((b) => b.id === presetId);
  const isCustomSlider = activePresetMeta ? delayMinutes !== activePresetMeta.delay : false;

  const handleBroadcastWeather = async () => {
    setIsBroadcasting(true);
    setError(null);
    setBroadcastBanner(null);
    const meta = WEATHER_BUTTONS.find((b) => b.id === presetId);
    const summaryText = isCustomSlider
      ? `${meta?.label ?? 'Custom'} (+${delayMinutes}m override) · ${(customVisibility ?? meta?.visibilityKm ?? 1.4).toFixed(1)} km vis`
      : customSummary;
    const payload: AdminWeatherUpdateRequest = {
      preset_id: presetId,
      initial_delay_minutes: delayMinutes,
      disruption_factor: meta?.factor ?? 1.25,
      simulate_stale: simulateStale,
      weather_summary: summaryText,
      visibility_km: customVisibility,
      temperature_c: customTemp,
    };
    try {
      const updated = await apiClient.updateAdminWeather(payload);
      setFleet(updated);
      onThreatCountChange(updated.summary.threatened_connections_count);
      await onBroadcastToApp(
        {
          mode: 'SIMULATED',
          preset_id: updated.weather.preset_id,
          initial_delay_minutes: updated.weather.initial_delay_minutes,
          disruption_factor: updated.weather.disruption_factor,
          simulate_stale: updated.weather.simulate_stale,
        },
        updated,
        applyToPassengerView
      );
      setBroadcastBanner(
        applyToPassengerView
          ? `Weather broadcasted (${updated.weather.weather_summary}, +${updated.weather.initial_delay_minutes}m). Fleet & active Passenger trip updated.`
          : `Corridor weather updated (${updated.weather.weather_summary}, +${updated.weather.initial_delay_minutes}m). Admin fleet recalculated.`
      );
    } catch (err) {
      if (!handleAuthFailure(err)) {
        setError(err instanceof Error ? err.message : 'Failed to broadcast weather update.');
      }
    } finally {
      setIsBroadcasting(false);
    }
  };

  const handleAddTrain = async (payload: FleetTrainCreateRequest) => {
    try {
      const updated = await apiClient.addCustomFleetTrain(payload);
      setFleet(updated);
      onThreatCountChange(updated.summary.threatened_connections_count);
      setSelectedTrainId(payload.train_id.toUpperCase());
      setBroadcastBanner(`Added ${payload.train_id.toUpperCase()} to the live simulation fleet.`);
    } catch (err) {
      handleAuthFailure(err);
      throw err;
    }
  };

  const handleDeleteCustomTrain = async (trainId: string) => {
    try {
      const updated = await apiClient.deleteCustomFleetTrain(trainId);
      setFleet(updated);
      onThreatCountChange(updated.summary.threatened_connections_count);
      if (selectedTrainId === trainId) setSelectedTrainId(null);
    } catch (err) {
      if (!handleAuthFailure(err)) {
        setError(err instanceof Error ? err.message : 'Failed to delete custom train.');
      }
    }
  };

  if (needsAdminKey) {
    return (
      <div className="max-w-md mx-auto px-4 py-14">
        <div className="bg-white rounded-2xl border border-slate-200 shadow-sm p-6 space-y-4">
          <div className="flex items-center gap-3">
            <div className="h-10 w-10 rounded-xl bg-amber-100 text-amber-700 flex items-center justify-center shrink-0">
              <KeyRound className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-base font-bold text-slate-900">Admin Access Required</h1>
              <p className="text-xs text-slate-500">
                Enter your <code className="font-mono text-slate-700">X-Admin-Key</code> credential
                for this browser session.
              </p>
            </div>
          </div>

          {authError && (
            <div
              role="alert"
              className="rounded-xl border border-red-200 bg-red-50 px-3.5 py-2.5 text-xs text-red-900 flex items-start gap-2"
            >
              <AlertCircle className="h-4 w-4 text-red-600 shrink-0 mt-0.5" />
              <span>{authError}</span>
            </div>
          )}

          <form onSubmit={(e) => void handleSubmitAdminKey(e)} className="space-y-3">
            <div>
              <label
                htmlFor="adminKeyInput"
                className="block text-xs font-medium text-slate-700 mb-1"
              >
                Admin API Key
              </label>
              <input
                id="adminKeyInput"
                type="password"
                value={adminKeyInput}
                onChange={(e) => setAdminKeyInput(e.target.value)}
                placeholder="Enter X-Admin-Key..."
                autoFocus
                className="w-full px-3 py-2 text-xs rounded-xl border border-slate-300 focus:outline-none focus:ring-2 focus:ring-amber-500/30"
              />
            </div>

            <div className="flex items-center justify-between gap-2 pt-1">
              <button
                type="button"
                onClick={onExitAdmin}
                className="px-3.5 py-2 rounded-xl border border-slate-200 text-xs font-semibold text-slate-600 hover:bg-slate-50 cursor-pointer"
              >
                Return to Passenger
              </button>
              <button
                type="submit"
                className="px-4 py-2 rounded-xl bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold cursor-pointer"
              >
                Unlock Admin Control
              </button>
            </div>
          </form>
        </div>
      </div>
    );
  }

  if (isLoading && !fleet) {
    return (
      <div className="max-w-7xl mx-auto px-4 sm:px-6 py-6 space-y-5 animate-pulse">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="h-24 rounded-2xl bg-slate-200" />
          <div className="h-24 rounded-2xl bg-slate-200" />
          <div className="h-24 rounded-2xl bg-slate-200" />
          <div className="h-24 rounded-2xl bg-slate-200" />
        </div>
        <div className="h-[460px] rounded-2xl bg-slate-200" />
      </div>
    );
  }

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 py-5 space-y-5">
      {getStoredAdminKey() && (
        <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-4 py-2 text-xs text-slate-600">
          <span>
            Simulated Fleet Mode · Auto-refresh active every 20s (paused when tab is hidden)
          </span>
          <button
            type="button"
            onClick={handleLockAdmin}
            className="inline-flex items-center gap-1.5 font-semibold text-slate-700 hover:text-slate-900 cursor-pointer"
          >
            <Lock className="h-3.5 w-3.5" />
            Clear Admin Key
          </button>
        </div>
      )}
      {error && (
        <div
          role="alert"
          className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 flex items-center justify-between gap-3 text-xs text-red-900"
        >
          <span className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 text-red-600 shrink-0" />
            {error}
          </span>
          <button
            type="button"
            onClick={() => void loadFleet()}
            className="px-2.5 py-1 rounded bg-red-700 text-white font-semibold cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      {broadcastBanner && (
        <div
          role="status"
          className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 flex items-center gap-2 text-xs font-medium text-emerald-950"
        >
          <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
          <span>{broadcastBanner}</span>
        </div>
      )}

      {/* Top 4 KPI Cards matching Reference Image 1 */}
      {fleet && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs flex items-start justify-between">
            <div>
              <div className="text-xs font-medium text-slate-500">Active Trains Tracked</div>
              <div className="text-xl font-extrabold text-slate-900 mt-1 tabular-nums">
                {fleet.summary.total_trains} {fleet.summary.total_trains === 1 ? 'Train' : 'Trains'}
              </div>
            </div>
            <Activity className="h-4 w-4 text-emerald-600 mt-0.5" />
          </div>

          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs flex items-start justify-between">
            <div>
              <div className="text-xs font-medium text-slate-500">
                Corridor Weather (Open-Meteo)
              </div>
              <div className="text-sm sm:text-base font-extrabold text-slate-900 mt-1.5">
                {fleet.weather.weather_summary}
              </div>
            </div>
            <CloudFog className="h-4 w-4 text-slate-500 mt-0.5 shrink-0" />
          </div>

          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs flex items-start justify-between">
            <div>
              <div className="text-xs font-medium text-slate-500">Moving Slow (Fog Crawl)</div>
              <div className="text-xl font-extrabold text-amber-600 mt-1 tabular-nums">
                {fleet.summary.moving_slow_count}{' '}
                {fleet.summary.moving_slow_count === 1 ? 'Train' : 'Trains'}
              </div>
            </div>
            <AlertTriangle className="h-4 w-4 text-amber-500 mt-0.5" />
          </div>

          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs flex items-start justify-between">
            <div>
              <div className="text-xs font-medium text-slate-500">Connections Threatened</div>
              <div className="text-lg sm:text-xl font-extrabold text-red-600 mt-1 tabular-nums">
                {fleet.summary.threatened_connections_count} AT RISK / HIGH RISK
              </div>
            </div>
            <AlertCircle className="h-4 w-4 text-red-500 mt-0.5" />
          </div>
        </div>
      )}

      {/* Main 65/35 Split View */}
      {fleet && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* Left 8 cols: Live Multi-Train Fleet Map */}
          <div className="lg:col-span-8">
            <AdminFleetMap
              trains={filteredTrains}
              weather={fleet.weather}
              selectedTrainId={selectedTrainId}
              onSelectTrain={setSelectedTrainId}
            />
          </div>

          {/* Right 4 cols: Selected Train Inspector OR Weather & Corridor Broadcast */}
          <div className="lg:col-span-4">
            {selectedTrain ? (
              <SelectedTrainInspector
                train={selectedTrain}
                weather={fleet.weather}
                onClose={() => setSelectedTrainId(null)}
                onDeleteCustomTrain={handleDeleteCustomTrain}
              />
            ) : (
              <aside className="bg-white rounded-2xl border border-slate-200 shadow-xs p-5 space-y-5">
                <h2 className="text-base font-bold text-slate-900">
                  Weather &amp; Corridor Broadcast
                </h2>

                <button
                  type="button"
                  disabled={isSyncingWeather}
                  onClick={() => void handleSyncLiveWeather()}
                  className="w-full py-2.5 px-3 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-xs font-semibold text-slate-800 flex items-center justify-center gap-2 cursor-pointer disabled:opacity-60"
                >
                  {isSyncingWeather ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" />
                  )}
                  Sync Live Weather (Open-Meteo)
                </button>

                {/* 2x2 Weather Preset Grid matching Reference Image 1 */}
                <div className="grid grid-cols-2 gap-2.5">
                  {WEATHER_BUTTONS.map((btn) => {
                    const Icon = btn.icon;
                    const active = !isCustomSlider && presetId === btn.id;
                    return (
                      <button
                        key={btn.id}
                        type="button"
                        onClick={() => handleSelectWeatherButton(btn)}
                        className={`py-2.5 px-3 rounded-xl border text-xs font-semibold flex items-center justify-center gap-1.5 transition-all cursor-pointer ${
                          active
                            ? 'bg-amber-500 border-amber-500 text-white shadow-xs'
                            : 'bg-white border-slate-200 text-slate-700 hover:bg-slate-50'
                        }`}
                      >
                        <Icon className="h-3.5 w-3.5" />
                        {btn.label}
                      </button>
                    );
                  })}
                </div>

                {/* Corridor Delay Injection Slider */}
                <div className="space-y-2 pt-1">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-medium text-slate-700">
                      Corridor Delay Injection
                      {isCustomSlider && (
                        <span className="ml-1.5 text-[10px] font-bold px-1.5 py-0.5 rounded bg-blue-100 text-blue-800">
                          Custom
                        </span>
                      )}
                    </span>
                    <span className="text-sm font-extrabold tabular-nums text-slate-900">
                      +{delayMinutes} min
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={90}
                    step={5}
                    value={delayMinutes}
                    onChange={(e) => {
                      setDelayMinutes(Number(e.target.value));
                      setBroadcastBanner(null);
                    }}
                    aria-label="Corridor delay injection minutes"
                    className="w-full accent-blue-600 cursor-pointer"
                  />
                </div>

                <label className="flex items-center gap-2 text-xs text-slate-600 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={simulateStale}
                    onChange={(e) => setSimulateStale(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-slate-300"
                  />
                  Simulate stale telemetry (&gt;15m old)
                </label>

                <label className="flex items-center gap-2 text-xs text-slate-600 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={applyToPassengerView}
                    onChange={(e) => setApplyToPassengerView(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-slate-300"
                  />
                  Also apply weather to active Passenger view
                </label>

                <button
                  type="button"
                  disabled={isBroadcasting}
                  onClick={() => void handleBroadcastWeather()}
                  className="w-full py-3 px-4 rounded-xl bg-slate-900 hover:bg-slate-800 disabled:opacity-60 text-white text-xs font-semibold flex items-center justify-center gap-2 cursor-pointer"
                >
                  {isBroadcasting ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Send className="h-3.5 w-3.5" />
                  )}
                  {applyToPassengerView
                    ? 'Broadcast Weather to Passengers'
                    : 'Save Corridor Weather (Admin Fleet)'}
                </button>
              </aside>
            )}
          </div>
        </div>
      )}

      {/* Bottom Full-Width Live Fleet Telemetry Table matching Reference Image 1 */}
      {fleet && (
        <section className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden">
          <div className="px-5 py-3.5 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-bold text-slate-900">Live Fleet Telemetry Table</h2>
              {onlyThreatened && (
                <button
                  type="button"
                  onClick={() => setOnlyThreatened(false)}
                  className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-red-100 text-red-800 hover:bg-red-200 cursor-pointer"
                >
                  Showing Threatened Only ×
                </button>
              )}
            </div>
            <span className="text-xs text-slate-500">
              Click any row to open Selected Train Inspector
            </span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/70 text-slate-500">
                  <th className="py-2.5 px-4 font-semibold">Train</th>
                  <th className="py-2.5 px-4 font-semibold">Route</th>
                  <th className="py-2.5 px-4 font-semibold">Next Stop</th>
                  <th className="py-2.5 px-4 font-semibold">Speed (km/h)</th>
                  <th className="py-2.5 px-4 font-semibold">Pace Badge</th>
                  <th className="py-2.5 px-4 font-semibold">Delay</th>
                  <th className="py-2.5 px-4 font-semibold">ETA Window</th>
                  <th className="py-2.5 px-4 font-semibold text-right">Risk Band</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                {filteredTrains.map((tr) => {
                  const pace = PACE_PILL[tr.pace_status];
                  const risk = RISK_PILL[tr.risk_band];
                  const isSelected = tr.train_id === selectedTrainId;
                  return (
                    <tr
                      key={tr.train_id}
                      onClick={() => setSelectedTrainId(tr.train_id)}
                      className={`cursor-pointer transition-colors ${
                        isSelected ? 'bg-amber-50/70' : 'hover:bg-slate-50'
                      }`}
                    >
                      <td className="py-3 px-4">
                        <span className="font-bold text-slate-900 mr-1.5">{tr.train_id}</span>
                        <span className="text-slate-600">{tr.train_name}</span>
                      </td>
                      <td className="py-3 px-4 font-medium text-slate-700">{tr.route_label}</td>
                      <td className="py-3 px-4 text-slate-700">
                        {tr.next_station_name} ({tr.next_station_code})
                      </td>
                      <td className="py-3 px-4 font-semibold text-slate-900">{tr.speed_kmh} km/h</td>
                      <td className="py-3 px-4">
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${pace.cls}`}>
                          {pace.label}
                        </span>
                      </td>
                      <td className="py-3 px-4 font-semibold text-slate-800">
                        {formatSignedMinutes(tr.delay_minutes_p50)}
                      </td>
                      <td className="py-3 px-4 text-slate-700">
                        {formatLocalTime(tr.eta_p10)} – {formatLocalTime(tr.eta_p90)}
                      </td>
                      <td className="py-3 px-4 text-right">
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${risk.cls}`}>
                          {risk.label}
                        </span>
                      </td>
                    </tr>
                  );
                })}
                {filteredTrains.length === 0 && (
                  <tr>
                    <td colSpan={8} className="py-6 text-center text-slate-500">
                      No trains match your search filter.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <AddTrainModal
        isOpen={isAddTrainOpen}
        onClose={onCloseAddTrain}
        onAddTrain={handleAddTrain}
      />
    </div>
  );
}
