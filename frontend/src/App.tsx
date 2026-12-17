import { useMemo, useState } from 'react';
import { apiClient } from './api/client';
import { Navbar } from './components/common/Navbar';
import { AdminWeatherPage } from './pages/AdminWeatherPage';
import { DashboardPage } from './pages/DashboardPage';
import { SetupPage } from './pages/SetupPage';
import type {
  AlertSubscriptionRequest,
  JourneyPlanRequest,
  JourneyPlanResponse,
  ScenarioInput,
} from './types/api';

const DEFAULT_SCENARIO: ScenarioInput = {
  mode: 'SIMULATED',
  preset_id: 'winter_fog',
  initial_delay_minutes: 35,
  simulate_stale: false,
};

export default function App() {
  const [roleMode, setRoleMode] = useState<'passenger' | 'admin'>('passenger');
  const [view, setView] = useState<'setup' | 'dashboard'>('setup');
  const [activeScenario, setActiveScenario] = useState<ScenarioInput>(DEFAULT_SCENARIO);

  const [journeyData, setJourneyData] = useState<JourneyPlanResponse | null>(null);
  const [lastRequest, setLastRequest] = useState<JourneyPlanRequest | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [isApplyingWeather, setIsApplyingWeather] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const corridorMidpoint = useMemo(() => {
    if (journeyData && journeyData.sections.length > 0) {
      const mid = journeyData.sections[Math.floor(journeyData.sections.length / 2)];
      if (mid.lat != null && mid.lng != null) {
        return {
          lat: mid.lat,
          lng: mid.lng,
          label: `${mid.station_name} (${mid.station_code})`,
        };
      }
    }
    return { lat: 17.9784, lng: 79.5122, label: 'Central India Corridor' };
  }, [journeyData]);

  const handlePlanJourney = async (payload: JourneyPlanRequest) => {
    setIsLoading(true);
    setErrorMessage(null);
    setLastRequest(payload);
    try {
      const res = await apiClient.planJourney(payload);
      setJourneyData(res);
      setView('dashboard');
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Failed to plan journey.');
    } finally {
      setIsLoading(false);
    }
  };

  const handleLookupJourney = async (journeyId: string) => {
    setIsLoading(true);
    setErrorMessage(null);
    setRoleMode('passenger');
    setView('dashboard');
    try {
      const res = await apiClient.getJourney(journeyId);
      setJourneyData(res);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : `Could not load journey ${journeyId}.`);
    } finally {
      setIsLoading(false);
    }
  };

  const handleApplyAdminWeather = async (scenario: ScenarioInput) => {
    setActiveScenario(scenario);
    if (!journeyData) return;

    setIsApplyingWeather(true);
    setErrorMessage(null);
    try {
      const res = await apiClient.simulateJourney(journeyData.journey_id, {
        preset_id: scenario.preset_id,
        delay_minutes: scenario.initial_delay_minutes,
        simulate_stale: scenario.simulate_stale,
      });
      setJourneyData(res);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : 'Failed to apply weather update.');
    } finally {
      setIsApplyingWeather(false);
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
        onChangeRole={(mode) => {
          setErrorMessage(null);
          setRoleMode(mode);
        }}
        onLookupJourney={(id) => void handleLookupJourney(id)}
        onGoHome={() => {
          setErrorMessage(null);
          setRoleMode('passenger');
          setView('setup');
        }}
        showHomeLink={view === 'dashboard'}
      />

      <main className="flex-1">
        {roleMode === 'admin' ? (
          <AdminWeatherPage
            activeScenario={activeScenario}
            hasActiveJourney={Boolean(journeyData)}
            corridorMidpoint={corridorMidpoint}
            isApplying={isApplyingWeather}
            onApplyWeather={handleApplyAdminWeather}
            onSwitchToPassenger={() => setRoleMode('passenger')}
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
