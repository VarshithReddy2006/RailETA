import { useState } from 'react';
import {
  CheckCircle2,
  CloudFog,
  CloudLightning,
  CloudRain,
  Eye,
  Loader2,
  Shield,
  Sun,
  Wind,
} from 'lucide-react';
import { fetchLiveCorridorWeather, type LiveWeatherReport } from '../api/weatherApi';
import type { ScenarioInput, ScenarioPresetId } from '../types/api';

interface AdminWeatherPageProps {
  activeScenario: ScenarioInput;
  hasActiveJourney: boolean;
  corridorMidpoint: { lat: number; lng: number; label: string };
  isApplying: boolean;
  onApplyWeather: (scenario: ScenarioInput) => Promise<void>;
  onSwitchToPassenger: () => void;
}

const WEATHER_OPTIONS: Array<{
  id: ScenarioPresetId;
  title: string;
  subtitle: string;
  defaultDelay: number;
  icon: typeof Sun;
}> = [
  {
    id: 'clear',
    title: 'Clear Weather',
    subtitle: 'Normal track visibility · 0 min initial delay',
    defaultDelay: 0,
    icon: Sun,
  },
  {
    id: 'moderate_delay',
    title: 'Light Rain / Traffic',
    subtitle: 'Minor speed restrictions · +25 min delay',
    defaultDelay: 25,
    icon: CloudRain,
  },
  {
    id: 'winter_fog',
    title: 'Winter Fog',
    subtitle: 'Reduced visibility along fog zone · +35 min delay',
    defaultDelay: 35,
    icon: CloudFog,
  },
  {
    id: 'severe_fog',
    title: 'Severe Dense Fog',
    subtitle: 'Heavy caution order across corridor · +60 min delay',
    defaultDelay: 60,
    icon: Wind,
  },
];

