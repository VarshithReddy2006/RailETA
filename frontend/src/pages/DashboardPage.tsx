import { AlertCircle, RefreshCw } from 'lucide-react';
import type {
  AlertSubscriptionRequest,
  AlertSubscriptionResponse,
  JourneyPlanResponse,
  SimulateRequest,
  TrainCheckinRequest,
  TrainCheckinResponse,
} from '../types/api';
import { ContextBar } from '../components/dashboard/ContextBar';
import { StaleBanner } from '../components/dashboard/StaleBanner';
import { SimpleArrivalCard } from '../components/dashboard/SimpleArrivalCard';
import { ConnectionAssessmentCard } from '../components/dashboard/ConnectionAssessmentCard';
import { AlternativesCard } from '../components/dashboard/AlternativesCard';
import { AlertSubscriptionCard } from '../components/dashboard/AlertSubscriptionCard';
import { LiveCorridorMap } from '../components/dashboard/LiveCorridorMap';
import { ScenarioCheckinBar } from '../components/dashboard/ScenarioCheckinBar';
import { DetailsDrawer } from '../components/dashboard/DetailsDrawer';

interface DashboardPageProps {
  data: JourneyPlanResponse | null;
  isLoading: boolean;
  errorMessage: string | null;
  onRetry: () => void;
  onGoHome?: () => void;
  onSubscribeAlert: (payload: AlertSubscriptionRequest) => Promise<AlertSubscriptionResponse>;
  onSimulate: (payload: SimulateRequest) => Promise<void>;
  onCheckin: (payload: TrainCheckinRequest) => Promise<TrainCheckinResponse>;
  onOpenHelpline: () => void;
}

export function DashboardPage({
  data,
  isLoading,
  errorMessage,
  onRetry,
  onGoHome,
  onSubscribeAlert,
  onSimulate,
  onCheckin,
  onOpenHelpline,
}: DashboardPageProps) {
  if (isLoading && !data) {
    return (
      <div className="max-w-7xl mx-auto px-4 sm:px-6 py-6 space-y-5 animate-pulse">
        <div className="h-16 rounded-2xl bg-slate-200" />
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-5 space-y-4">
            <div className="h-48 rounded-2xl bg-slate-200" />
            <div className="h-40 rounded-2xl bg-slate-200" />
          </div>
          <div className="lg:col-span-7">
            <div className="h-[440px] rounded-2xl bg-slate-200" />
          </div>
        </div>
      </div>
    );
  }

  if (errorMessage && !data) {
    return (
      <div className="max-w-xl mx-auto px-4 py-12">
        <div
          role="alert"
          className="rounded-2xl border border-red-200 bg-red-50 p-6 text-center space-y-3"
        >
          <AlertCircle className="h-8 w-8 text-red-600 mx-auto" />
          <h2 className="text-base font-bold text-red-950">Could not load your train status</h2>
          <p className="text-sm text-red-800">{errorMessage}</p>
          <div className="flex items-center justify-center gap-2 pt-1">
            <button
              type="button"
              onClick={onRetry}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-red-700 hover:bg-red-800 text-white text-xs font-semibold cursor-pointer"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Try Again
            </button>
            {onGoHome && (
              <button
                type="button"
                onClick={onGoHome}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg border border-red-200 bg-white hover:bg-red-100 text-red-900 text-xs font-semibold cursor-pointer"
              >
                Plan New Trip
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  if (!data) {
    return (
      <div className="max-w-xl mx-auto px-4 py-12 text-center text-sm text-slate-500">
        No trip loaded yet. Enter your train details or open a saved Trip ID above.
      </div>
    );
  }

  return (
    <div className="max-w-7xl mx-auto px-4 sm:px-6 py-5 space-y-5">
      {errorMessage && (
        <div
          role="alert"
          className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 flex items-center justify-between gap-3 text-xs text-red-900"
        >
          <span>{errorMessage}</span>
          <button
            type="button"
            onClick={onRetry}
            className="px-2.5 py-1 rounded bg-red-700 text-white font-semibold shrink-0 cursor-pointer"
          >
            Retry
          </button>
        </div>
      )}

      <ContextBar data={data} />
      <StaleBanner source={data.source} />

      {/* Read-Only Passenger View: Arrival + Connection + Later Trains + Alerts (Left) + Route Map (Right) */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-stretch">
        <div className="lg:col-span-5 space-y-4 flex flex-col">
          <SimpleArrivalCard data={data} />
          <ConnectionAssessmentCard connection={data.connection} onOpenHelpline={onOpenHelpline} />
          <AlternativesCard
            alternatives={data.alternatives}
            destinationName={
              data.sections[data.sections.length - 1]?.station_name ?? data.destination_station
            }
          />
          <AlertSubscriptionCard onSubscribe={onSubscribeAlert} />
        </div>

        <div className="lg:col-span-7 flex flex-col">
          <LiveCorridorMap data={data} />
        </div>
      </div>

      {/* Interactive What-If Scenario Simulator & Station-Snapped Check-in */}
      <ScenarioCheckinBar data={data} onSimulate={onSimulate} onCheckin={onCheckin} />

      {/* Collapsible Station Crossing Timetable & Delay Drivers */}
      <DetailsDrawer data={data} />
    </div>
  );
}
