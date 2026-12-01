// Group trip planner (Skardu / Gilgit-Baltistan): pure helpers for the /group page.
// Kept free of React so they can be unit-tested with `node --test`.

export const AGENTS = [
  { id: 'manager', name: 'Manager', job: 'Plans the steps' },
  { id: 'places', name: 'Places', job: 'Picks places for the month and group' },
  { id: 'safety', name: 'Safety & Health', job: 'Roads, weather, altitude' },
  { id: 'activities', name: 'Activities & Food', job: 'Local food and etiquette' },
  { id: 'trip_type', name: 'Trip type', job: 'Pace for family, couple or friends' },
  { id: 'budget', name: 'Budget', job: 'Prices it with Python' },
  { id: 'critic', name: 'Critic', job: 'Checks the plan' },
  { id: 'writer', name: 'Writer', job: 'Writes your day cards' },
];

export const TRIP_TYPES = [
  { id: 'family', label: 'Family', hint: 'Relaxed pace, easy places' },
  { id: 'couple', label: 'Couple', hint: 'Scenic lakes and sunsets' },
  { id: 'friends', label: 'Friends', hint: 'Early starts, adventure' },
];

export const BUDGET_PRESETS = [60000, 150000, 300000, 600000];

export function defaultForm(month = new Date().getMonth() + 1) {
  return { group_size: 4, budget_pkr: 150000, month, trip_type: 'friends', kids: 0, kid_under_5: false, elders: 0,
           days: 5, origin: 'Islamabad', transport: 'auto' };
}

/** Field errors in plain words; an empty object means the form can be sent. */
export function validateForm(f) {
  const e = {};
  const size = Number(f.group_size);
  if (!Number.isInteger(size) || size < 1 || size > 30) e.group_size = 'Group size must be between 1 and 30.';
  const budget = Number(f.budget_pkr);
  if (!Number.isFinite(budget) || budget < 5000) e.budget_pkr = 'Enter a total budget of at least Rs 5,000.';
  if (!(Number(f.month) >= 1 && Number(f.month) <= 12)) e.month = 'Pick a month.';
  if (!TRIP_TYPES.some((t) => t.id === f.trip_type)) e.trip_type = 'Pick a trip type.';
  const kids = Number(f.kids) || 0;
  const elders = Number(f.elders) || 0;
  if (kids < 0 || elders < 0) e.kids = 'Counts can’t be negative.';
  else if (kids + elders > size) e.kids = 'Children and elders are part of the group, so together they can’t be more than the group size.';
  const days = Number(f.days);
  if (!Number.isInteger(days) || days < 2 || days > 14) e.days = 'Days must be between 2 and 14.';
  return e;
}

/** The request body the API expects. */
export function toPayload(f) {
  const kids = Math.max(Number(f.kids) || 0, f.kid_under_5 ? 1 : 0);
  return {
    group_size: Number(f.group_size), budget_pkr: Math.round(Number(f.budget_pkr)), month: Number(f.month),
    trip_type: f.trip_type, kids, kid_under_5: !!f.kid_under_5, elders: Number(f.elders) || 0,
    days: Number(f.days) || 5, origin: f.origin || 'Islamabad', transport: f.transport || 'auto',
  };
}

export function initialProgress() {
  return { current: 'Starting…', agents: {}, steps: [], critic: [], revisions: 0, done: false };
}

/** Fold one streamed event from /api/group/plan into the progress state (never mutates). */
export function reduceProgress(state, ev) {
  if (!ev || typeof ev !== 'object') return state;
  const agents = { ...state.agents };
  switch (ev.type) {
    case 'stage': {
      if (ev.stage === 'manager') agents.manager = 'running';
      if (ev.stage === 'critic') agents.critic = 'running';
      if (ev.stage === 'writer') agents.writer = 'running';
      return { ...state, agents, current: ev.label || state.current,
               revisions: ev.stage === 'revise' ? state.revisions + 1 : state.revisions };
    }
    case 'plan':
      agents.manager = 'done';
      return { ...state, agents, planSource: ev.source, current: 'Plan ready, agents are working' };
    case 'step': {
      const step = ev.step || {};
      if (step.agent && agents[step.agent] !== 'done') agents[step.agent] = 'running';
      const steps = state.steps.filter((s) => s.id !== step.id).concat([{ ...step, status: ev.status }]);
      return { ...state, agents, steps, current: ev.status === 'running' ? `${step.label}…` : state.current };
    }
    case 'agent':
      agents[ev.agent] = ev.ok === false ? 'failed' : 'done';
      return { ...state, agents };
    case 'critic':
      agents.critic = ev.passed ? 'done' : 'running';
      return { ...state, agents, critic: state.critic.concat([{ iteration: ev.iteration, passed: ev.passed, checks: ev.checks || [] }]) };
    default:
      return state;
  }
}

export const SAFETY_TONE = {
  safe: { ring: 'border-juniper-600', text: 'text-juniper-700', bg: 'bg-juniper-50' },
  caution: { ring: 'border-apricot', text: 'text-ochre-700', bg: 'bg-apricot-100' },
  high_risk: { ring: 'border-brick', text: 'text-brick', bg: 'bg-brick/10' },
};

export const DAY_RISK_TONE = {
  low: 'bg-juniper-50 text-juniper-700', moderate: 'bg-apricot-100 text-ochre-700',
  high: 'bg-brick/10 text-brick', closed: 'bg-brick/10 text-brick',
};

/** 0.03 -> "2 min", 1.25 -> "1 h 15 min", 2 -> "2 h". */
export function hoursText(h) {
  const n = Number(h);
  if (!Number.isFinite(n) || n <= 0) return '';
  const total = Math.max(1, Math.round(n * 60));
  const hh = Math.floor(total / 60);
  const mm = total % 60;
  if (!hh) return `${mm} min`;
  return mm ? `${hh} h ${mm} min` : `${hh} h`;
}

/** "Rs 75,000" style amounts for small numbers, lakh for big ones (matches format.js). */
export function budgetStatusText(b) {
  if (!b || b.total == null) return 'Budget could not be calculated';
  if (b.status === 'over') return `Over budget by Rs ${Math.abs(b.difference).toLocaleString('en-US')}`;
  if (b.status === 'tight') return 'Within budget, but tight';
  return 'Within budget';
}
