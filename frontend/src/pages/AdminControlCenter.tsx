import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  CheckCircle2,
  CloudFog,
  Headphones,
  KeyRound,
  Loader2,
  Lock,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import {
  ApiClientError,
  apiClient,
  clearStoredAdminKey,
  getStoredAdminKey,
  hasAdminAccessConfigured,
  setStoredAdminKey,
} from '../api/client';
import { AddTrainModal } from '../components/admin/AddTrainModal';
import { AdminFleetMap } from '../components/admin/AdminFleetMap';
import { ScheduleTimeBar, type TimePreset } from '../components/admin/ScheduleTimeBar';
import { SelectedTrainInspector } from '../components/admin/SelectedTrainInspector';
import type {
  AdminFleetResponse,
  FleetTrainCreateRequest,
  FleetTrainStatus,
  HelplineTicketAdminResponse,
  HelplineTicketStatus,
  NationalFleetResponse,
  NationalFleetTrainItem,
  PaceStatus,
  RiskBand,
} from '../types/api';
import { formatSignedMinutes } from '../utils/timeFormat';

interface AdminControlCenterProps {
  searchQuery: string;
  isAddTrainOpen: boolean;
  onCloseAddTrain: () => void;
  onThreatCountChange: (count: number) => void;
  onAdminAuthChange: () => void;
  onExitAdmin: () => void;
  focusThreatenedSignal: number;
}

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
  onAdminAuthChange,
  onExitAdmin,
  focusThreatenedSignal,
}: AdminControlCenterProps) {
  const [fleet, setFleet] = useState<AdminFleetResponse | null>(null);
  const [nationalFleet, setNationalFleet] = useState<NationalFleetResponse | null>(null);
  const [debouncedSearch, setDebouncedSearch] = useState(searchQuery);
  const [timePreset, setTimePreset] = useState<TimePreset>('live');
  const [simOffsetMinutes, setSimOffsetMinutes] = useState(0);
  const [isAutoAdvancing, setIsAutoAdvancing] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Admin Key prompt gating state
  const [needsAdminKey, setNeedsAdminKey] = useState<boolean>(() => !hasAdminAccessConfigured());
  const [adminKeyInput, setAdminKeyInput] = useState('');
  const [authError, setAuthError] = useState<string | null>(null);

  const [selectedTrainId, setSelectedTrainId] = useState<string | null>(null);
  const [selectedTrainDetail, setSelectedTrainDetail] = useState<FleetTrainStatus | null>(null);
  const [onlyThreatened, setOnlyThreatened] = useState(false);

  const [isSyncingWeather, setIsSyncingWeather] = useState(false);
  const [broadcastBanner, setBroadcastBanner] = useState<string | null>(null);

  // Admin Helpline Issue Queue state (filters, pagination, operator note drafts, errors)
  const [helplineTickets, setHelplineTickets] = useState<HelplineTicketAdminResponse[]>([]);
  const [helplineTotal, setHelplineTotal] = useState(0);
  const [helplineStatusFilter, setHelplineStatusFilter] = useState<'ALL' | HelplineTicketStatus>('ALL');
  const [helplineCategoryFilter, setHelplineCategoryFilter] = useState<string>('ALL');
  const [helplineCursor, setHelplineCursor] = useState<string | null>(null);
  const [helplineCursorStack, setHelplineCursorStack] = useState<(string | null)[]>([]);
  const [helplineNextCursor, setHelplineNextCursor] = useState<string | null>(null);
  const [helplineError, setHelplineError] = useState<string | null>(null);
  const [helplineNoteDrafts, setHelplineNoteDrafts] = useState<Record<string, string>>({});
  const [updatingTicketId, setUpdatingTicketId] = useState<string | null>(null);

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

  const resolveSimTimeIso = useCallback(
    (preset: TimePreset, extraOffsetMin: number): string | undefined => {
      if (preset === 'live' && extraOffsetMin === 0) return undefined;
      const now = new Date();
      let baseMs = now.getTime();
      if (preset === '+15m') baseMs += 15 * 60_000;
      else if (preset === '+3h') baseMs += 3 * 3_600_000;
      else if (preset === '+6h') baseMs += 6 * 3_600_000;
      else if (preset === 'tomorrow_0730') {
        const istNow = new Date(now.getTime() + 330 * 60_000);
        istNow.setUTCDate(istNow.getUTCDate() + 1);
        const yyyy = istNow.getUTCFullYear();
        const mm = String(istNow.getUTCMonth() + 1).padStart(2, '0');
        const dd = String(istNow.getUTCDate()).padStart(2, '0');
        baseMs = new Date(`${yyyy}-${mm}-${dd}T07:30:00+05:30`).getTime();
      }
      return new Date(baseMs + extraOffsetMin * 60_000).toISOString();
    },
    []
  );

  useEffect(() => {
    const t = window.setTimeout(() => setDebouncedSearch(searchQuery), 250);
    return () => window.clearTimeout(t);
  }, [searchQuery]);

  // Auto-advance simulation clock (+15m every 3s) so trains visibly spawn & leave at scheduled times
  useEffect(() => {
    if (!isAutoAdvancing || needsAdminKey) return;
    const id = window.setInterval(() => {
      if (!document.hidden) {
        setSimOffsetMinutes((m) => (m + 15) % (24 * 60));
      }
    }, 3000);
    return () => window.clearInterval(id);
  }, [isAutoAdvancing, needsAdminKey]);

  const loadHelplineQueue = useCallback(async () => {
    if (!hasAdminAccessConfigured()) return;
    try {
      setHelplineError(null);
      const res = await apiClient.listAdminHelplineRequests({
        status: helplineStatusFilter === 'ALL' ? undefined : helplineStatusFilter,
        category: helplineCategoryFilter === 'ALL' ? undefined : helplineCategoryFilter,
        limit: 8,
        cursor: helplineCursor,
      });
      setHelplineTickets(res.tickets);
      setHelplineTotal(res.total_matching);
      setHelplineNextCursor(res.next_cursor ?? null);
    } catch (err) {
      if (!handleAuthFailure(err)) {
        setHelplineError(
          err instanceof Error ? err.message : 'Unable to load passenger helpline queue.'
        );
      }
    }
  }, [handleAuthFailure, helplineCategoryFilter, helplineCursor, helplineStatusFilter]);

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
        const simTimeIso = resolveSimTimeIso(timePreset, simOffsetMinutes);
        const [data, natData] = await Promise.all([
          apiClient.getAdminFleet(),
          apiClient.getNationalFleet({
            simTimeIso,
            weatherMode: 'LIVE_GRID',
            search: debouncedSearch || undefined,
            limit: 80,
          }),
        ]);
        setNeedsAdminKey(false);
        setAuthError(null);
        setFleet(data);
        setNationalFleet(natData);
        onThreatCountChange(natData.summary.threatened_connections_count);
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
    [
      debouncedSearch,
      handleAuthFailure,
      onThreatCountChange,
      resolveSimTimeIso,
      simOffsetMinutes,
      timePreset,
    ]
  );

  useEffect(() => {
    void loadHelplineQueue();
  }, [loadHelplineQueue]);

  // Fetch full stop-by-stop schedule when inspecting any train
  useEffect(() => {
    if (!selectedTrainId) {
      setSelectedTrainDetail(null);
      return;
    }
    let cancelled = false;
    const simTimeIso = resolveSimTimeIso(timePreset, simOffsetMinutes);
    void apiClient
      .getNationalTrainDetail(selectedTrainId, { simTimeIso, weatherMode: 'LIVE_GRID' })
      .then((detail) => {
        if (!cancelled) setSelectedTrainDetail(detail);
      })
      .catch(() => {
        if (!cancelled) setSelectedTrainDetail(null);
      });
    return () => {
      cancelled = true;
    };
  }, [resolveSimTimeIso, selectedTrainId, simOffsetMinutes, timePreset]);

  useEffect(() => {
    void loadFleet(false);
  }, [loadFleet]);

  // Periodic refresh every 20s, paused while the browser tab is hidden
  useEffect(() => {
    if (needsAdminKey) return;
    const intervalId = window.setInterval(() => {
      if (!document.hidden) {
        void loadFleet(true);
        void loadHelplineQueue();
      }
    }, 20_000);
    const onVisibilityChange = () => {
      if (!document.hidden) {
        void loadFleet(true);
        void loadHelplineQueue();
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      window.clearInterval(intervalId);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [loadFleet, loadHelplineQueue, needsAdminKey]);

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

  const selectedTrain = useMemo((): FleetTrainStatus | null => {
    if (!selectedTrainId) return null;
    if (selectedTrainDetail && selectedTrainDetail.train_id === selectedTrainId) {
      return selectedTrainDetail;
    }
    const nt: NationalFleetTrainItem | undefined = nationalFleet?.trains.find(
      (t) => t.train_id === selectedTrainId
    );
    if (!nt) {
      return fleet?.trains.find((t) => t.train_id === selectedTrainId) ?? null;
    }

    const nowMs = Date.now();
    const schedMs = nowMs + nt.eta_next_stop_min * 60_000;
    const p50Ms = schedMs + nt.delay_minutes_p50 * 60_000;
    const p10Ms = schedMs + Math.max(0, nt.delay_minutes_p50 - 6) * 60_000;
    const p90Ms = schedMs + (nt.delay_minutes_p50 + 14) * 60_000;
    const schedIso = new Date(schedMs).toISOString();
    const p10Iso = new Date(p10Ms).toISOString();
    const p50Iso = new Date(p50Ms).toISOString();
    const p90Iso = new Date(p90Ms).toISOString();
    const isFog = nt.geo_weather_preset === 'winter_fog' || nt.geo_weather_preset === 'severe_fog';

    return {
      train_id: nt.train_id,
      train_name: nt.train_name,
      train_type: `${nt.train_type} (${nt.days_label})`,
      origin_station: nt.origin_station,
      destination_station: nt.destination_station,
      route_label: nt.route_label,
      current_lat: nt.current_lat,
      current_lng: nt.current_lng,
      current_station_code: nt.current_station_code,
      current_station_name: nt.current_station_name,
      next_station_code: nt.next_station_code,
      next_station_name: nt.next_station_name,
      current_segment: nt.current_segment,
      progress_pct: nt.progress_pct,
      speed_kmh: nt.speed_kmh,
      scheduled_speed_kmh: nt.scheduled_speed_kmh,
      speed_delta_pct: Math.round(
        ((nt.speed_kmh - nt.scheduled_speed_kmh) / Math.max(1, nt.scheduled_speed_kmh)) * 100
      ),
      pace_status: nt.pace_status,
      delay_minutes_p50: nt.delay_minutes_p50,
      scheduled_arrival: schedIso,
      eta_p10: p10Iso,
      eta_p50: p50Iso,
      eta_p90: p90Iso,
      risk_band: nt.risk_band,
      connection_is_demo: false,
      is_in_fog_zone: isFog,
      is_custom: false,
      drivers: [
        {
          factor: 'Location Geo-Weather',
          impact_label: nt.geo_weather_summary,
          description: `Open-Meteo spatial cell at ${nt.current_segment}.`,
        },
        {
          factor: 'Headway / Congestion State',
          impact_label:
            nt.congestion_severity !== 'NONE'
              ? `${nt.congestion_severity} (${nt.headway_gap_minutes}m gap)`
              : 'CLEAR',
          description: 'Calculated from overlapping active schedule windows.',
        },
        {
          factor: 'Schedule & Check-in Offset',
          impact_label: `+${nt.delay_minutes_p50} min`,
          description: nt.has_live_checkin
            ? `Includes mobile check-in snapped to ${nt.checkin_station_code}.`
            : `Estimated ETA to ${nt.next_station_code} in ${nt.eta_next_stop_min} min.`,
        },
      ],
      sections: [
        {
          station_code: nt.current_station_code,
          station_name: nt.current_station_name,
          scheduled_arrival: new Date(nowMs).toISOString(),
          predicted_p10: new Date(nowMs).toISOString(),
          predicted_p50: new Date(nowMs + nt.delay_minutes_p50 * 60_000).toISOString(),
          predicted_p90: new Date(nowMs + (nt.delay_minutes_p50 + 8) * 60_000).toISOString(),
          dwell_minutes: 0,
          delay_minutes_p50: nt.delay_minutes_p50,
          is_disrupted: isFog,
          lat: nt.current_lat,
          lng: nt.current_lng,
          is_major_stop: true,
        },
        {
          station_code: nt.next_station_code,
          station_name: nt.next_station_name,
          scheduled_arrival: schedIso,
          predicted_p10: p10Iso,
          predicted_p50: p50Iso,
          predicted_p90: p90Iso,
          dwell_minutes: 2,
          delay_minutes_p50: nt.delay_minutes_p50,
          is_disrupted: isFog || nt.congestion_severity !== 'NONE',
          lat: nt.current_lat + 0.15,
          lng: nt.current_lng + 0.15,
          is_major_stop: true,
        },
      ],
    };
  }, [fleet, nationalFleet, selectedTrainDetail, selectedTrainId]);

  const filteredNationalTrains = useMemo(() => {
    if (!nationalFleet) return [];
    if (!onlyThreatened) return nationalFleet.trains;
    return nationalFleet.trains.filter(
      (t) => t.risk_band === 'AT_RISK' || t.risk_band === 'HIGH_RISK'
    );
  }, [nationalFleet, onlyThreatened]);

  const fogZones = useMemo(() => {
    const zones = nationalFleet?.weather_grid.zones ?? [];
    return zones.filter(
      (z) =>
        z.preset_id === 'severe_fog' || z.preset_id === 'winter_fog' || z.visibility_km <= 3.0
    );
  }, [nationalFleet]);

  const northFogCount = fogZones.filter((z) => z.lat >= 22.0).length;
  const southOtherFogCount = fogZones.length - northFogCount;

  const handleSyncLiveWeather = async () => {
    setIsSyncingWeather(true);
    setError(null);
    setBroadcastBanner(null);
    try {
      const gridRes = await apiClient.syncWeatherGrid();
      await loadFleet(true);
      setBroadcastBanner(
        `Refreshed ${gridRes.zones.length}-zone All-India Open-Meteo grid (${gridRes.source}).`
      );
    } catch (err) {
      if (!handleAuthFailure(err)) {
        setError(err instanceof Error ? err.message : 'Failed to sync Open-Meteo weather.');
      }
    } finally {
      setIsSyncingWeather(false);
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
            Admin Session Active (<code className="font-mono text-slate-700">X-Admin-Key</code>) ·
            Auto-refresh every 20s (paused when tab is hidden)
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

      {/* Schedule & Time Machine Strip */}
      {nationalFleet && (
        <ScheduleTimeBar
          weekday={nationalFleet.weekday}
          referenceTimeIso={nationalFleet.reference_time_ist}
          departingThisHour={nationalFleet.summary.departing_this_hour}
          buckets={nationalFleet.hourly_buckets}
          lifecycleEvents={nationalFleet.lifecycle_events}
          newlyDepartedCount={nationalFleet.summary.newly_departed_count}
          recentlyCompletedCount={nationalFleet.summary.recently_completed_count}
          activePreset={timePreset}
          onSelectPreset={(preset) => {
            setIsAutoAdvancing(false);
            setSimOffsetMinutes(0);
            setTimePreset(preset);
          }}
          isAutoAdvancing={isAutoAdvancing}
          onToggleAutoAdvance={() =>
            setIsAutoAdvancing((v) => {
              const next = !v;
              if (next) {
                setSimOffsetMinutes((m) => (m + 15) % (24 * 60));
              }
              return next;
            })
          }
        />
      )}

      {/* Top 4 KPI Cards */}
      {fleet && (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs flex items-start justify-between">
            <div>
              <div className="text-xs font-medium text-slate-500">Active National Fleet</div>
              <div className="text-xl font-extrabold text-slate-900 mt-1 tabular-nums">
                {nationalFleet
                  ? `${nationalFleet.summary.active_now_count.toLocaleString()} Running`
                  : `${fleet.summary.total_trains} Trains`}
              </div>
              {nationalFleet && (
                <div className="text-[11px] text-slate-500 mt-0.5 tabular-nums">
                  of {nationalFleet.summary.scheduled_today_count.toLocaleString()} today ·{' '}
                  {nationalFleet.summary.total_timetable_trains.toLocaleString()} total
                </div>
              )}
            </div>
            <Activity className="h-4 w-4 text-emerald-600 mt-0.5" />
          </div>

          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs flex items-start justify-between">
            <div>
              <div className="text-xs font-medium text-slate-500">
                All-India Fog Hubs (Open-Meteo)
              </div>
              <div className="text-xl font-extrabold text-slate-900 mt-1 tabular-nums">
                {fogZones.length} Active Hubs
              </div>
              <div className="text-[11px] text-slate-500 mt-0.5 tabular-nums">
                {northFogCount} North · {southOtherFogCount} South/Other ·{' '}
                {nationalFleet?.weather_grid.source === 'OPEN_METEO_LIVE'
                  ? 'Live Sync'
                  : 'Baseline'}
              </div>
            </div>
            <CloudFog className="h-4 w-4 text-amber-600 mt-0.5 shrink-0" />
          </div>

          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs flex items-start justify-between">
            <div>
              <div className="text-xs font-medium text-slate-500">
                Congestion &amp; Bunching Zones
              </div>
              <div className="text-xl font-extrabold text-amber-600 mt-1 tabular-nums">
                {nationalFleet
                  ? `${nationalFleet.summary.congestion_hotspots_count} Hotspots`
                  : `${fleet.summary.moving_slow_count} Slow`}
              </div>
              <div className="text-[11px] text-slate-500 mt-0.5">
                {nationalFleet?.congestion_hotspots[0]
                  ? `${nationalFleet.congestion_hotspots[0].section_key} headway ${nationalFleet.congestion_hotspots[0].min_headway_minutes}m`
                  : 'All corridors clear headway'}
              </div>
            </div>
            <AlertTriangle className="h-4 w-4 text-amber-500 mt-0.5" />
          </div>

          <div className="bg-white rounded-2xl border border-slate-200 p-4 shadow-xs flex items-start justify-between">
            <div>
              <div className="text-xs font-medium text-slate-500">AWS SNS Alert Pipeline</div>
              <div className="text-lg sm:text-xl font-extrabold text-emerald-700 mt-1">
                Live &amp; Healthy
              </div>
              <div className="text-[11px] text-slate-500 mt-0.5 tabular-nums">
                {nationalFleet?.summary.threatened_connections_count ??
                  fleet.summary.threatened_connections_count}{' '}
                at-risk connections monitored
              </div>
            </div>
            <ShieldCheck className="h-4 w-4 text-emerald-600 mt-0.5" />
          </div>
        </div>
      )}

      {/* Main 65/35 Split View */}
      {fleet && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* Left 8 cols: Live Multi-Train Fleet & Congestion Map */}
          <div className="lg:col-span-8">
            <AdminFleetMap
              trains={
                selectedTrain
                  ? [
                      ...filteredTrains.filter((t) => t.train_id !== selectedTrain.train_id),
                      selectedTrain,
                    ]
                  : filteredTrains
              }
              nationalTrains={filteredNationalTrains}
              hotspots={nationalFleet?.congestion_hotspots ?? []}
              weatherZones={nationalFleet?.weather_grid.zones ?? []}
              weatherMode="LIVE_GRID"
              activeTotalCount={nationalFleet?.summary.active_now_count}
              weather={fleet.weather}
              selectedTrainId={selectedTrainId}
              onSelectTrain={setSelectedTrainId}
            />
          </div>

          {/* Right 4 cols: Selected Train Inspector OR Clean Live Regional Fog & AWS Monitor */}
          <div className="lg:col-span-4">
            {selectedTrain ? (
              <SelectedTrainInspector
                train={selectedTrain}
                weather={fleet.weather}
                onClose={() => setSelectedTrainId(null)}
                onDeleteCustomTrain={handleDeleteCustomTrain}
              />
            ) : (
              <aside className="bg-white rounded-2xl border border-slate-200 shadow-xs p-5 space-y-4">
                <div className="flex items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-bold text-slate-900">
                      Live Regional Fog &amp; AWS Monitor
                    </h3>
                    <p className="text-[11px] text-slate-500">
                      Zero-key Open-Meteo 72h grid · North &amp; South India
                    </p>
                  </div>
                  <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">
                    AUTO-SYNCED
                  </span>
                </div>

                <button
                  type="button"
                  disabled={isSyncingWeather}
                  onClick={() => void handleSyncLiveWeather()}
                  className="w-full py-2.5 px-3 rounded-xl bg-slate-900 hover:bg-slate-800 text-white text-xs font-semibold flex items-center justify-center gap-2 cursor-pointer disabled:opacity-60"
                >
                  {isSyncingWeather ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" />
                  )}
                  Refresh Live Open-Meteo 72h Grid
                </button>

                {/* Stations Currently in Fog (North + South) */}
                <div className="space-y-2 border-t border-slate-100 pt-3">
                  <div className="flex items-center justify-between text-xs font-bold text-slate-900">
                    <span>Stations Currently in Fog (North + South)</span>
                    <span className="text-[11px] font-semibold text-amber-700">
                      {fogZones.length} zones
                    </span>
                  </div>
                  <div className="space-y-1.5 max-h-48 overflow-y-auto pr-1">
                    {fogZones.map((z) => {
                      const isDense = z.preset_id === 'severe_fog' || z.visibility_km <= 0.9;
                      return (
                        <div
                          key={z.zone_id}
                          className={`flex items-center justify-between gap-2 text-[11px] rounded-xl border px-2.5 py-1.5 ${
                            isDense
                              ? 'border-red-200 bg-red-50/70'
                              : 'border-amber-200 bg-amber-50/70'
                          }`}
                        >
                          <div className="min-w-0">
                            <span className="font-bold text-slate-900">{z.zone_name}</span>{' '}
                            <span className="text-slate-500">({z.zone_id})</span>
                            <div className="text-[10px] text-slate-500">{z.region} India</div>
                          </div>
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-bold shrink-0 tabular-nums ${
                              isDense ? 'bg-red-100 text-red-800' : 'bg-amber-100 text-amber-900'
                            }`}
                          >
                            {z.visibility_km.toFixed(1)} km · {Math.round(z.temperature_c)}°C
                          </span>
                        </div>
                      );
                    })}
                    {fogZones.length === 0 && (
                      <div className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-600">
                        All 25 corridor weather nodes reporting clear visibility.
                      </div>
                    )}
                  </div>
                </div>

                {nationalFleet && nationalFleet.congestion_hotspots.length > 0 && (
                  <div className="space-y-2 border-t border-slate-100 pt-3">
                    <div className="text-xs font-bold text-slate-900">
                      Active Congestion Hotspots
                    </div>
                    <div className="space-y-1.5">
                      {nationalFleet.congestion_hotspots.slice(0, 3).map((hs) => (
                        <div
                          key={hs.section_key}
                          className="flex items-center justify-between gap-2 text-[11px] rounded-xl border border-slate-200 bg-slate-50/70 px-2.5 py-1.5"
                        >
                          <span className="font-semibold text-slate-800">{hs.section_key}</span>
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                              hs.severity === 'SEVERE'
                                ? 'bg-red-100 text-red-800'
                                : 'bg-amber-100 text-amber-900'
                            }`}
                          >
                            {hs.severity} · {hs.min_headway_minutes}m gap
                          </span>
                          <span className="text-slate-500 tabular-nums">
                            {hs.overlapping_trains} trains
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                <div className="rounded-xl border border-emerald-200 bg-emerald-50/60 p-3 flex items-start gap-2.5">
                  <span className="h-2 w-2 rounded-full bg-emerald-600 mt-1.5 shrink-0" />
                  <div className="text-[11px] text-emerald-950">
                    <div className="font-bold">AWS Pipeline Connected</div>
                    <div className="text-emerald-800">
                      API Gateway · Lambda · DynamoDB · SNS Email Watchdog
                    </div>
                  </div>
                </div>

                {/* Zero-PII Passenger Helpline Issue Queue */}
                <div className="space-y-2.5 border-t border-slate-100 pt-3">
                  <div className="flex items-center justify-between text-xs font-bold text-slate-900">
                    <span className="inline-flex items-center gap-1.5">
                      <Headphones className="h-3.5 w-3.5 text-emerald-700" />
                      Passenger Helpline Issue Queue
                    </span>
                    <span className="text-[11px] font-semibold text-slate-500">
                      {helplineTotal} matching
                    </span>
                  </div>

                  {/* Status & Category Filters */}
                  <div className="grid grid-cols-2 gap-1.5">
                    <select
                      aria-label="Filter helpline tickets by status"
                      value={helplineStatusFilter}
                      onChange={(e) => {
                        setHelplineStatusFilter(e.target.value as 'ALL' | HelplineTicketStatus);
                        setHelplineCursor(null);
                        setHelplineCursorStack([]);
                      }}
                      className="px-2 py-1 text-[11px] rounded-lg border border-slate-200 bg-white text-slate-700"
                    >
                      <option value="ALL">All Statuses</option>
                      <option value="OPEN">OPEN</option>
                      <option value="ACKNOWLEDGED">ACKNOWLEDGED</option>
                      <option value="RESOLVED">RESOLVED</option>
                    </select>
                    <select
                      aria-label="Filter helpline tickets by category"
                      value={helplineCategoryFilter}
                      onChange={(e) => {
                        setHelplineCategoryFilter(e.target.value);
                        setHelplineCursor(null);
                        setHelplineCursorStack([]);
                      }}
                      className="px-2 py-1 text-[11px] rounded-lg border border-slate-200 bg-white text-slate-700"
                    >
                      <option value="ALL">All Categories</option>
                      <option value="MISSED_CONNECTION_TDR">Missed Connection / TDR</option>
                      <option value="FOG_DELAY_ASSISTANCE">Fog Delay Assistance</option>
                      <option value="GENERAL_SUPPORT">General Support</option>
                    </select>
                  </div>

                  {helplineError && (
                    <div
                      role="alert"
                      className="rounded-lg border border-red-200 bg-red-50 px-2.5 py-1.5 text-[11px] text-red-800"
                    >
                      {helplineError}
                    </div>
                  )}

                  {helplineTickets.length === 0 ? (
                    <div className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[11px] text-slate-500">
                      No helpline issue tickets match the current filter.
                    </div>
                  ) : (
                    <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                      {helplineTickets.map((tk) => {
                        const ageMin = Math.max(
                          0,
                          Math.round((Date.now() - new Date(tk.created_at).getTime()) / 60_000)
                        );
                        const ageLabel =
                          ageMin < 60
                            ? `${ageMin}m ago`
                            : ageMin < 1440
                              ? `${Math.floor(ageMin / 60)}h ago`
                              : `${Math.floor(ageMin / 1440)}d ago`;
                        const draftNote =
                          helplineNoteDrafts[tk.ticket_id] ?? tk.operator_note ?? '';
                        const isBusy = updatingTicketId === tk.ticket_id;

                        const submitTicketUpdate = (
                          nextStatus: HelplineTicketStatus,
                          fallbackNote: string
                        ) => {
                          setHelplineError(null);
                          setUpdatingTicketId(tk.ticket_id);
                          const finalNote = draftNote.trim() || fallbackNote;
                          void apiClient
                            .updateAdminHelplineRequest(tk.ticket_id, {
                              status: nextStatus,
                              operator_note: finalNote,
                            })
                            .then(() => loadHelplineQueue())
                            .catch((err) => {
                              if (!handleAuthFailure(err)) {
                                setHelplineError(
                                  err instanceof Error
                                    ? err.message
                                    : `Failed to update ticket ${tk.ticket_id}.`
                                );
                              }
                            })
                            .finally(() => setUpdatingTicketId(null));
                        };

                        return (
                          <div
                            key={tk.ticket_id}
                            className="rounded-xl border border-slate-200 bg-slate-50/70 p-2.5 space-y-1.5 text-[11px]"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-bold text-slate-900">
                                {tk.ticket_id} · {tk.train_id || 'General'}
                              </span>
                              <div className="flex items-center gap-1.5">
                                <span className="text-[10px] text-slate-500">{ageLabel}</span>
                                <span
                                  className={`px-2 py-0.5 rounded-full text-[9px] font-bold ${
                                    tk.status === 'RESOLVED'
                                      ? 'bg-emerald-100 text-emerald-800'
                                      : tk.status === 'ACKNOWLEDGED'
                                        ? 'bg-amber-100 text-amber-900'
                                        : 'bg-red-100 text-red-800'
                                  }`}
                                >
                                  {tk.status}
                                </span>
                              </div>
                            </div>
                            <div className="text-slate-600">
                              {tk.category.replace(/_/g, ' ')}
                              {tk.station_code ? ` · ${tk.station_code}` : ''} · {tk.dispatch_mode}
                            </div>
                            {tk.notes && <div className="text-slate-600 italic">{tk.notes}</div>}
                            {tk.operator_note && (
                              <div className="rounded-lg bg-amber-50 border border-amber-200 px-2 py-1 text-[10px] text-amber-950">
                                <strong>Operator Note:</strong> {tk.operator_note}
                              </div>
                            )}
                            {tk.status !== 'RESOLVED' && (
                              <div className="space-y-1.5 pt-1">
                                <input
                                  type="text"
                                  value={draftNote}
                                  maxLength={400}
                                  onChange={(e) =>
                                    setHelplineNoteDrafts((prev) => ({
                                      ...prev,
                                      [tk.ticket_id]: e.target.value,
                                    }))
                                  }
                                  placeholder="Operator guidance note (visible to ticket holder)..."
                                  className="w-full px-2 py-1 text-[10px] rounded-lg border border-slate-200 bg-white"
                                />
                                <div className="flex items-center gap-1.5">
                                  {tk.status === 'OPEN' && (
                                    <button
                                      type="button"
                                      disabled={isBusy}
                                      onClick={() =>
                                        submitTicketUpdate(
                                          'ACKNOWLEDGED',
                                          'Operator reviewing delay & 139/14646 guidance.'
                                        )
                                      }
                                      className="px-2 py-0.5 rounded bg-amber-500 hover:bg-amber-600 disabled:opacity-50 text-white text-[10px] font-bold cursor-pointer"
                                    >
                                      Acknowledge
                                    </button>
                                  )}
                                  <button
                                    type="button"
                                    disabled={isBusy}
                                    onClick={() =>
                                      submitTicketUpdate(
                                        'RESOLVED',
                                        'Assisted via official 139/14646 guidance and IRCTC TDR rules.'
                                      )
                                    }
                                    className="px-2 py-0.5 rounded bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white text-[10px] font-bold cursor-pointer"
                                  >
                                    Mark Resolved
                                  </button>
                                </div>
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {(helplineCursorStack.length > 0 || helplineNextCursor) && (
                    <div className="flex items-center justify-between pt-1 text-[10px]">
                      <button
                        type="button"
                        disabled={helplineCursorStack.length === 0}
                        onClick={() => {
                          const prevStack = [...helplineCursorStack];
                          const prevCursor = prevStack.pop() ?? null;
                          setHelplineCursorStack(prevStack);
                          setHelplineCursor(prevCursor);
                        }}
                        className="px-2 py-1 rounded border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-40 font-semibold cursor-pointer"
                      >
                        Prev
                      </button>
                      <span className="text-slate-500">Page {helplineCursorStack.length + 1}</span>
                      <button
                        type="button"
                        disabled={!helplineNextCursor}
                        onClick={() => {
                          if (!helplineNextCursor) return;
                          setHelplineCursorStack((s) => [...s, helplineCursor]);
                          setHelplineCursor(helplineNextCursor);
                        }}
                        className="px-2 py-1 rounded border border-slate-200 bg-white hover:bg-slate-50 disabled:opacity-40 font-semibold cursor-pointer"
                      >
                        Next
                      </button>
                    </div>
                  )}
                </div>
              </aside>
            )}
          </div>
        </div>
      )}

      {/* Bottom Full-Width Live Schedule & Telemetry Table */}
      {fleet && (
        <section className="bg-white rounded-2xl border border-slate-200 shadow-xs overflow-hidden">
          <div className="px-5 py-3.5 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <h2 className="text-sm font-bold text-slate-900">
                Live Schedule &amp; Telemetry Table
              </h2>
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
              Showing {filteredNationalTrains.length} prioritized active trains · Click corridor rows to inspect
            </span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/70 text-slate-500">
                  <th className="py-2.5 px-2.5 sm:px-3 font-semibold">Train</th>
                  <th className="py-2.5 px-2.5 sm:px-3 font-semibold">Next Stop</th>
                  <th className="py-2.5 px-2.5 sm:px-3 font-semibold">Geo-Weather</th>
                  <th className="py-2.5 px-2.5 sm:px-3 font-semibold">Speed</th>
                  <th className="py-2.5 px-2.5 sm:px-3 font-semibold">Headway</th>
                  <th className="py-2.5 px-2.5 sm:px-3 font-semibold">Delay / Next</th>
                  <th className="py-2.5 px-2.5 sm:px-3 font-semibold text-right">Risk Band</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 tabular-nums">
                {filteredNationalTrains.slice(0, 40).map((tr) => {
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
                      <td className="py-2.5 px-2.5 sm:px-3">
                        <div className="font-bold text-slate-900 flex items-center gap-1.5 flex-wrap">
                          <span>{tr.train_id}</span>
                          {tr.is_newly_departed && (
                            <span className="px-1.5 py-0.5 rounded-full bg-emerald-100 text-emerald-800 text-[9px] font-extrabold">
                              NEW DEPARTURE
                            </span>
                          )}
                          {tr.is_custom && (
                            <span className="px-1.5 py-0.5 rounded-full bg-blue-100 text-blue-800 text-[9px] font-extrabold">
                              CUSTOM
                            </span>
                          )}
                          <span className="font-medium text-slate-600">{tr.train_name}</span>
                        </div>
                        <div className="text-[11px] text-slate-500">
                          {tr.route_label} · <span className="font-medium text-slate-600">{tr.days_label}</span>
                          {tr.has_live_checkin && (
                            <span className="ml-1.5 text-blue-600 font-semibold">
                              · GPS Check-in ({tr.checkin_station_code})
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="py-2.5 px-2.5 sm:px-3 text-slate-700">
                        {tr.next_station_name} ({tr.next_station_code})
                      </td>
                      <td className="py-2.5 px-2.5 sm:px-3 text-slate-700 max-w-[180px]">
                        {tr.geo_weather_summary}
                      </td>
                      <td className="py-2.5 px-2.5 sm:px-3 whitespace-nowrap">
                        <span className="font-semibold text-slate-900 mr-1.5">
                          {tr.speed_kmh} km/h
                        </span>
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${pace.cls}`}>
                          {pace.label}
                        </span>
                      </td>
                      <td className="py-2.5 px-2.5 sm:px-3 whitespace-nowrap">
                        {tr.congestion_severity !== 'NONE' ? (
                          <span
                            className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                              tr.congestion_severity === 'SEVERE'
                                ? 'bg-red-100 text-red-800'
                                : 'bg-amber-100 text-amber-900'
                            }`}
                          >
                            BUNCHED {tr.headway_gap_minutes}m
                          </span>
                        ) : (
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800">
                            CLEAR
                          </span>
                        )}
                      </td>
                      <td className="py-2.5 px-2.5 sm:px-3 font-semibold text-slate-800 whitespace-nowrap">
                        {formatSignedMinutes(tr.delay_minutes_p50)} · {tr.eta_next_stop_min}m
                      </td>
                      <td className="py-2.5 px-2.5 sm:px-3 text-right whitespace-nowrap">
                        <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${risk.cls}`}>
                          {risk.label}
                        </span>
                      </td>
                    </tr>
                  );
                })}
                {filteredNationalTrains.length === 0 && (
                  <tr>
                    <td colSpan={7} className="py-6 text-center text-slate-500">
                      No active trains match your filter for this hour.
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
