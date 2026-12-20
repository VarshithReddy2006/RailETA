import { useState, type FormEvent } from 'react';
import { CloudFog, LocateFixed, Loader2, Radio, SlidersHorizontal } from 'lucide-react';
import type {
  JourneyPlanResponse,
  ScenarioPresetId,
  SimulateRequest,
  TrainCheckinRequest,
  TrainCheckinResponse,
} from '../../types/api';

interface ScenarioCheckinBarProps {
  data: JourneyPlanResponse;
  onSimulate: (payload: SimulateRequest) => Promise<void>;
  onCheckin: (payload: TrainCheckinRequest) => Promise<TrainCheckinResponse>;
  isWhatIfActive?: boolean;
  onResetWhatIf?: () => void;
}

const SCENARIO_PRESETS: Array<{
  id: ScenarioPresetId;
  label: string;
  delay: number;
  factor: number;
}> = [
  { id: 'clear', label: 'Clear (0m)', delay: 0, factor: 1.0 },
  { id: 'moderate_delay', label: 'Moderate (+15m)', delay: 15, factor: 1.15 },
  { id: 'winter_fog', label: 'Winter Fog (+35m)', delay: 35, factor: 1.25 },
  { id: 'severe_fog', label: 'Severe Fog (+60m)', delay: 60, factor: 1.45 },
];

