import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import {
  AlertCircle,
  ArrowRight,
  Clock,
  CloudFog,
  Loader2,
  ShieldCheck,
  Sparkles,
  Train,
} from 'lucide-react';
import { apiClient } from '../api/client';
import { StationPicker } from '../components/common/StationPicker';
import {
  findTrainsForCorridor,
  loadIndiaRailData,
  type IndiaRailDataset,
} from '../data/indiaRailData';
import type { JourneyPlanRequest, TrainFogOption } from '../types/api';

interface SetupPageProps {
  onSubmit: (payload: JourneyPlanRequest) => Promise<void>;
  isLoading: boolean;
  errorMessage: string | null;
}

const POPULAR_ROUTES = [
  { label: 'HYB → VSKP (12728)', from: 'HYB', to: 'VSKP', train: '12728' },
  { label: 'SBC → HYB (South Mist)', from: 'SBC', to: 'HYB', train: '12786' },
  { label: 'SC → TPTY (Tirupati)', from: 'SC', to: 'TPTY', train: '12734' },
  { label: 'NDLS → HWH (12302)', from: 'NDLS', to: 'HWH', train: '12302' },
  { label: 'MAS → HYB (12759)', from: 'MAS', to: 'HYB', train: '12759' },
  { label: 'KCG → VSG (Goa)', from: 'KCG', to: 'VSG', train: '17603' },
];

function getTodayIstDate(): string {
  const ist = new Date(Date.now() + 330 * 60_000);
  return ist.toISOString().slice(0, 10);
}

