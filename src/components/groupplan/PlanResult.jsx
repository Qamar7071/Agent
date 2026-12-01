import { useState } from 'react';
import { AlertTriangle, CheckCircle2, ChevronDown, Clock, Mountain, Phone, ShieldCheck, Truck, Utensils, XCircle } from 'lucide-react';
import { MONTHS, dayLabel, pkr } from '../../lib/format.js';
import { DAY_RISK_TONE, SAFETY_TONE, budgetStatusText, hoursText } from '../../lib/groupPlan.js';

function SafetyScore({ safety }) {
  const tone = SAFETY_TONE[safety.badge?.level] || SAFETY_TONE.caution;
  return (
    <div className={`rounded-2xl border-2 ${tone.ring} ${tone.bg} p-4`}>
      <p className="text-xs font-bold uppercase tracking-wider text-ink-600">Safety score</p>
      <p className={`mt-1 text-4xl font-bold num ${tone.text}`}>{safety.score ?? '—'}<span className="text-lg text-ink-600">/100</span></p>
      <p className={`mt-1 flex items-center gap-1.5 font-semibold ${tone.text}`}><ShieldCheck size={16} aria-hidden="true" />{safety.badge?.label}</p>
    </div>
  );
}

function BudgetSummary({ budget, people, days }) {
  const pct = Math.min(100, budget.percent_of_budget || 0);
  const over = budget.status === 'over';
  return (
    <div className="rounded-2xl border border-limestone-300 bg-paper p-4">
      <p className="text-xs font-bold uppercase tracking-wider text-ink-600">Budget summary</p>
      <p className="mt-1 text-2xl font-bold num text-ink">{pkr(budget.total)} <span className="text-sm font-medium text-ink-600">total, estimate</span></p>
      <div className="mt-2 h-2 rounded-full bg-limestone-200" aria-hidden="true">
        <div className={`h-2 rounded-full ${over ? 'bg-brick' : pct >= 90 ? 'bg-apricot' : 'bg-juniper-600'}`} style={{ width: `${pct}%` }} />
      </div>
      <p className={`mt-1 text-sm font-semibold ${over ? 'text-brick' : 'text-juniper-700'}`}>
        {budgetStatusText(budget)} · {budget.percent_of_budget}% of {pkr(budget.budget)}
      </p>
      <dl className="mt-2 grid grid-cols-3 gap-2 text-sm">
        <div><dt className="text-ink-600">Per person</dt><dd className="font-semibold num">{pkr(budget.per_person)}</dd></div>
        <div><dt className="text-ink-600">Per day</dt><dd className="font-semibold num">{pkr(budget.per_day)}</dd></div>
        <div><dt className="text-ink-600">Daily limit</dt><dd className="font-semibold num">{pkr(budget.daily_limit)}</dd></div>
      </dl>
      <p className="mt-2 text-xs text-ink-600">{people} people · {days} days · {budget.mode === 'flight' ? 'flying' : budget.by_bus ? 'by coach' : 'by road'} · {budget.tier} rooms</p>
    </div>
  );
}

