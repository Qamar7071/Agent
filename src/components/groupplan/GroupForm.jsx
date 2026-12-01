import { useState } from 'react';
import { Baby, ChevronDown, Minus, Plus, Users } from 'lucide-react';
import { MONTHS_SHORT } from '../../lib/format.js';
import { BUDGET_PRESETS, TRIP_TYPES, validateForm } from '../../lib/groupPlan.js';

function Stepper({ id, value, min, max, onChange, label }) {
  return (
    <div className="flex items-center gap-2">
      <button type="button" className="btn-outline h-11 w-11 px-0" aria-label={`Fewer ${label}`}
        onClick={() => onChange(Math.max(min, value - 1))} disabled={value <= min}><Minus size={16} /></button>
      <input id={id} type="number" inputMode="numeric" min={min} max={max} value={value}
        onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))}
        className="field w-20 text-center num" />
      <button type="button" className="btn-outline h-11 w-11 px-0" aria-label={`More ${label}`}
        onClick={() => onChange(Math.min(max, (Number(value) || 0) + 1))} disabled={value >= max}><Plus size={16} /></button>
    </div>
  );
}

export default function GroupForm({ form, setForm, onSubmit, busy }) {
  const [errors, setErrors] = useState({});
  const [more, setMore] = useState(false);
  const set = (k) => (v) => setForm((f) => ({ ...f, [k]: v }));

  const submit = (e) => {
    e.preventDefault();
    const errs = validateForm(form);
    setErrors(errs);
    if (!Object.keys(errs).length) onSubmit();
  };
  const Err = ({ k }) => (errors[k] ? <p className="mt-1 text-sm text-brick" role="alert">{errors[k]}</p> : null);

  return (
    <form onSubmit={submit} noValidate className="card space-y-6 p-5 sm:p-6">
      <div>
        <label className="field-label" htmlFor="g-size">How many people?</label>
        <Stepper id="g-size" label="people" value={form.group_size} min={1} max={30} onChange={set('group_size')} />
        <Err k="group_size" />
      </div>

      <div>
        <label className="field-label" htmlFor="g-budget">Total budget for the whole group (PKR)</label>
        <input id="g-budget" type="number" inputMode="numeric" min={5000} step={1000} className="field num"
          value={form.budget_pkr} onChange={(e) => set('budget_pkr')(e.target.value === '' ? '' : Number(e.target.value))} />
        <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="Quick budgets">
          {BUDGET_PRESETS.map((b) => (
            <button key={b} type="button" className="chip num" aria-pressed={Number(form.budget_pkr) === b}
              onClick={() => set('budget_pkr')(b)}>Rs {b.toLocaleString('en-US')}</button>
          ))}
        </div>
        <Err k="budget_pkr" />
      </div>

      <fieldset>
        <legend className="field-label">Which month?</legend>
        <div className="grid grid-cols-6 gap-2 sm:grid-cols-12">
          {MONTHS_SHORT.map((m, i) => (
            <button key={m} type="button" className="chip justify-center px-0" aria-pressed={Number(form.month) === i + 1}
              onClick={() => set('month')(i + 1)}>{m}</button>
          ))}
        </div>
        <Err k="month" />
      </fieldset>

      <fieldset>
        <legend className="field-label">What kind of trip?</legend>
        <div className="grid gap-2 sm:grid-cols-3">
          {TRIP_TYPES.map((t) => (
            <button key={t.id} type="button" aria-pressed={form.trip_type === t.id} onClick={() => set('trip_type')(t.id)}
              className={`rounded-xl border p-3 text-left transition ${form.trip_type === t.id
                ? 'border-juniper bg-juniper text-on-juniper' : 'border-limestone-400 bg-paper hover:border-juniper-600'}`}>
              <span className="block font-semibold">{t.label}</span>
              <span className={`block text-sm ${form.trip_type === t.id ? 'opacity-90' : 'text-ink-600'}`}>{t.hint}</span>
            </button>
          ))}
        </div>
        <Err k="trip_type" />
      </fieldset>

      <fieldset className="rounded-xl border border-limestone-300 p-4">
        <legend className="px-1 text-sm font-semibold text-ink-700">Children or elders? (optional)</legend>
        <div className="grid gap-4 sm:grid-cols-3">
          <div>
            <label className="field-label" htmlFor="g-kids"><Users size={14} className="mr-1 inline" />Children (under 12)</label>
            <Stepper id="g-kids" label="children" value={form.kids} min={0} max={20} onChange={set('kids')} />
          </div>
          <div>
            <label className="field-label" htmlFor="g-elders">Elders (60+)</label>
            <Stepper id="g-elders" label="elders" value={form.elders} min={0} max={20} onChange={set('elders')} />
          </div>
          <label className="flex items-center gap-2 self-end pb-3 text-sm font-semibold text-ink-700">
            <input type="checkbox" className="h-5 w-5 accent-[rgb(var(--c-juniper))]" checked={form.kid_under_5}
              onChange={(e) => set('kid_under_5')(e.target.checked)} />
            <Baby size={16} /> A child under 5
          </label>
        </div>
        <Err k="kids" />
      </fieldset>

      <div>
        <button type="button" className="btn-quiet" aria-expanded={more} onClick={() => setMore((m) => !m)}>
          <ChevronDown size={16} className={more ? 'rotate-180' : ''} /> More options (days, start city, transport)
        </button>
        {more && (
          <div className="mt-3 grid gap-4 sm:grid-cols-3">
            <div>
              <label className="field-label" htmlFor="g-days">Days</label>
              <input id="g-days" type="number" min={2} max={14} className="field num" value={form.days}
                onChange={(e) => set('days')(e.target.value === '' ? '' : Number(e.target.value))} />
              <Err k="days" />
            </div>
            <div>
              <label className="field-label" htmlFor="g-origin">Starting from</label>
              <select id="g-origin" className="field" value={form.origin} onChange={(e) => set('origin')(e.target.value)}>
                <option>Islamabad</option><option>Gilgit</option>
              </select>
            </div>
            <div>
              <label className="field-label" htmlFor="g-transport">Getting to Skardu</label>
              <select id="g-transport" className="field" value={form.transport} onChange={(e) => set('transport')(e.target.value)}>
                <option value="auto">Let Raahi choose</option><option value="flight">Fly</option><option value="road">By road</option>
              </select>
            </div>
          </div>
        )}
      </div>

      <button type="submit" className="btn-accent w-full rounded-full text-base" disabled={busy}>
        {busy ? 'Agents are planning…' : 'Plan my group trip'}
      </button>
    </form>
  );
}
