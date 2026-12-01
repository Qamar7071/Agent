import { useEffect, useRef, useState } from 'react';
import { usePageMeta } from '../lib/seo.js';
import { api } from '../lib/api.js';
import { read, write } from '../lib/store.js';
import { todayIso } from '../lib/format.js';
import { defaultForm, initialProgress, reduceProgress, toPayload } from '../lib/groupPlan.js';
import { TRIP_KEY, planKey, startTrip } from '../lib/groupCompanion.js';
import GroupForm from '../components/groupplan/GroupForm.jsx';
import AgentProgress from '../components/groupplan/AgentProgress.jsx';
import PlanResult from '../components/groupplan/PlanResult.jsx';
import GroupCompanion from '../components/groupplan/GroupCompanion.jsx';
import Notice from '../components/ui/Notice.jsx';

const SAVED = 'raahi:group-plan';

/** Group trip planner for Skardu: 4-5 inputs -> live agent progress -> day cards with safety and budget. */
export default function GroupPlan() {
  usePageMeta({
    title: 'Group trip planner — Skardu',
    description: 'Plan a group trip to Skardu and Gilgit-Baltistan: a team of AI agents checks roads, weather, altitude and budget, and a critic verifies every plan.',
    path: '/group',
  });
  const [form, setForm] = useState(() => read(`${SAVED}:form`, null) || defaultForm());
  const [result, setResult] = useState(() => read(SAVED, null));
  const [progress, setProgress] = useState(null);
  const [error, setError] = useState(null);
  // Trip Companion: its own copy of the plan plus the expense log, kept on this phone.
  const [trip, setTrip] = useState(() => read(TRIP_KEY, null));
  const [companionOpen, setCompanionOpen] = useState(() => !!read(TRIP_KEY, null));
  const ctrl = useRef(null);
  const top = useRef(null);

  useEffect(() => () => ctrl.current?.abort(), []);

  const run = async () => {
    ctrl.current?.abort();
    ctrl.current = new AbortController();
    setError(null);
    setResult(null);
    setProgress(initialProgress());
    write(`${SAVED}:form`, form);
    window.scrollTo({ top: 0, behavior: 'smooth' });
    try {
      const res = await api.groupTripPlan(toPayload(form), {
        signal: ctrl.current.signal,
        onEvent: (msg) => setProgress((p) => reduceProgress(p || initialProgress(), msg.event)),
      });
      setResult(res);
      write(SAVED, res);
    } catch (e) {
      if (e.kind !== 'cancelled') setError(e.message || 'Something went wrong. Please try again.');
    } finally {
      setProgress(null);
    }
  };

  const restart = () => {
    setResult(null);
    write(SAVED, null);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const saveTrip = (t) => {
    setTrip(t);
    write(TRIP_KEY, t);
  };
  const startCompanion = () => {
    if (trip && planKey(trip.plan) === planKey(result)) {
      setCompanionOpen(true);
      return;
    }
    if (trip?.expenses.length
        && !window.confirm('Start the companion for this plan? The expenses of your current trip will be cleared.')) return;
    saveTrip(startTrip(result, todayIso()));
    setCompanionOpen(true);
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };
  const endTrip = () => {
    if (trip?.expenses.length && !window.confirm('End this trip? Its expense log will be deleted from this phone.')) return;
    saveTrip(null);
    setCompanionOpen(false);
  };
  const inCompanion = companionOpen && trip && !progress;

  return (
    <main id="main" className="mx-auto mt-16 max-w-3xl px-4 pb-16 pt-6 sm:px-6">
      <div ref={top} className="mb-5">
        <p className="eyebrow">Skardu · Gilgit-Baltistan</p>
        {inCompanion ? (
          <>
            <h1 className="mt-2 text-3xl font-bold text-ink">Trip companion</h1>
            <p className="mt-1 text-ink-700">Log what the group spends. Raahi warns at 70% and 90% of the budget and checks tomorrow’s weather, roads and costs.</p>
          </>
        ) : (
          <>
            <h1 className="mt-2 text-3xl font-bold text-ink">Plan a group trip</h1>
            <p className="mt-1 text-ink-700">Tell us five things. Raahi’s agents check roads, weather, altitude and your budget, and a critic checks the plan before you see it.</p>
          </>
        )}
      </div>

      {trip && !inCompanion && !progress && (
        <div className="mb-4">
          <Notice level="info" title="Your trip is in progress"
                  action={<button type="button" className="btn-primary" onClick={() => setCompanionOpen(true)}>Open trip companion</button>}>
            Log expenses and see tomorrow’s alerts.
          </Notice>
        </div>
      )}

      {error && (
        <div className="mb-4">
          <Notice level="warning" title="The plan couldn’t be made" action={<button type="button" className="btn-quiet" onClick={run}>Try again</button>}>
            {error}
          </Notice>
        </div>
      )}

      {progress ? (
        <div className="space-y-3">
          <AgentProgress progress={progress} />
          <button type="button" className="btn-quiet" onClick={() => ctrl.current?.abort()}>Cancel</button>
        </div>
      ) : inCompanion ? (
        <GroupCompanion trip={trip} onChange={saveTrip} onEnd={endTrip}
                        onShowPlan={() => { setResult(trip.plan); setCompanionOpen(false); window.scrollTo({ top: 0 }); }} />
      ) : result ? (
        <PlanResult result={result} onRestart={restart} onCompanion={startCompanion}
                    companionActive={!!trip && planKey(trip.plan) === planKey(result)} />
      ) : (
        <GroupForm form={form} setForm={setForm} onSubmit={run} busy={!!progress} />
      )}
    </main>
  );
}