export function SetupPage({ onSubmit, isLoading, errorMessage }: SetupPageProps) {
  const [dataset, setDataset] = useState<IndiaRailDataset | null>(null);
  const [trainId, setTrainId] = useState('12728');
  const [journeyDate, setJourneyDate] = useState(() => getTodayIstDate());
  const [origin, setOrigin] = useState('HYB');
  const [destination, setDestination] = useState('VSKP');

  const [hasConnection, setHasConnection] = useState(true);
  const [connectionTime, setConnectionTime] = useState('06:30');
  const [minTransferMinutes, setMinTransferMinutes] = useState('25');

  const [validationError, setValidationError] = useState<string | null>(null);
  const [fogComparison, setFogComparison] = useState<TrainFogOption[]>([]);
  const [isComparing, setIsComparing] = useState(false);
  const trainIdRef = useRef(trainId);
  trainIdRef.current = trainId;

  useEffect(() => {
    void loadIndiaRailData()
      .then((d) => setDataset(d))
      .catch(() => {
        // Ignore if dataset unavailable
      });
  }, []);

  useEffect(() => {
    const cleanOrig = origin.trim().toUpperCase();
    const cleanDest = destination.trim().toUpperCase();
    if (!cleanOrig || !cleanDest || cleanOrig === cleanDest || !journeyDate) {
      setFogComparison([]);
      return;
    }

    let cancelled = false;
    setIsComparing(true);
    const timer = window.setTimeout(() => {
      void apiClient
        .compareCorridorTrains({
          origin_station: cleanOrig,
          destination_station: cleanDest,
          journey_date: journeyDate,
          limit: 6,
          selected_train_id: trainIdRef.current.trim().toUpperCase() || undefined,
        })
        .then((res) => {
          if (!cancelled) setFogComparison(res.trains);
        })
        .catch(() => {
          if (!cancelled) setFogComparison([]);
        })
        .finally(() => {
          if (!cancelled) setIsComparing(false);
        });
    }, 220);

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [origin, destination, journeyDate]);

  const corridorTrains = useMemo(() => {
    if (!dataset || !origin || !destination) return [];
    return findTrainsForCorridor(dataset, origin, destination, 6);
  }, [dataset, origin, destination]);

  // Auto-select top real train when origin/destination changes
  useEffect(() => {
    if (corridorTrains.length > 0) {
      const stillValid = corridorTrains.some(
        (m) => m.train.num.toUpperCase() === trainId.trim().toUpperCase()
      );
      if (!stillValid) {
        setTrainId(corridorTrains[0].train.num);
      }
    }
  }, [corridorTrains, trainId]);

  const handleSelectRoute = (r: (typeof POPULAR_ROUTES)[number]) => {
    setOrigin(r.from);
    setDestination(r.to);
    setTrainId(r.train);
    setValidationError(null);
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setValidationError(null);

    const cleanTrain = trainId.trim();
    const cleanOrigin = origin.trim().toUpperCase();
    const cleanDest = destination.trim().toUpperCase();

    if (!cleanTrain) {
      setValidationError('Please enter your train number (for example: 12728).');
      return;
    }
    if (!cleanOrigin || !cleanDest) {
      setValidationError('Please select both From and To railway stations.');
      return;
    }
    if (cleanOrigin === cleanDest) {
      setValidationError('From and To stations cannot be the same.');
      return;
    }
    if (!journeyDate) {
      setValidationError('Please pick your travel date.');
      return;
    }

    // If user chose a train operating from a sister city terminal (e.g. SC instead of HYB),
    // submit that train's actual boarding & destination station codes so the backend route matches.
    const matchedTrain = corridorTrains.find(
      (m) => m.train.num.toUpperCase() === cleanTrain.toUpperCase()
    );
    const resolvedOrigin =
      matchedTrain && dataset
        ? dataset.stations[matchedTrain.train.stops[matchedTrain.fromStopIdx][0]]?.c ?? cleanOrigin
        : cleanOrigin;
    const resolvedDest =
      matchedTrain && dataset
        ? dataset.stations[matchedTrain.train.stops[matchedTrain.toStopIdx][0]]?.c ?? cleanDest
        : cleanDest;

    let connectionPayload: JourneyPlanRequest['connection'];
    if (hasConnection) {
      const parsedMin = Number(minTransferMinutes);
      if (!connectionTime) {
        setValidationError('Please enter when your connecting train leaves.');
        return;
      }
      if (!Number.isFinite(parsedMin) || parsedMin < 1 || parsedMin > 240) {
        setValidationError('Minutes needed to switch should be between 1 and 240.');
        return;
      }

      // If connecting departure is earlier than origin departure (overnight arrival next day), adjust date +1
      const firstStop = matchedTrain ? matchedTrain.train.stops[matchedTrain.fromStopIdx] : null;
      const lastStop = matchedTrain ? matchedTrain.train.stops[matchedTrain.toStopIdx] : null;
      const arrDayOffset =
        firstStop && lastStop ? Math.max(0, lastStop[3] - firstStop[3]) : 0;

      const depDateObj = new Date(`${journeyDate}T00:00:00+05:30`);
      depDateObj.setDate(depDateObj.getDate() + arrDayOffset);
      const yyyy = depDateObj.getFullYear();
      const mm = String(depDateObj.getMonth() + 1).padStart(2, '0');
      const dd = String(depDateObj.getDate()).padStart(2, '0');

      connectionPayload = {
        departure_at: `${yyyy}-${mm}-${dd}T${connectionTime}:00+05:30`,
        minimum_transfer_minutes: Math.round(parsedMin),
        transfer_source: 'USER_CONFIGURED',
      };
    }

    await onSubmit({
      train_id: cleanTrain,
      origin_station: resolvedOrigin,
      destination_station: resolvedDest,
      journey_date: journeyDate,
      connection: connectionPayload,
      apply_corridor_weather: true,
    });
  };

  return (
    <div className="max-w-2xl mx-auto px-4 sm:px-6 py-10 sm:py-14">
      <div className="text-center mb-7 space-y-2.5">
        <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-slate-900">
          Will your train be on time?
          <br className="hidden sm:inline" /> Will you make your connection?
        </h1>
        <p className="text-sm sm:text-base text-slate-600">
          Search across{' '}
          <strong className="text-slate-800">
            {dataset ? dataset.stations.length.toLocaleString() : '7,300+'} Indian Railway stations
          </strong>{' '}
          and see real scheduled stops on a live route map.
        </p>
      </div>

      {/* Quick Sample India Corridors */}
      <div className="flex flex-wrap items-center justify-center gap-2 mb-5">
        <span className="text-xs text-slate-500">Try a route:</span>
        {POPULAR_ROUTES.map((r) => (
          <button
            key={r.label}
            type="button"
            onClick={() => handleSelectRoute(r)}
            className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors cursor-pointer ${
              origin === r.from && destination === r.to
                ? 'bg-slate-900 text-white border-slate-900'
                : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-100'
            }`}
          >
            {r.label}
          </button>
        ))}
      </div>

      <form
        onSubmit={handleSubmit}
        className="bg-white rounded-2xl border border-slate-200 shadow-sm p-6 sm:p-8 space-y-5"
      >
        {(validationError || errorMessage) && (
          <div
            role="alert"
            className="flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 p-3.5 text-sm text-red-800"
          >
            <AlertCircle className="h-4 w-4 mt-0.5 shrink-0 text-red-600" />
            <span>{validationError ?? errorMessage}</span>
          </div>
        )}

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          <StationPicker
            id="origin"
            label="From Station (Code, City, or State)"
            value={origin}
            placeholder="Search e.g. Hyderabad, Tirupati, Goa..."
            dataset={dataset}
            onChange={(code) => setOrigin(code)}
          />

          <StationPicker
            id="destination"
            label="To Station (Code, City, or State)"
            value={destination}
            placeholder="Search e.g. Goa, Tirupati, Chennai..."
            dataset={dataset}
            onChange={(code) => setDestination(code)}
          />

          <div>
            <label htmlFor="trainId" className="block text-xs font-semibold text-slate-700 mb-1.5">
              Train Number
            </label>
            <div className="relative">
              <Train className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                id="trainId"
                type="text"
                value={trainId}
                onChange={(e) => setTrainId(e.target.value)}
                placeholder="12728 or DEMO-101"
                className="w-full pl-9 pr-3 py-2.5 text-sm rounded-xl border border-slate-300 focus:outline-none focus:ring-2 focus:ring-slate-900/15 focus:border-slate-500"
              />
            </div>
          </div>

          <div>
            <label
              htmlFor="journeyDate"
              className="block text-xs font-semibold text-slate-700 mb-1.5"
            >
              Travel Date
            </label>
            <input
              id="journeyDate"
              type="date"
              value={journeyDate}
              onChange={(e) => setJourneyDate(e.target.value)}
              className="w-full px-3 py-2.5 text-sm rounded-xl border border-slate-300 focus:outline-none focus:ring-2 focus:ring-slate-900/15 focus:border-slate-500"
            />
          </div>
        </div>

        {/* Recommended Trains by Forecasted Route Fog (Open-Meteo Crossing Hours) */}
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-xs font-bold text-slate-900 flex items-center gap-1.5">
                <CloudFog className="h-3.5 w-3.5 text-amber-600" />
                Recommended Trains by Forecasted Route Fog ({origin} → {destination})
              </div>
              <p className="text-[11px] text-slate-500">
                Ranked lowest-to-highest fog risk across each train&apos;s exact crossing hours
              </p>
            </div>
            {isComparing && (
              <span className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-600">
                <Loader2 className="h-3 w-3 animate-spin" />
                Scanning Open-Meteo...
              </span>
            )}
          </div>

          {fogComparison.length > 0 ? (
            <div className="space-y-2">
              {fogComparison.map((opt) => {
                const isSelected = trainId.trim().toUpperCase() === opt.train_id.toUpperCase();
                const isDense = opt.fog_risk_label === 'DENSE FOG RISK';
                const isMist = opt.fog_risk_label === 'MORNING/NIGHT MIST';
                return (
                  <button
                    key={`${opt.train_id}-${opt.origin_station}-${opt.destination_station}`}
                    type="button"
                    onClick={() => {
                      setTrainId(opt.train_id);
                      setOrigin(opt.origin_station);
                      setDestination(opt.destination_station);
                    }}
                    className={`w-full text-left rounded-xl border p-3 transition-colors cursor-pointer flex flex-col sm:flex-row sm:items-center justify-between gap-2 ${
                      isSelected
                        ? 'bg-white border-slate-900 ring-2 ring-slate-900/15'
                        : 'bg-white border-slate-200 hover:border-slate-300'
                    }`}
                  >
                    <div className="space-y-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        {opt.is_best_pick && (
                          <span className="inline-flex items-center gap-1 text-[10px] font-extrabold px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 border border-emerald-200">
                            <Sparkles className="h-2.5 w-2.5" />
                            BEST LOW-FOG PICK
                          </span>
                        )}
                        {isSelected && (
                          <span className="inline-flex items-center text-[10px] font-extrabold px-2 py-0.5 rounded-full bg-slate-900 text-white">
                            SELECTED
                          </span>
                        )}
                        <span className="text-xs font-bold text-slate-900">
                          {opt.train_id} · {opt.train_name}
                        </span>
                        <span className="text-[11px] text-slate-500 tabular-nums">
                          {opt.origin_station} {opt.departure_hhmm} → {opt.destination_station}{' '}
                          {opt.arrival_hhmm}
                        </span>
                      </div>
                      <div className="text-[11px] text-slate-600">
                        Peak risk: <strong>{opt.peak_fog_station_name} ({opt.peak_fog_station})</strong>{' '}
                        at {opt.peak_fog_time_hhmm} IST · {opt.peak_fog_summary} ·{' '}
                        <span className="text-slate-500">{opt.days_label}</span>
                      </div>
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      <span
                        className={`text-[10px] font-bold px-2.5 py-1 rounded-full border ${
                          isDense
                            ? 'bg-red-50 text-red-700 border-red-200'
                            : isMist
                              ? 'bg-amber-50 text-amber-800 border-amber-200'
                              : 'bg-emerald-50 text-emerald-800 border-emerald-200'
                        }`}
                      >
                        {opt.fog_risk_label}
                      </span>
                    </div>
                  </button>
                );
              })}
            </div>
          ) : corridorTrains.length > 0 ? (
            <div className="flex flex-wrap gap-1.5">
              {corridorTrains.map(({ train, fromStopIdx, toStopIdx }) => {
                const startCode = dataset?.stations[train.stops[fromStopIdx][0]]?.c ?? origin;
                const endCode = dataset?.stations[train.stops[toStopIdx][0]]?.c ?? destination;
                return (
                  <button
                    key={train.num}
                    type="button"
                    onClick={() => {
                      setTrainId(train.num);
                      if (!apiClient.isMockMode) {
                        setOrigin(startCode);
                        setDestination(endCode);
                      }
                    }}
                    className={`px-2.5 py-1 rounded-lg text-[11px] font-medium border transition-colors cursor-pointer ${
                      trainId.trim().toUpperCase() === train.num.toUpperCase()
                        ? 'bg-slate-900 text-white border-slate-900'
                        : 'bg-white text-slate-700 border-slate-200 hover:bg-slate-100'
                    }`}
                  >
                    {train.num} · {train.name} ({startCode}→{endCode})
                  </button>
                );
              })}
            </div>
          ) : null}
        </div>

        {/* Simple Connecting Train Toggle */}
        <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-4 space-y-3.5">
          <label className="flex items-center justify-between gap-3 cursor-pointer">
            <span className="text-sm font-semibold text-slate-800">
              I have a connecting train to catch
            </span>
            <input
              type="checkbox"
              checked={hasConnection}
              onChange={(e) => setHasConnection(e.target.checked)}
              className="h-4 w-4 rounded border-slate-300 text-slate-900 focus:ring-slate-900"
            />
          </label>

          {hasConnection && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-1">
              <div>
                <label
                  htmlFor="connTime"
                  className="block text-xs font-medium text-slate-700 mb-1"
                >
                  Next Train Leaves At (Arrival Day)
                </label>
                <div className="relative">
                  <Clock className="h-4 w-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                  <input
                    id="connTime"
                    type="time"
                    value={connectionTime}
                    onChange={(e) => setConnectionTime(e.target.value)}
                    className="w-full pl-9 pr-3 py-2 text-sm rounded-xl border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-slate-900/15"
                  />
                </div>
              </div>
              <div>
                <label
                  htmlFor="minTransfer"
                  className="block text-xs font-medium text-slate-700 mb-1"
                >
                  Minutes Needed to Switch
                </label>
                <input
                  id="minTransfer"
                  type="number"
                  min={1}
                  max={240}
                  value={minTransferMinutes}
                  onChange={(e) => setMinTransferMinutes(e.target.value)}
                  className="w-full px-3 py-2 text-sm rounded-xl border border-slate-300 bg-white focus:outline-none focus:ring-2 focus:ring-slate-900/15"
                />
              </div>
            </div>
          )}
        </div>

        <button
          type="submit"
          disabled={isLoading}
          className="w-full py-3.5 px-5 rounded-xl bg-slate-900 hover:bg-slate-800 disabled:opacity-60 text-white font-semibold text-sm flex items-center justify-center gap-2 transition-colors cursor-pointer"
        >
          {isLoading ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              Loading Scheduled Stops &amp; Live Map...
            </>
          ) : (
            <>
              Check My Train &amp; Connection
              <ArrowRight className="h-4 w-4" />
            </>
          )}
        </button>
      </form>

      <p className="mt-5 text-center text-xs text-slate-500 flex items-center justify-center gap-1.5">
        <ShieldCheck className="h-3.5 w-3.5 text-slate-400" />
        For passenger guidance only. Please confirm final platform and train status with railway
        staff or NTES.
      </p>
    </div>
  );
}
