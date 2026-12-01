// Trip Companion for group plans: pure helpers for the companion screen on /group.
// Kept free of React so they can be unit-tested with `node --test`.

export const TRIP_KEY = 'raahi:group-trip';

export const EXPENSE_CATEGORIES = [
  { id: 'food', label: 'Food' },
  { id: 'stay', label: 'Stay' },
  { id: 'transport', label: 'Transport' },
  { id: 'activities', label: 'Activities' },
  { id: 'shopping', label: 'Shopping' },
  { id: 'other', label: 'Other' },
];

export const QUICK_AMOUNTS = [500, 1000, 2000, 5000];

// Same thresholds as backend/group_planner/companion.py (level_for).
export function levelFor(pct) {
  if (pct > 100) return 'over';
  if (pct >= 90) return 'warn90';
  if (pct >= 70) return 'warn70';
  return 'ok';
}

export const LEVEL_TEXT = {
  ok: 'Spending is fine so far.',
  warn70: '70% of the budget is used. Keep an eye on spending.',
  warn90: '90% of the budget is used. Only small spends from here.',
  over: 'You are over budget.',
};

export const LEVEL_TONE = {
  ok: { bar: 'bg-juniper-600', text: 'text-juniper-700', notice: 'info' },
  warn70: { bar: 'bg-apricot', text: 'text-ochre-700', notice: 'warning' },
  warn90: { bar: 'bg-apricot', text: 'text-ochre-700', notice: 'warning' },
  over: { bar: 'bg-brick', text: 'text-brick', notice: 'danger' },
};

/** Identifies a plan result, so the page knows whether the companion belongs to the plan on screen. */
export const planKey = (r) => (r ? JSON.stringify([r.trip, r.budget?.total, r.itinerary?.days?.length, r.meta?.ms]) : '');

/** A fresh companion for a plan result; Day 1 is the day it starts unless the plan has a date. */
export function startTrip(plan, todayIso) {
  const first = plan?.itinerary?.days?.[0]?.date;
  return { plan, start_date: first || todayIso, expenses: [], day_override: null };
}

/** Trip day (1..days) for a start date, counted in the traveller's own calendar. */
export function tripDay(startIso, days, now = new Date()) {
  if (!startIso || !days) return 1;
  const [y, m, d] = startIso.split('-').map(Number);
  const start = Date.UTC(y, m - 1, d);
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.max(1, Math.min(days, Math.floor((today - start) / 86400000) + 1));
}

/** Error text for a quick expense entry, or '' when it can be added. */
export function expenseError(amount, category) {
  const n = Number(amount);
  if (String(amount).trim() === '' || !Number.isFinite(n) || n < 1) return 'Enter the amount in rupees.';
  if (n > 10000000) return 'That amount looks too big.';
  if (!EXPENSE_CATEGORIES.some((c) => c.id === category)) return 'Pick a category.';
  return '';
}

let seq = 0;
export function newExpense(amount, category, day, note = '') {
  seq += 1;
  return { id: `${Date.now().toString(36)}-${seq}`, amount_pkr: Math.round(Number(amount)), category, day,
           note: String(note || '').trim().slice(0, 80) };
}

export const sumOf = (list) => list.reduce((s, e) => s + (Number(e.amount_pkr) || 0), 0);

/** The request body for POST /api/group/companion. */
export function companionPayload(trip, today) {
  const { plan, start_date: start, expenses } = trip;
  const t = plan.trip;
  return {
    budget_pkr: t.budget_pkr, group_size: t.group_size, kids: t.kids || 0, kid_under_5: !!t.kid_under_5,
    elders: t.elders || 0, month: t.month, start_date: start || null, tier: plan.budget?.tier || 'mid',
    plan_days: plan.itinerary.days.map((d) => ({
      day: d.day, kind: d.kind, title: String(d.title || '').slice(0, 120),
      date: null,                                   // counted from the companion's own start date
      cost: d.cost?.by_category || { food: d.cost?.group_pkr || 0 },
      places: [...new Set((d.timeline || []).map((x) => x.place_id).filter(Boolean))].slice(0, 8),
      route_id: d.travel?.route_id || null,
    })),
    expenses: expenses.map(({ amount_pkr, category, day, note }) => ({ amount_pkr, category, day, note: note || '' })),
    today,
  };
}

/** What the phone can work out with no signal: totals and the warning level (same rules as the server). */
export function offlineStatus(trip, today) {
  const budget = trip.plan.trip.budget_pkr;
  const spent = sumOf(trip.expenses);
  const pct = Math.round((spent / budget) * 1000) / 10;
  const level = levelFor(pct);
  return {
    offline: true, today, days_total: trip.plan.itinerary.days.length, budget_pkr: budget, spent_pkr: spent,
    left_pkr: budget - spent, percent_used: pct, level,
    message: LEVEL_TEXT[level] + (level === 'over' ? ` Rs ${(spent - budget).toLocaleString('en-US')} over.` : ''),
    spent_today_pkr: sumOf(trip.expenses.filter((e) => e.day === today)),
  };
}
