import { useCallback, useEffect, useState } from 'react';
import { apiClient, hasAdminAccessConfigured, isAdminSwitcherVisible } from './api/client';
import { Navbar } from './components/common/Navbar';
import { AdminControlCenter } from './pages/AdminControlCenter';
import { DashboardPage } from './pages/DashboardPage';
import { SetupPage } from './pages/SetupPage';
import { VoicePage } from './pages/VoicePage';
import type {
  AdminFleetResponse,
  AlertSubscriptionRequest,
  JourneyPlanRequest,
  JourneyPlanResponse,
  ScenarioInput,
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

export default function App() {
  const initialAdmin =
    typeof window !== 'undefined' &&
    (new URLSearchParams(window.location.search).get('mode') === 'admin' ||
      window.location.pathname.startsWith('/admin'));

  const [roleMode, setRoleMode] = useState<'passenger' | 'admin'>(
    initialAdmin ? 'admin' : 'passenger'
  );
  const [view, setView] = useState<'setup' | 'dashboard' | 'voice'>('setup');
  const [activeScenario, setActiveScenario] = useState<ScenarioInput | undefined>(undefined);

  const [journeyData, setJourneyData] = useState<JourneyPlanResponse | null>(null);
  const [lastRequest, setLastRequest] = useState<JourneyPlanRequest | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Admin Control Center UI state
  const [adminAuthRevision, setAdminAuthRevision] = useState(0);
  const [adminSearchQuery, setAdminSearchQuery] = useState('');
  const [isAddTrainOpen, setIsAddTrainOpen] = useState(false);
  const [threatCount, setThreatCount] = useState(0);
  const [focusThreatenedSignal, setFocusThreatenedSignal] = useState(0);

  const showAdminSwitcher = adminAuthRevision >= 0 && isAdminSwitcherVisible();

  const handlePlanJourney = async (payload: JourneyPlanRequest) => {
    setIsLoading(true);
    setErrorMessage(null);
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
    setIsLoading(true);
    setErrorMessage(null);
    setRoleMode('passenger');
    setView('dashboard');
    try {
      const res = await apiClient.getJourney(journeyId);
      setJourneyData(res);
      setUrlJourneyId(res.journey_id);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : `Could not load journey ${journeyId}.`);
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

  useEffect(() => {
    if (roleMode !== 'admin' || !hasAdminAccessConfigured()) return;
    void apiClient.getAdminWeather().catch(() => {
      // AdminControlCenter surfaces 401/403 or load errors with full context
    });
  }, [roleMode, adminAuthRevision]);

  const handleBroadcastFromAdmin = async (
    scenario: ScenarioInput,
    _fleet?: AdminFleetResponse,
    applyToPassenger = false
  ): Promise<void> => {
    if (!applyToPassenger) {
      return;
    }
    setActiveScenario(scenario);
    if (journeyData) {
      try {
        const updated = await apiClient.simulateJourney(journeyData.journey_id, {
          preset_id: scenario.preset_id,
          delay_minutes: scenario.initial_delay_minutes,
          disruption_factor: scenario.disruption_factor,
          simulate_stale: scenario.simulate_stale,
        });
        setJourneyData(updated);
      } catch (err) {
        const msg =
          err instanceof Error
            ? `Failed to apply broadcast to active passenger journey (${journeyData.journey_id}): ${err.message}`
            : `Failed to apply broadcast to active passenger journey (${journeyData.journey_id}).`;
        setErrorMessage(msg);
        throw new Error(msg);
      }
    }
  };

  const handleSubscribeAlert = async (payload: AlertSubscriptionRequest) => {
    if (!journeyData) {
      throw new Error('No active journey to subscribe.');
    }
    return apiClient.subscribeAlert(journeyData.journey_id, payload);
  };

  const handleRetry = () => {
    if (journeyData) {
      void handleLookupJourney(journeyData.journey_id);
    } else if (lastRequest) {
      void handlePlanJourney(lastRequest);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col">
      <Navbar
        roleMode={roleMode}
        showAdminSwitcher={showAdminSwitcher}
        onChangeRole={(mode) => {
          setErrorMessage(null);
          setRoleMode(mode);
        }}
        onLookupJourney={(id) => void handleLookupJourney(id)}
        onGoHome={() => {
          setErrorMessage(null);
          setRoleMode('passenger');
          setView('setup');
          setUrlJourneyId(null);
        }}
        showHomeLink={view === 'dashboard'}
        onOpenVoice={() => {
          setErrorMessage(null);
          setRoleMode('passenger');
          setView('voice');
        }}
        isVoiceActive={view === 'voice' && roleMode === 'passenger'}
        adminSearchQuery={adminSearchQuery}
        onAdminSearchChange={setAdminSearchQuery}
        onOpenAddTrain={() => setIsAddTrainOpen(true)}
        onToggleThreatFilter={() => setFocusThreatenedSignal((n) => n + 1)}
        threatCount={threatCount}
      />

      <main className="flex-1">
        {roleMode === 'admin' ? (
          <AdminControlCenter
            searchQuery={adminSearchQuery}
            isAddTrainOpen={isAddTrainOpen}
            onCloseAddTrain={() => setIsAddTrainOpen(false)}
            onThreatCountChange={setThreatCount}
            onBroadcastToApp={handleBroadcastFromAdmin}
            onAdminAuthChange={() => setAdminAuthRevision((n) => n + 1)}
            onExitAdmin={() => setRoleMode('passenger')}
            focusThreatenedSignal={focusThreatenedSignal}
          />
        ) : view === 'voice' ? (
          <VoicePage
            journeyId={journeyData?.journey_id ?? null}
            onBackToTrip={journeyData ? () => setView('dashboard') : undefined}
          />
        ) : view === 'setup' ? (
          <SetupPage
            activeScenario={activeScenario}
            onSubmit={handlePlanJourney}
            isLoading={isLoading}
            errorMessage={errorMessage}
          />
        ) : (
          <DashboardPage
            data={journeyData}
            isLoading={isLoading}
            errorMessage={errorMessage}
            onRetry={handleRetry}
            onSubscribeAlert={handleSubscribeAlert}
          />
        )}
      </main>
    </div>
  );
}