export function AdminWeatherPage({
  activeScenario,
  hasActiveJourney,
  corridorMidpoint,
  isApplying,
  onApplyWeather,
  onSwitchToPassenger,
}: AdminWeatherPageProps) {
  const [presetId, setPresetId] = useState<ScenarioPresetId>(
    activeScenario.preset_id ?? 'winter_fog'
  );
  const [delayMinutes, setDelayMinutes] = useState(activeScenario.initial_delay_minutes);
  const [simulateStale, setSimulateStale] = useState(Boolean(activeScenario.simulate_stale));
  const [savedBanner, setSavedBanner] = useState(false);

  const [isFetchingWeather, setIsFetchingWeather] = useState(false);
  const [liveWeather, setLiveWeather] = useState<LiveWeatherReport | null>(null);
  const [weatherError, setWeatherError] = useState<string | null>(null);

  const handleSelectWeather = (opt: (typeof WEATHER_OPTIONS)[number]) => {
    setPresetId(opt.id);
    setDelayMinutes(opt.defaultDelay);
    setSavedBanner(false);
  };

  const handleSyncLiveWeather = async () => {
    setIsFetchingWeather(true);
    setWeatherError(null);
    setSavedBanner(false);
    try {
      const report = await fetchLiveCorridorWeather(
        corridorMidpoint.lat,
        corridorMidpoint.lng
      );
      setLiveWeather(report);
      setPresetId(report.recommendedPreset);
      setDelayMinutes(report.recommendedDelayMinutes);
    } catch (err) {
      setWeatherError(err instanceof Error ? err.message : 'Failed to fetch live weather.');
    } finally {
      setIsFetchingWeather(false);
    }
  };

  const handleApply = async () => {
    setSavedBanner(false);
    await onApplyWeather({
      mode: 'SIMULATED',
      preset_id: presetId,
      initial_delay_minutes: delayMinutes,
      simulate_stale: simulateStale,
    });
    setSavedBanner(true);
  };

  return (
    <div className="max-w-3xl mx-auto px-4 sm:px-6 py-8 space-y-6">
      <div>
        <div className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-amber-800 bg-amber-50 border border-amber-200 px-2.5 py-1 rounded-full mb-2">
          <Shield className="h-3.5 w-3.5" />
          Admin Weather &amp; Corridor Control
        </div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">
          Set Corridor Weather &amp; Delay Conditions
        </h1>
        <p className="text-sm text-slate-600 mt-1">
          Configure weather manually or pull real-time weather via Open-Meteo API. Passengers only
          see the resulting live route map and arrival/connection impact.
        </p>
      </div>

      {savedBanner && (
        <div
          role="status"
          className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-sm text-emerald-950"
        >
          <div className="flex items-center gap-2 font-medium">
            <CheckCircle2 className="h-4 w-4 text-emerald-600 shrink-0" />
            Weather conditions updated ({presetId.replace('_', ' ')}, +{delayMinutes} min).
          </div>
          <button
            type="button"
            onClick={onSwitchToPassenger}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-700 hover:bg-emerald-800 text-white text-xs font-semibold cursor-pointer"
          >
            <Eye className="h-3.5 w-3.5" />
            View Passenger Screen
          </button>
        </div>
      )}

      {/* Live Weather API Card (Open-Meteo) */}
      <div className="bg-sky-50/70 rounded-2xl border border-sky-200 p-5 flex flex-wrap items-center justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-sm font-bold text-sky-950">
            <CloudLightning className="h-4 w-4 text-sky-700" />
            Live Weather API (Open-Meteo · {corridorMidpoint.label})
          </div>
          {liveWeather ? (
            <p className="text-xs text-sky-900 font-medium">{liveWeather.summary}</p>
          ) : (
            <p className="text-xs text-sky-800">
              Pull real-time temperature, visibility &amp; precipitation to auto-set the simulation.
            </p>
          )}
          {weatherError && <p className="text-xs text-red-700">{weatherError}</p>}
        </div>

        <button
          type="button"
          disabled={isFetchingWeather}
          onClick={handleSyncLiveWeather}
          className="px-3.5 py-2 rounded-xl bg-sky-700 hover:bg-sky-800 disabled:opacity-60 text-white text-xs font-semibold inline-flex items-center gap-1.5 cursor-pointer shrink-0"
        >
          {isFetchingWeather && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Sync Live Weather
        </button>
      </div>

      <div className="bg-white rounded-2xl border border-slate-200 shadow-xs p-6 space-y-6">
        <div className="space-y-3">
          <h2 className="text-sm font-bold text-slate-900">1. Select Corridor Weather</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            {WEATHER_OPTIONS.map((opt) => {
              const Icon = opt.icon;
              const selected = presetId === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => handleSelectWeather(opt)}
                  className={`p-4 rounded-xl border text-left transition-all cursor-pointer flex items-start gap-3 ${
                    selected
                      ? 'border-amber-500 bg-amber-50/70 ring-1 ring-amber-400'
                      : 'border-slate-200 bg-slate-50/60 hover:bg-slate-100/70'
                  }`}
                >
                  <div
                    className={`p-2 rounded-lg shrink-0 ${
                      selected
                        ? 'bg-amber-200/80 text-amber-950'
                        : 'bg-white text-slate-600 border border-slate-200'
                    }`}
                  >
                    <Icon className="h-5 w-5" />
                  </div>
                  <div>
                    <div className="text-sm font-bold text-slate-900">{opt.title}</div>
                    <div className="text-xs text-slate-600 mt-0.5">{opt.subtitle}</div>
                  </div>
                </button>
              );
            })}
          </div>
        </div>

        <div className="space-y-2 pt-2 border-t border-slate-100">
          <div className="flex items-center justify-between">
            <label htmlFor="adminDelaySlider" className="text-sm font-bold text-slate-900">
              2. Initial Observed Delay
            </label>
            <span className="text-sm font-extrabold tabular-nums text-slate-900 bg-slate-100 px-2.5 py-0.5 rounded-lg">
              +{delayMinutes} min
            </span>
          </div>
          <input
            id="adminDelaySlider"
            type="range"
            min={0}
            max={90}
            step={5}
            value={delayMinutes}
            onChange={(e) => {
              setDelayMinutes(Number(e.target.value));
              setSavedBanner(false);
            }}
            className="w-full accent-slate-900 cursor-pointer"
          />
          <div className="flex justify-between text-[11px] text-slate-400 tabular-nums">
            <span>0 min (On time)</span>
            <span>45 min</span>
            <span>90 min (Severe)</span>
          </div>
        </div>

        <div className="pt-2 border-t border-slate-100">
          <label className="flex items-center gap-2.5 text-sm text-slate-700 cursor-pointer">
            <input
              type="checkbox"
              checked={simulateStale}
              onChange={(e) => {
                setSimulateStale(e.target.checked);
                setSavedBanner(false);
              }}
              className="h-4 w-4 rounded border-slate-300 text-slate-900"
            />
            <span>
              Simulate stale data feed (&gt;15 min old observation — triggers passenger STALE warning)
            </span>
          </label>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
          <button
            type="button"
            onClick={onSwitchToPassenger}
            className="px-4 py-2.5 rounded-xl border border-slate-300 bg-white hover:bg-slate-50 text-slate-700 text-sm font-semibold cursor-pointer"
          >
            Back to Passenger View
          </button>

          <button
            type="button"
            disabled={isApplying}
            onClick={handleApply}
            className="px-5 py-2.5 rounded-xl bg-slate-900 hover:bg-slate-800 disabled:opacity-60 text-white text-sm font-semibold inline-flex items-center gap-2 cursor-pointer"
          >
            {isApplying && <Loader2 className="h-4 w-4 animate-spin" />}
            {hasActiveJourney ? 'Apply Weather to Active Journey' : 'Save Weather Conditions'}
          </button>
        </div>
      </div>
    </div>
  );
}
