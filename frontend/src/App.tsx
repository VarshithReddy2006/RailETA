import { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import { apiClient, hasAdminAccessConfigured, isAdminSwitcherVisible } from './api/client';
import { HelplineModal } from './components/common/HelplineModal';
import { Navbar } from './components/common/Navbar';
import { SetupPage } from './pages/SetupPage';

const AdminControlCenter = lazy(() =>
  import('./pages/AdminControlCenter').then((m) => ({ default: m.AdminControlCenter }))
);
const DashboardPage = lazy(() =>
  import('./pages/DashboardPage').then((m) => ({ default: m.DashboardPage }))
);
const VoicePage = lazy(() =>
  import('./pages/VoicePage').then((m) => ({ default: m.VoicePage }))
);
import type {
  AlertSubscriptionRequest,
  JourneyPlanRequest,
  JourneyPlanResponse,
  SimulateRequest,
  TrainCheckinRequest,
} from './types/api';

function setUrlJourneyId(journeyId: string | null) {
  try {
    const url = new URL(window.location.href);
    if (journeyId) {
      url.searchParams.set('journey', journeyId);
    } else {
      url.searchParams.delete('journey');
    }
    window.history.replaceState({}, '', url.toString());
  } catch {
    // Ignore history API restrictions
  }
}

function syncAdminUrl(isAdmin: boolean) {
  try {
    const url = new URL(window.location.href);
    url.searchParams.delete('mode');
    if (isAdmin) {
      url.pathname = '/admin';
      url.searchParams.delete('journey');
    } else if (url.pathname.startsWith('/admin')) {
      url.pathname = '/';
    }
    window.history.replaceState({}, '', url.toString());
  } catch {
    // Ignore history API restrictions
  }
}

export default function App() {
  const initialAdmin =
    typeof window !== 'undefined' &&
    (new URLSearchParams(window.location.search).get('mode') === 'admin' ||
      window.location.pathname.startsWith('/admin'));

  const [roleMode, setRoleMode] = useState<'passenger' | 'admin'>(
    initialAdmin ? 'admin' : 'passenger'
  );
  const [view, setView] = useState<'setup' | 'dashboard' | 'voice'>('setup');

  const [journeyData, setJourneyData] = useState<JourneyPlanResponse | null>(null);
  const [whatIfData, setWhatIfData] = useState<JourneyPlanResponse | null>(null);
  const [lastRequest, setLastRequest] = useState<JourneyPlanRequest | null>(null);
  const [lastLookupId, setLastLookupId] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Admin Control Center UI state
  const [adminAuthRevision, setAdminAuthRevision] = useState(0);
  const [adminSearchQuery, setAdminSearchQuery] = useState('');
  const [isAddTrainOpen, setIsAddTrainOpen] = useState(false);
  const [threatCount, setThreatCount] = useState(0);
  const [focusThreatenedSignal, setFocusThreatenedSignal] = useState(0);
  const [isHelplineOpen, setIsHelplineOpen] = useState(false);

  const showAdminSwitcher = adminAuthRevision >= 0 && isAdminSwitcherVisible();
  const isAdminUnlocked = adminAuthRevision >= 0 && hasAdminAccessConfigured();

  const handlePlanJourney = async (payload: JourneyPlanRequest) => {
    setIsLoading(true);
    setErrorMessage(null);
    setWhatIfData(null);
    setLastRequest(payload);
    try {
      const res = await apiClient.planJourney(payload);
      setJourneyData(res);
      setView('dashboard');
      setUrlJourneyId(res.journey_id);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Failed to plan journey.');
    } finally {
      setIsLoading(false);
    }
  };

  const handleLookupJourney = useCallback(async (journeyId: string) => {
    const cleanId = journeyId.trim();
    setIsLoading(true);
    setErrorMessage(null);
    setLastLookupId(cleanId);
    setJourneyData(null);
    setWhatIfData(null);
    setRoleMode('passenger');
    setView('dashboard');
    window.scrollTo({ top: 0, behavior: 'smooth' });
    try {
      const res = await apiClient.getJourney(cleanId);
      setJourneyData(res);
      setUrlJourneyId(res.journey_id);
    } catch (err) {
      setJourneyData(null);
      setUrlJourneyId(null);
      setErrorMessage(err instanceof Error ? err.message : `Could not load journey ${cleanId}.`);
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    const initialId = new URLSearchParams(window.location.search).get('journey')?.trim();
    if (initialId) {
      void handleLookupJourney(initialId);
    }
  }, [handleLookupJourney]);

  const handleSubscribeAlert = async (payload: AlertSubscriptionRequest) => {
    if (!journeyData) {
      throw new Error('No active journey to subscribe.');
    }
    return apiClient.subscribeAlert(journeyData.journey_id, payload);
  };

  const handleSimulateJourney = async (payload: SimulateRequest) => {
    if (!journeyData) return;
    setErrorMessage(null);
    try {
      const updated = await apiClient.simulateJourney(journeyData.journey_id, {
        ...payload,
        persist: false,
      });
      setWhatIfData(updated);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Failed to simulate scenario.');
    }
  };

  const handleTrainCheckin = async (payload: TrainCheckinRequest) => {
    if (!journeyData) {
      throw new Error('No active journey for check-in.');
    }
    const res = await apiClient.submitTrainCheckin(journeyData.train_id, payload);
    setWhatIfData(null);
    // Re-plan against the backend/mock repo so the stored passenger check-in re-anchors
    // the route with PASSENGER_REPORTED_ANCHOR and CROWDSOURCED provenance instead of
    // overwriting provenance with a What-If SIMULATED run.
    const baseRequest: JourneyPlanRequest =
      lastRequest
        ? { ...lastRequest, scenario: undefined, apply_corridor_weather: true }
        : {
            train_id: journeyData.train_id,
            origin_station: journeyData.origin_station,
            destination_station: journeyData.destination_station,
            journey_date: journeyData.journey_date,
            connection: journeyData.connection
              ? {
                  departure_at: journeyData.connection.departure_at,
                  minimum_transfer_minutes: journeyData.connection.minimum_transfer_minutes,
                  transfer_source: journeyData.connection.transfer_source,
                }
              : undefined,
            apply_corridor_weather: true,
          };
    const updated = await apiClient.planJourney(baseRequest);
    setJourneyData(updated);
    setUrlJourneyId(updated.journey_id);
    return res;
  };

  const handleRetry = () => {
    if (journeyData) {
      void handleLookupJourney(journeyData.journey_id);
    } else if (lastLookupId) {
      void handleLookupJourney(lastLookupId);
    } else if (lastRequest) {
      void handlePlanJourney(lastRequest);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col overflow-x-hidden">
      <Navbar
        roleMode={roleMode}
        showAdminSwitcher={showAdminSwitcher}
        isAdminUnlocked={isAdminUnlocked}
        onChangeRole={(mode) => {
          setErrorMessage(null);
          setRoleMode(mode);
          syncAdminUrl(mode === 'admin');
        }}
        onLookupJourney={(id) => void handleLookupJourney(id)}
        onGoHome={() => {
          setErrorMessage(null);
          setRoleMode('passenger');
          setView('setup');
          syncAdminUrl(false);
          setUrlJourneyId(null);
        }}
        showHomeLink={view === 'dashboard'}
        onOpenVoice={() => {
          setErrorMessage(null);
          setRoleMode('passenger');
          setView('voice');
        }}
        isVoiceActive={view === 'voice' && roleMode === 'passenger'}
        onOpenHelpline={() => setIsHelplineOpen(true)}
        adminSearchQuery={adminSearchQuery}
        onAdminSearchChange={setAdminSearchQuery}
        onOpenAddTrain={() => setIsAddTrainOpen(true)}
        onToggleThreatFilter={() => setFocusThreatenedSignal((n) => n + 1)}
        threatCount={threatCount}
      />

      <main className="flex-1">
        <Suspense
          fallback={
            <div className="max-w-5xl mx-auto px-4 py-12 text-center text-sm text-slate-500">
              Loading view...
            </div>
          }
        >
          {roleMode === 'admin' ? (
            <AdminControlCenter
              searchQuery={adminSearchQuery}
              isAddTrainOpen={isAddTrainOpen}
              onCloseAddTrain={() => setIsAddTrainOpen(false)}
              onThreatCountChange={setThreatCount}
              onAdminAuthChange={() => setAdminAuthRevision((n) => n + 1)}
              onExitAdmin={() => {
                setRoleMode('passenger');
                syncAdminUrl(false);
              }}
              focusThreatenedSignal={focusThreatenedSignal}
            />
          ) : view === 'voice' ? (
            <VoicePage
              journeyId={journeyData?.journey_id ?? null}
              onBackToTrip={journeyData ? () => setView('dashboard') : undefined}
              onClearStaleJourney={() => {
                setJourneyData(null);
                setUrlJourneyId(null);
              }}
            />
          ) : view === 'setup' ? (
            <SetupPage
              onSubmit={handlePlanJourney}
              isLoading={isLoading}
              errorMessage={errorMessage}
            />
          ) : (
            <DashboardPage
              data={whatIfData ?? journeyData}
              isLoading={isLoading}
              errorMessage={errorMessage}
              onRetry={handleRetry}
              onGoHome={() => {
                setErrorMessage(null);
                setLastLookupId(null);
                setWhatIfData(null);
                setView('setup');
                setUrlJourneyId(null);
              }}
              onSubscribeAlert={handleSubscribeAlert}
              onSimulate={handleSimulateJourney}
              onCheckin={handleTrainCheckin}
              onOpenHelpline={() => setIsHelplineOpen(true)}
              isWhatIfActive={Boolean(whatIfData)}
              onResetWhatIf={() => setWhatIfData(null)}
            />
          )}
        </Suspense>
      </main>

      <HelplineModal
        isOpen={isHelplineOpen}
        onClose={() => setIsHelplineOpen(false)}
        trainId={journeyData?.train_id}
        stationCode={journeyData?.destination_station}
        journeyId={journeyData?.journey_id}
        riskBand={journeyData?.connection?.risk_band}
      />
    </div>
  );
}