function Checklist({ critic }) {
  return (
    <section className="card p-4" aria-labelledby="gp-critic">
      <h2 id="gp-critic" className="font-bold text-ink">Critic’s checklist
        <span className="ml-2 text-sm font-medium text-ink-600">{critic.iterations ? `${critic.iterations} revision(s)` : 'first draft'}</span>
      </h2>
      <ul className="mt-3 space-y-2">
        {critic.checks.map((c) => (
          <li key={c.id} className="flex gap-2 text-sm">
            {c.passed ? <CheckCircle2 size={18} className="mt-0.5 shrink-0 text-juniper-600" aria-label="passed" />
              : c.severity === 'warning' ? <AlertTriangle size={18} className="mt-0.5 shrink-0 text-ochre-700" aria-label="warning" />
                : <XCircle size={18} className="mt-0.5 shrink-0 text-brick" aria-label="failed" />}
            <span><strong className="text-ink">{c.label}.</strong> <span className="text-ink-700">{c.detail}</span></span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function DayCard({ d }) {
  return (
    <article className="card overflow-hidden">
      <header className="flex items-start justify-between gap-3 border-b border-limestone-300 p-4">
        <div className="min-w-0">
          <p className="text-xs font-bold uppercase tracking-wider text-ochre-700">Day {d.day}{d.date ? ` · ${dayLabel(d.date)}` : ''}</p>
          <h3 className="mt-0.5 text-lg font-bold text-ink">{d.title}</h3>
          <p className="text-sm text-ink-700">{d.summary}</p>
        </div>
        <span className={`badge shrink-0 rounded-full px-2.5 py-1 text-xs font-semibold ${DAY_RISK_TONE[d.safety.level] || DAY_RISK_TONE.low}`}>{d.safety.label}</span>
      </header>
      <div className="space-y-3 p-4">
        {d.travel && d.kind === 'travel' && d.travel.hours && (
          <p className="flex items-center gap-2 text-sm text-ink-700"><Truck size={16} aria-hidden="true" />About {d.travel.hours[0]}–{d.travel.hours[1]} hours on the road{d.overnight ? `, overnight in ${d.overnight}` : ''}.</p>
        )}
        {d.timeline.length > 0 && (
          <ol className="space-y-2">
            {d.timeline.map((t) => (
              <li key={t.place_id} className="rounded-xl bg-limestone-200/60 p-3">
                <p className="flex flex-wrap items-center gap-x-2 text-sm">
                  <span className="font-bold num text-juniper-700"><Clock size={14} className="mr-1 inline" aria-hidden="true" />{t.start}–{t.end}</span>
                  <span className="font-semibold text-ink">{t.name}</span>
                  {t.jeep && <span className="text-xs text-ochre-700">jeep</span>}
                  {t.altitude_m >= 3500 && <span className="text-xs text-brick"><Mountain size={12} className="mr-0.5 inline" aria-hidden="true" />{t.altitude_m.toLocaleString('en-US')} m</span>}
                </p>
                <p className="text-xs text-ink-600">{hoursText(t.duration_h)} there{t.travel_h ? ` · ${hoursText(t.travel_h)} each way` : ''}{t.best_time ? ` · best: ${t.best_time}` : ''}</p>
                {(t.tip || t.note) && <p className="mt-1 text-sm text-ink-700">{t.tip || t.note}</p>}
              </li>
            ))}
          </ol>
        )}
        {d.safety.notes?.length > 0 && (
          <ul className="space-y-1 text-sm text-ochre-700">{d.safety.notes.map((n) => <li key={n} className="flex gap-1.5"><AlertTriangle size={14} className="mt-0.5 shrink-0" aria-hidden="true" />{n}</li>)}</ul>
        )}
        {d.meals?.[0] && <p className="flex gap-2 text-sm text-ink-700"><Utensils size={15} className="mt-0.5 shrink-0" aria-hidden="true" />{d.meals[0]}</p>}
        {d.tip && <p className="text-sm text-ink-600">💡 {d.tip}</p>}
      </div>
      <footer className="flex justify-between border-t border-limestone-300 px-4 py-2 text-sm">
        <span className="text-ink-600">Estimated cost</span>
        <span className="font-semibold num text-ink">{pkr(d.cost.group_pkr)} <span className="font-normal text-ink-600">({pkr(d.cost.per_person_pkr)} each)</span></span>
      </footer>
    </article>
  );
}

function Fold({ title, children, open: start = false }) {
  const [open, setOpen] = useState(start);
  return (
    <section className="card">
      <button type="button" className="flex w-full items-center justify-between p-4 text-left font-bold text-ink" aria-expanded={open}
        onClick={() => setOpen((o) => !o)}>{title}<ChevronDown size={18} className={open ? 'rotate-180' : ''} aria-hidden="true" /></button>
      {open && <div className="border-t border-limestone-300 p-4 text-sm text-ink-700">{children}</div>}
    </section>
  );
}

export default function PlanResult({ result, onRestart, onCompanion, companionActive = false }) {
  const { trip, safety, budget, itinerary, critic } = result;
  return (
    <div className="space-y-5">
      <div className="grid gap-3 sm:grid-cols-2">
        <SafetyScore safety={safety} />
        <BudgetSummary budget={budget} people={trip.group_size} days={trip.days} />
      </div>

      {budget.changed_to_fit && (
        <p className="rounded-xl bg-juniper-50 p-3 text-sm text-juniper-700">To fit your budget Raahi chose: <strong>{budget.changed_to_fit.toLowerCase()}</strong>.</p>
      )}
      {budget.alternatives?.length > 0 && (
        <section className="card p-4" aria-labelledby="gp-alt">
          <h2 id="gp-alt" className="font-bold text-ink">Cheaper options (priced by the Budget agent)</h2>
          <ul className="mt-2 space-y-1 text-sm">
            {budget.alternatives.map((a) => (
              <li key={a.label} className="flex justify-between gap-3">
                <span>{a.label}{a.days !== trip.days ? ' — changes your days' : ''}</span>
                <span className={`font-semibold num ${a.fits ? 'text-juniper-700' : 'text-ink-700'}`}>{pkr(a.total)}{a.fits ? ' ✓ fits' : ''}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {safety.risks?.length > 0 && (
        <section className="rounded-2xl border border-apricot bg-apricot-100 p-4" aria-labelledby="gp-risk">
          <h2 id="gp-risk" className="flex items-center gap-2 font-bold text-ink"><AlertTriangle size={18} aria-hidden="true" />Before you travel</h2>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-ink-700">
            {[...safety.risks, ...(safety.advice || [])].slice(0, 7).map((r) => <li key={r}>{r}</li>)}
          </ul>
          {budget.safer_option && (
            <p className="mt-2 text-sm text-ink-700"><strong>Safer this month:</strong> fly instead — about {pkr(budget.safer_option.total)} for the group{budget.safer_option.fits ? ', and it fits your budget' : ''}.</p>
          )}
          {safety.vetoes?.length > 0 && (
            <p className="mt-2 text-sm text-ink-700"><strong>Left out for safety:</strong> {safety.vetoes.map((v) => `${v.name} (${v.why})`).join('; ')}</p>
          )}
        </section>
      )}

      <Checklist critic={critic} />

      <section aria-labelledby="gp-days" className="space-y-3">
        <h2 id="gp-days" className="text-xl font-bold text-ink">Your {trip.days}-day plan for {MONTHS[trip.month - 1]}</h2>
        {itinerary.days.map((d) => <DayCard key={d.day} d={d} />)}
        {itinerary.unscheduled?.length > 0 && (
          <p className="text-sm text-ink-600">If you have more time: {itinerary.unscheduled.map((u) => u.name).join(', ')}.</p>
        )}
      </section>

      <Fold title="Do’s and don’ts in Baltistan" open>
        <div className="grid gap-4 sm:grid-cols-2">
          <ul className="list-disc space-y-1 pl-5">{result.culture.dos.map((x) => <li key={x}>{x}</li>)}</ul>
          <ul className="list-disc space-y-1 pl-5">{result.culture.donts.map((x) => <li key={x}>{x}</li>)}</ul>
        </div>
      </Fold>
      <Fold title="What to pack">
        <ul className="grid list-disc gap-1 pl-5 sm:grid-cols-2">{safety.packing.map((x) => <li key={x}>{x}</li>)}</ul>
      </Fold>
      <Fold title="Emergency numbers and hospitals">
        <ul className="space-y-1">
          {safety.emergency?.numbers?.map((n) => (
            <li key={n.number}><a className="font-semibold text-juniper-700" href={`tel:${n.number}`}><Phone size={14} className="mr-1 inline" aria-hidden="true" />{n.number}</a> {n.name}</li>
          ))}
          {safety.emergency?.hospitals?.map((h) => <li key={h.name}>{h.name} — {h.note}</li>)}
        </ul>
      </Fold>
      <Fold title="How this plan was made">
        <p>Plan by: {result.plan.source === 'ai' ? `AI (${result.plan.model})` : 'Raahi’s built-in rules'}. Steps the agents ran:</p>
        <ol className="mt-2 list-decimal space-y-0.5 pl-5">
          {result.plan.steps.map((s) => <li key={s.id + s.label}>{s.label} — {s.agent}{s.ok ? '' : ` (failed: ${s.error})`}{s.fallback ? ' (fallback data)' : ''}</li>)}
        </ol>
        <p className="mt-2">Costs are estimates from Raahi’s cost model, calculated by Python, not quotes. {result.meta.todo_verify_fields} knowledge-base values are still marked “to verify”.</p>
        {budget.unknown_costs?.length > 0 && <p className="mt-1">Not included: {budget.unknown_costs.join('; ')}.</p>}
      </Fold>

      <div className="flex flex-wrap gap-2">
        {onCompanion && (
          <button type="button" className="btn-primary" onClick={onCompanion}>{companionActive ? 'Open trip companion' : 'Start trip companion'}</button>
        )}
        <button type="button" className="btn-outline" onClick={onRestart}>Plan another trip</button>
        <button type="button" className="btn-quiet" onClick={() => window.print()}>Print</button>
      </div>
    </div>
  );
}
