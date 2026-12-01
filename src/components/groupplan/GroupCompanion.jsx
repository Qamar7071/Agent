import { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, ChevronLeft, ChevronRight, CloudSun, Lightbulb, Mountain, Phone, Plane, Plus, Trash2, Truck, WifiOff } from 'lucide-react';
import { api } from '../../lib/api.js';
import { dayLabel, pkr, todayIso } from '../../lib/format.js';
import {
  EXPENSE_CATEGORIES, LEVEL_TONE, QUICK_AMOUNTS, companionPayload, expenseError, newExpense, offlineStatus, sumOf, tripDay,
} from '../../lib/groupCompanion.js';
import Notice from '../ui/Notice.jsx';

const CAT_LABEL = Object.fromEntries(EXPENSE_CATEGORIES.map((c) => [c.id, c.label]));
const ALERT_ICON = { weather: CloudSun, road: Truck, flight: Plane, altitude: Mountain };

function StatusCard({ s }) {
  const tone = LEVEL_TONE[s.level] || LEVEL_TONE.ok;
  const pct = Math.min(100, Math.max(0, s.percent_used));
  return (
    <section className="rounded-2xl border border-limestone-300 bg-paper p-4" aria-labelledby="gc-status">
      <h2 id="gc-status" className="text-xs font-bold uppercase tracking-wider text-ink-600">Spent so far</h2>
      <p className="mt-1 text-3xl font-bold num text-ink">{pkr(s.spent_pkr)}
        <span className="text-base font-medium text-ink-600"> of {pkr(s.budget_pkr)}</span>
      </p>
      <div className="relative mt-2 h-3 rounded-full bg-limestone-200" role="progressbar" aria-valuemin={0} aria-valuemax={100}
           aria-valuenow={Math.round(pct)} aria-label="Budget used">
        <div className={`h-3 rounded-full ${tone.bar}`} style={{ width: `${pct}%` }} />
        <span className="absolute top-0 h-3 w-px bg-ink/40" style={{ left: '70%' }} aria-hidden="true" />
        <span className="absolute top-0 h-3 w-px bg-ink/40" style={{ left: '90%' }} aria-hidden="true" />
      </div>
      <p className={`mt-1 text-sm font-semibold ${tone.text}`}>{s.percent_used}% used · {s.left_pkr >= 0 ? `${pkr(s.left_pkr)} left` : `${pkr(-s.left_pkr)} over`}</p>
      {s.projected_total_pkr != null && (
        <dl className="mt-3 grid grid-cols-2 gap-2 text-sm">
          <div>
            <dt className="text-ink-600">If you follow the plan</dt>
            <dd className={`font-semibold num ${s.on_track ? 'text-juniper-700' : 'text-brick'}`}>
              {s.on_track ? `${pkr(s.projected_left_pkr)} spare` : `${pkr(-s.projected_left_pkr)} over`}
            </dd>
          </div>
          <div>
            <dt className="text-ink-600">Each day after today</dt>
            <dd className="font-semibold num">{s.per_day_after_today_pkr == null ? 'Last day' : pkr(Math.max(0, s.per_day_after_today_pkr))}</dd>
          </div>
        </dl>
      )}
    </section>
  );
}

function AddExpense({ day, onAdd }) {
  const [amount, setAmount] = useState('');
  const [category, setCategory] = useState('food');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const submit = (e) => {
    e.preventDefault();
    const err = expenseError(amount, category);
    setError(err);
    if (err) return;
    onAdd(newExpense(amount, category, day, note));
    setAmount('');
    setNote('');
  };
  return (
    <form className="card space-y-3 p-4" onSubmit={submit} aria-labelledby="gc-add">
      <h2 id="gc-add" className="font-bold text-ink">Add an expense <span className="text-sm font-medium text-ink-600">· Day {day}</span></h2>
      <div>
        <label htmlFor="gc-amount" className="field-label">Amount (Rs)</label>
        <input id="gc-amount" className="field num" inputMode="numeric" pattern="[0-9]*" autoComplete="off" placeholder="e.g. 2500"
               value={amount} onChange={(e) => setAmount(e.target.value.replace(/[^\d]/g, ''))}
               aria-invalid={!!error} aria-describedby={error ? 'gc-amount-err' : undefined} />
        <div className="mt-2 flex flex-wrap gap-2">
          {QUICK_AMOUNTS.map((a) => (
            <button key={a} type="button" className="chip" onClick={() => setAmount(String((Number(amount) || 0) + a))}>+{a.toLocaleString('en-US')}</button>
          ))}
        </div>
      </div>
      <fieldset>
        <legend className="field-label">Category</legend>
        <div className="flex flex-wrap gap-2">
          {EXPENSE_CATEGORIES.map((c) => (
            <button key={c.id} type="button" aria-pressed={category === c.id} onClick={() => setCategory(c.id)}
                    className={`chip ${category === c.id ? 'border-juniper-600 bg-juniper-50 font-semibold text-juniper-700' : ''}`}>
              {c.label}
            </button>
          ))}
        </div>
      </fieldset>
      <div>
        <label htmlFor="gc-note" className="field-label">Note (optional)</label>
        <input id="gc-note" className="field" maxLength={80} placeholder="e.g. lunch in Shigar" value={note} onChange={(e) => setNote(e.target.value)} />
      </div>
      {error && <p id="gc-amount-err" className="text-sm font-semibold text-brick">{error}</p>}
      <button type="submit" className="btn-primary w-full sm:w-auto"><Plus size={16} aria-hidden="true" />Add expense</button>
    </form>
  );
}

