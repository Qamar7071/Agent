import { test } from 'node:test';
import assert from 'node:assert/strict';
import { companionPayload, expenseError, levelFor, newExpense, offlineStatus, startTrip, sumOf, tripDay } from './groupCompanion.js';

const plan = {
  trip: { budget_pkr: 100000, group_size: 4, kids: 1, kid_under_5: true, elders: 0, month: 10 },
  budget: { tier: 'budget' },
  itinerary: { days: [
    { day: 1, kind: 'arrival', title: 'Fly in', date: null, travel: { route_id: 'islamabad-skardu-air' },
      cost: { group_pkr: 50000, by_category: { food: 8000, stay: 5000, transport: 35000, activities: 2000 } },
      timeline: [{ place_id: 'skardu-town' }, { place_id: null }, { place_id: 'skardu-town' }] },
    { day: 2, kind: 'local', title: 'Lakes', date: null, cost: { group_pkr: 20000 }, timeline: [{ place_id: 'shangrila' }] },
  ] },
};

test('warning levels match the server: 70%, 90% and over', () => {
  assert.deepEqual([0, 69.9, 70, 90, 100, 100.1].map(levelFor), ['ok', 'ok', 'warn70', 'warn90', 'warn90', 'over']);
});

test('trip day is counted from the start date and stays inside the trip', () => {
  assert.equal(tripDay('2026-10-10', 5, new Date(2026, 9, 10, 23, 0)), 1);
  assert.equal(tripDay('2026-10-10', 5, new Date(2026, 9, 12, 8, 0)), 3);
  assert.equal(tripDay('2026-10-10', 5, new Date(2026, 9, 30)), 5);
  assert.equal(tripDay('2026-10-10', 5, new Date(2026, 9, 1)), 1);
  assert.equal(tripDay(null, 5), 1);
});

test('quick expense entries are checked in plain words', () => {
  assert.equal(expenseError('', 'food'), 'Enter the amount in rupees.');
  assert.equal(expenseError('0', 'food'), 'Enter the amount in rupees.');
  assert.equal(expenseError('1500', 'fuel'), 'Pick a category.');
  assert.equal(expenseError('1500', 'food'), '');
  const e = newExpense('1499.6', 'food', 2, '  lunch at the dhaba ');
  assert.equal(e.amount_pkr, 1500);
  assert.equal(e.note, 'lunch at the dhaba');
  assert.notEqual(e.id, newExpense(1, 'food', 1).id);
});

test('the API payload uses the plan days, their costs by category and the expense log', () => {
  const trip = { ...startTrip(plan, '2026-10-10'), expenses: [newExpense(3000, 'food', 1)] };
  assert.equal(trip.start_date, '2026-10-10');
  const p = companionPayload(trip, 1);
  assert.equal(p.tier, 'budget');
  assert.equal(p.kid_under_5, true);
  assert.deepEqual(p.plan_days[0].places, ['skardu-town']);
  assert.equal(p.plan_days[0].route_id, 'islamabad-skardu-air');
  assert.deepEqual(p.plan_days[0].cost, { food: 8000, stay: 5000, transport: 35000, activities: 2000 });
  assert.deepEqual(p.plan_days[1].cost, { food: 20000 });           // older plans without a breakdown
  assert.deepEqual(p.expenses, [{ amount_pkr: 3000, category: 'food', day: 1, note: '' }]);
  assert.equal('id' in p.expenses[0], false);
});

test('with no signal the phone still shows totals and the warning level', () => {
  const trip = { ...startTrip(plan, '2026-10-10'), expenses: [newExpense(60000, 'stay', 1), newExpense(31000, 'food', 2)] };
  const s = offlineStatus(trip, 2);
  assert.equal(s.spent_pkr, 91000);
  assert.equal(s.level, 'warn90');
  assert.equal(s.spent_today_pkr, 31000);
  assert.equal(sumOf([]), 0);
  const over = offlineStatus({ ...trip, expenses: [newExpense(120000, 'other', 1)] }, 1);
  assert.equal(over.level, 'over');
  assert.match(over.message, /Rs 20,000 over/);
});