export function ScenarioCheckinBar({
  data,
  onSimulate,
  onCheckin,
  isWhatIfActive = false,
  onResetWhatIf,
}: ScenarioCheckinBarProps) {
  const [activePreset, setActivePreset] = useState<ScenarioPresetId | null>(null);
  const [isSimulating, setIsSimulating] = useState(false);

  const [stationCode, setStationCode] = useState(
    () => data.sections[0]?.station_code ?? data.origin_station
  );
  const [reportedDelay, setReportedDelay] = useState('15');
  const [isCheckingIn, setIsCheckingIn] = useState(false);
  const [gpsStatus, setGpsStatus] = useState<string | null>(null);
  const [checkinResult, setCheckinResult] = useState<TrainCheckinResponse | null>(null);
  const [checkinError, setCheckinError] = useState<string | null>(null);

  const handlePresetClick = async (preset: (typeof SCENARIO_PRESETS)[number]) => {
    setIsSimulating(true);
    setActivePreset(preset.id);
    try {
      await onSimulate({
        preset_id: preset.id,
        delay_minutes: preset.delay,
        disruption_factor: preset.factor,
      });
    } finally {
      setIsSimulating(false);
    }
  };

  const submitCheckinPayload = async (payload: TrainCheckinRequest) => {
    setIsCheckingIn(true);
    setCheckinError(null);
    try {
      const res = await onCheckin(payload);
      setCheckinResult(res);
    } catch (err) {
      setCheckinError(err instanceof Error ? err.message : 'Check-in failed.');
    } finally {
      setIsCheckingIn(false);
    }
  };

  const handleCheckinSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const delayVal = Math.max(0, Math.min(720, Math.round(Number(reportedDelay) || 0)));
    await submitCheckinPayload({
      station_code: stationCode,
      reported_delay_minutes: delayVal,
    });
  };

  const handleGpsCheckin = () => {
    if (!navigator.geolocation) {
      setCheckinError('Browser geolocation is unavailable. Pick your station from the dropdown.');
      return;
    }
    setCheckinError(null);
    setGpsStatus('Locating nearest station...');
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setGpsStatus(null);
        const delayVal = Math.max(0, Math.min(720, Math.round(Number(reportedDelay) || 0)));
        void submitCheckinPayload({
          lat: Number(pos.coords.latitude.toFixed(5)),
          lng: Number(pos.coords.longitude.toFixed(5)),
          reported_delay_minutes: delayVal,
        });
      },
      () => {
        setGpsStatus(null);
        setCheckinError('Location permission denied. Select a station manually instead.');
      },
      { timeout: 6000 }
    );
  };

  return (
    <section className="grid grid-cols-1 lg:grid-cols-12 gap-4">
      {/* What-If Fog & Delay Simulator */}
      <div className="lg:col-span-6 bg-white rounded-2xl border border-slate-200 p-4 shadow-xs space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <SlidersHorizontal className="h-4 w-4 text-slate-700" />
            <h2 className="text-xs font-bold uppercase tracking-wider text-slate-600">
              What-If Fog &amp; Delay Simulator (Preview Only)
            </h2>
          </div>
          <div className="flex items-center gap-2">
            {isSimulating && (
              <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                <Loader2 className="h-3 w-3 animate-spin" />
                Recomputing P10–P90...
              </span>
            )}
            {isWhatIfActive && onResetWhatIf && !isSimulating && (
              <button
                type="button"
                onClick={() => {
                  setActivePreset(null);
                  onResetWhatIf();
                }}
                className="text-[11px] font-semibold px-2 py-0.5 rounded-lg border border-amber-300 bg-amber-50 hover:bg-amber-100 text-amber-900 cursor-pointer"
              >
                Reset to Real Forecast
              </button>
            )}
          </div>
        </div>
        <p className="text-[11px] text-slate-500">
          Sandbox mode: explore how worsening fog affects ETA without altering your saved
          prediction.
        </p>
        <div className="flex flex-wrap gap-1.5">
          {SCENARIO_PRESETS.map((preset) => {
            const isActive = isWhatIfActive && activePreset === preset.id;
            return (
              <button
                key={preset.id}
                type="button"
                disabled={isSimulating}
                onClick={() => void handlePresetClick(preset)}
                className={`inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold border transition-colors cursor-pointer disabled:opacity-60 ${
                  isActive
                    ? 'bg-slate-900 text-white border-slate-900'
                    : 'bg-slate-50 text-slate-700 border-slate-200 hover:bg-slate-100'
                }`}
              >
                <CloudFog className="h-3 w-3" />
                {preset.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Live Station Check-in (Privacy-Safe GPS Snapping) */}
      <div className="lg:col-span-6 bg-white rounded-2xl border border-slate-200 p-4 shadow-xs space-y-2.5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Radio className="h-4 w-4 text-emerald-600" />
            <h2 className="text-xs font-bold uppercase tracking-wider text-slate-600">
              Live Train Check-In (Station-Snapped)
            </h2>
          </div>
          <button
            type="button"
            disabled={isCheckingIn}
            onClick={handleGpsCheckin}
            className="inline-flex items-center gap-1 text-[11px] font-semibold px-2 py-1 rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 text-slate-700 cursor-pointer disabled:opacity-60"
          >
            <LocateFixed className="h-3 w-3" />
            Use GPS
          </button>
        </div>

        <form onSubmit={handleCheckinSubmit} className="flex flex-wrap items-center gap-2">
          <select
            value={stationCode}
            onChange={(e) => setStationCode(e.target.value)}
            aria-label="Current station for check-in"
            className="flex-1 min-w-[140px] px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 bg-white focus:outline-none"
          >
            {data.sections.map((s) => (
              <option key={s.station_code} value={s.station_code}>
                {s.station_code} — {s.station_name}
              </option>
            ))}
          </select>
          <label className="inline-flex items-center gap-1.5 text-xs text-slate-600">
            <span>Delay</span>
            <input
              type="number"
              min={0}
              max={720}
              value={reportedDelay}
              onChange={(e) => setReportedDelay(e.target.value)}
              aria-label="Reported delay in minutes"
              className="w-16 px-2 py-1.5 text-xs rounded-lg border border-slate-300 bg-white tabular-nums focus:outline-none"
            />
            <span>min</span>
          </label>
          <button
            type="submit"
            disabled={isCheckingIn}
            className="px-3 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white text-xs font-semibold inline-flex items-center gap-1.5 disabled:opacity-60 cursor-pointer"
          >
            {isCheckingIn && <Loader2 className="h-3 w-3 animate-spin" />}
            Submit Check-in
          </button>
        </form>

        {gpsStatus && <p className="text-[11px] text-slate-500">{gpsStatus}</p>}
        {checkinError && <p className="text-[11px] text-red-600">{checkinError}</p>}
        {checkinResult && (
          <p className="text-[11px] text-emerald-800 bg-emerald-50 border border-emerald-200 rounded-lg px-2.5 py-1.5">
            Recorded at <strong>{checkinResult.snapped_station_name} ({checkinResult.snapped_station_code})</strong> ·{' '}
            +{checkinResult.reported_delay_minutes}m · {checkinResult.zone_weather_summary}
          </p>
        )}
      </div>
    </section>
  );
}
