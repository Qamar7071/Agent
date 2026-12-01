import { Check, Loader2, X } from 'lucide-react';
import { AGENTS } from '../../lib/groupPlan.js';

/** Live view of the agents while the plan is being made ("Checking roads…"). */
export default function AgentProgress({ progress }) {
  return (
    <section className="card p-5 sm:p-6" aria-labelledby="gp-progress">
      <h2 id="gp-progress" className="text-lg font-bold text-ink">Your travel team is working</h2>
      <p className="mt-1 flex items-center gap-2 text-juniper-700" role="status" aria-live="polite">
        <Loader2 size={16} className="animate-spin" aria-hidden="true" /> {progress.current}
      </p>
      <ol className="mt-4 grid gap-2 sm:grid-cols-2">
        {AGENTS.map((a) => {
          const st = progress.agents[a.id];
          return (
            <li key={a.id} className={`flex items-center gap-3 rounded-xl border px-3 py-2 ${st === 'running'
              ? 'border-juniper-600 bg-juniper-50' : 'border-limestone-300'}`}>
              <span className="grid h-7 w-7 place-items-center rounded-full bg-limestone-200" aria-hidden="true">
                {st === 'done' ? <Check size={15} className="text-juniper-700" />
                  : st === 'running' ? <Loader2 size={15} className="animate-spin text-juniper-700" />
                    : st === 'failed' ? <X size={15} className="text-brick" /> : <span className="h-2 w-2 rounded-full bg-limestone-400" />}
              </span>
              <span className="min-w-0">
                <span className="block text-sm font-semibold text-ink">{a.name}</span>
                <span className="block truncate text-xs text-ink-600">{a.job}</span>
              </span>
              <span className="sr-only">{st || 'waiting'}</span>
            </li>
          );
        })}
      </ol>
      {progress.revisions > 0 && (
        <p className="mt-3 text-sm text-ochre-700">The Critic found something to fix — revision {progress.revisions} of 2.</p>
      )}
    </section>
  );
}