function ExpenseList({ list, day, onRemove }) {
  if (!list.length) return <p className="text-sm text-ink-600">Nothing logged for Day {day} yet.</p>;
  return (
    <ul className="divide-y divide-limestone-200">
      {list.map((e) => (
        <li key={e.id} className="flex items-center justify-between gap-3 py-2 text-sm">
          <span className="min-w-0"><strong className="text-ink">{CAT_LABEL[e.category]}</strong>{e.note ? <span className="text-ink-600"> · {e.note}</span> : null}</span>
          <span className="flex items-center gap-2">
            <span className="font-semibold num">{pkr(e.amount_pkr)}</span>
            <button type="button" className="btn-quiet p-1" onClick={() => onRemove(e.id)} aria-label={`Delete ${CAT_LABEL[e.category]} ${pkr(e.amount_pkr)}`}>
              <Trash2 size={16} aria-hidden="true" />
            </button>
          </span>
        </li>
      ))}
    </ul>
  );
}

function Tomorrow({ s }) {
  const t = s.tomorrow;
  if (!t) {
    return <section className="card p-4"><h2 className="font-bold text-ink">Last day</h2><p className="mt-1 text-sm text-ink-700">Safe travels home. Keep the emergency numbers handy until you arrive.</p></section>;
  }
  return (
    <section className="card space-y-3 p-4" aria-labelledby="gc-tomorrow">
      <div>
        <h2 id="gc-tomorrow" className="font-bold text-ink">Tomorrow · Day {t.day}{t.date ? ` · ${dayLabel(t.date)}` : ''}</h2>
        <p className="text-sm text-ink-700">{t.title} · plan for food and activities about {pkr(t.planned_daily_pkr)}</p>
      </div>
      {s.alerts?.length > 0 && (
        <div className="space-y-2">
          {s.alerts.map((a, i) => {
            const Icon = ALERT_ICON[a.type] || AlertTriangle;
            return (
              <Notice key={`${a.type}-${i}`} level={a.level} title={<span className="inline-flex items-center gap-1.5"><Icon size={15} aria-hidden="true" />{a.text}</span>}>
                {a.details?.length > 0 && <ul className="list-disc pl-5">{a.details.map((d) => <li key={d}>{d}</li>)}</ul>}
                <p className="mt-1 text-xs text-ink-600">{a.live ? 'Live' : 'Typical'} · {a.source}</p>
              </Notice>
            );
          })}
        </div>
      )}
      {s.suggestions?.length > 0 && (
        <div>
          <h3 className="flex items-center gap-1.5 font-semibold text-ink"><Lightbulb size={16} aria-hidden="true" />{s.on_track ? 'Budget' : 'To stay on budget tomorrow'}</h3>
          <ul className="mt-1 space-y-1.5 text-sm">
            {s.suggestions.map((x) => (
              <li key={x.kind + x.text} className="flex justify-between gap-3">
                <span className="text-ink-700">{x.text}</span>
                {x.saving_pkr > 0 && <span className="shrink-0 font-semibold num text-juniper-700">save ~{pkr(x.saving_pkr)}{x.unverified ? '*' : ''}</span>}
              </li>
            ))}
          </ul>
          {s.gap_after_savings_pkr > 0 && (
            <p className="mt-2 text-sm text-brick">Even with these changes you would be about {pkr(s.gap_after_savings_pkr)} over. Talk as a group about cutting a paid activity or a night.</p>
          )}
          {s.suggestions.some((x) => x.unverified) && <p className="mt-1 text-xs text-ink-600">* estimate from values not verified yet</p>}
        </div>
      )}
    </section>
  );
}

