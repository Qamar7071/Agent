import { test } from 'node:test';
import assert from 'node:assert/strict';
import { defaultForm, initialProgress, reduceProgress, toPayload, validateForm, budgetStatusText, hoursText } from './groupPlan.js';

test('hours are shown in words people read', () => {
  assert.equal(hoursText(0.03), '2 min');
  assert.equal(hoursText(1.25), '1 h 15 min');
  assert.equal(hoursText(2), '2 h');
  assert.equal(hoursText(0), '');
});

test('the default form is valid and turns into the API payload', () => {
  const f = defaultForm(12);
  assert.deepEqual(validateForm(f), {});
  const p = toPayload({ ...f, kid_under_5: true });
  assert.equal(p.month, 12);
  assert.equal(p.kids, 1);            // a child under 5 counts as a kid
  assert.equal(p.kid_under_5, true);
});

test('validation explains problems in plain words', () => {
  const e = validateForm({ ...defaultForm(), group_size: 2, kids: 2, elders: 1, budget_pkr: 100 });
  assert.match(e.kids, /can’t be more than the group size/);
  assert.match(e.budget_pkr, /at least/);
  assert.match(validateForm({ ...defaultForm(), group_size: 0 }).group_size, /between 1 and 30/);
});

test('progress follows the agents from the streamed events', () => {
  let s = initialProgress();
  s = reduceProgress(s, { type: 'stage', stage: 'manager', label: 'Planning the steps' });
  assert.equal(s.agents.manager, 'running');
  s = reduceProgress(s, { type: 'plan', source: 'rules' });
  s = reduceProgress(s, { type: 'step', status: 'running', step: { id: 's2', agent: 'safety', label: 'Checking roads' } });
  assert.equal(s.current, 'Checking roads…');
  assert.equal(s.agents.safety, 'running');
  s = reduceProgress(s, { type: 'step', status: 'done', step: { id: 's2', agent: 'safety', label: 'Checking roads' } });
  assert.equal(s.steps.length, 1);
  assert.equal(s.steps[0].status, 'done');
  s = reduceProgress(s, { type: 'agent', agent: 'safety', ok: true });
  assert.equal(s.agents.safety, 'done');
  s = reduceProgress(s, { type: 'critic', iteration: 0, passed: false, checks: [{ id: 'budget', passed: false }] });
  s = reduceProgress(s, { type: 'stage', stage: 'revise', label: 'Fixing the plan' });
  assert.equal(s.revisions, 1);
  assert.equal(s.critic.length, 1);
  assert.equal(reduceProgress(s, null), s);
});

test('budget status text', () => {
  assert.equal(budgetStatusText({ total: 10, status: 'over', difference: -5000 }), 'Over budget by Rs 5,000');
  assert.equal(budgetStatusText({ total: 10, status: 'ok' }), 'Within budget');
  assert.equal(budgetStatusText(null), 'Budget could not be calculated');
});