function ByCategory({ rows }) {
  return (
    <table className="w-full text-sm">
      <thead><tr className="text-left text-ink-600"><th className="py-1 font-medium">Category</th><th className="py-1 text-right font-medium">Spent</th><th className="py-1 text-right font-medium">Planned</th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.category} className="border-t border-limestone-200">
            <td className="py-1">{CAT_LABEL[r.category]}</td>
            <td className={`py-1 text-right num ${r.planned_pkr != null && r.spent_pkr > r.planned_pkr ? 'font-semibold text-brick' : ''}`}>{pkr(r.spent_pkr)}</td>
            <td className="py-1 text-right num text-ink-600">{r.planned_pkr == null ? '—' : pkr(r.planned_pkr)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Trip Companion: log expenses, see spending vs budget, tomorrow's alerts and how to stay on budget. */
export default function GroupCompanion({ trip, onChange, onShowPlan, onEnd }) {
  const days = trip.plan.itinerary.days.length;
  // A day picked by hand counts only on the calendar day it was picked; after that the date decides.
  const picked = trip.day_override?.on === todayIso() ? trip.day_override.day : null;
  const today = picked || tripDay(trip.start_date, days);
  const [status, setStatus] = useState(null);
  const [loading, setLoading] = useState(false);
  const [offline, setOffline] = useState(false);
  const ctrl = useRef(null);
  const key = JSON.stringify([trip.start_date, today, trip.expenses.map((e) => e.id)]);

  useEffect(() => {
    const timer = setTimeout(async () => {
      ctrl.current?.abort();
      ctrl.current = new AbortController();
      setLoading(true);
      try {
        setStatus(await api.groupTripCompanion(companionPayload(trip, today), { signal: ctrl.current.signal }));
        setOffline(false);
      } catch (e) {
        if (e.kind !== 'cancelled') setOffline(true);
      } finally {
        setLoading(false);
      }
    }, 350);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => () => ctrl.current?.abort(), []);

  // Totals always come from the phone (instant, and they work offline); projection, tips and alerts from the server.
  const local = useMemo(() => offlineStatus(trip, today), [trip, today]);
  const s = { ...(!offline && status ? status : {}), ...local };
  const todays = trip.expenses.filter((e) => e.day === today);
  const setDay = (d) => onChange({ ...trip, day_override: { day: Math.max(1, Math.min(days, d)), on: todayIso() } });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1" role="group" aria-label="Trip day">
          <button type="button" className="btn-quiet p-2" onClick={() => setDay(today - 1)} disabled={today <= 1} aria-label="Previous day"><ChevronLeft size={18} aria-hidden="true" /></button>
          <p className="min-w-[7rem] text-center font-bold text-ink" aria-live="polite">Day {today} of {days}</p>
          <button type="button" className="btn-quiet p-2" onClick={() => setDay(today + 1)} disabled={today >= days} aria-label="Next day"><ChevronRight size={18} aria-hidden="true" /></button>
        </div>
        <label className="flex items-center gap-2 text-sm text-ink-700">
          Day 1 was
          <input type="date" className="field w-auto py-1" value={trip.start_date || ''}
                 onChange={(e) => e.target.value && onChange({ ...trip, start_date: e.target.value, day_override: null })} />
        </label>
      </div>

      {offline && (
        <Notice level="info" title={<span className="inline-flex items-center gap-1.5"><WifiOff size={15} aria-hidden="true" />No connection</span>}>
          Your expenses are saved on this phone. Totals are worked out here; tomorrow’s alerts and tips come back when you are online.
        </Notice>
      )}
      {s.level !== 'ok' && (
        <Notice level={LEVEL_TONE[s.level].notice} title={s.message}>
          {s.level === 'over' ? 'See the tips for tomorrow below.' : 'Check the tips for tomorrow to keep the trip on budget.'}
        </Notice>
      )}

      <StatusCard s={s} />
      <AddExpense day={today} onAdd={(e) => onChange({ ...trip, expenses: [...trip.expenses, e] })} />

      <section className="card p-4" aria-labelledby="gc-today">
        <h2 id="gc-today" className="flex justify-between font-bold text-ink"><span>Day {today} expenses</span><span className="num">{pkr(sumOf(todays))}</span></h2>
        <div className="mt-2"><ExpenseList list={todays} day={today} onRemove={(id) => onChange({ ...trip, expenses: trip.expenses.filter((e) => e.id !== id) })} /></div>
      </section>

      {status && !offline ? <Tomorrow s={status} /> : loading ? <p className="text-sm text-ink-600" aria-live="polite">Checking tomorrow’s weather and roads…</p> : null}

      {status?.by_category && !offline && (
        <section className="card p-4" aria-labelledby="gc-cats">
          <h2 id="gc-cats" className="font-bold text-ink">Spent vs plan</h2>
          <div className="mt-2"><ByCategory rows={status.by_category} /></div>
        </section>
      )}

      {status?.emergency && (
        <section className="card p-4 text-sm" aria-labelledby="gc-sos">
          <h2 id="gc-sos" className="font-bold text-ink">Emergency</h2>
          <ul className="mt-1 flex flex-wrap gap-x-4 gap-y-1">
            {status.emergency.map((n) => (
              <li key={n.number}><a className="font-semibold text-juniper-700" href={`tel:${n.number}`}><Phone size={14} className="mr-1 inline" aria-hidden="true" />{n.number}</a> {n.name}</li>
            ))}
          </ul>
        </section>
      )}
      {status?.notes && <p className="text-xs text-ink-600">{status.notes.join(' ')}</p>}

      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn-outline" onClick={onShowPlan}>See the plan</button>
        <button type="button" className="btn-quiet" onClick={onEnd}>End trip</button>
      </div>
    </div>
  );
}
