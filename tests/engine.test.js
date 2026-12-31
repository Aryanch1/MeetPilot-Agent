// MeetPilot engine tests. Author: Aryanmouli Cherupalli. MIT License.
const test = require('node:test');
const assert = require('node:assert');
const { blankState, handle } = require('../lib/engine');

const NOW = '2027-01-04T09:00:00Z';
function run(state, ...commands) {
  let reply = '';
  for (const command of commands) {
    const result = handle(state, command, { now: NOW });
    state = result.state;
    reply = result.reply;
  }
  return [state, reply];
}

test('help lists commands', () => {
  const [, reply] = run(blankState(), 'help');
  assert.match(reply, /add meeting/);
  assert.match(reply, /never sends/);
});

test('add meeting and list', () => {
  const [state, reply] = run(blankState(),
    'add meeting Sprint review on 2027-01-05 at 10:00 for 45 minutes with Alice, Bob');
  assert.match(reply, /Added meeting #1 Sprint review/);
  assert.strictEqual(state.meetings.length, 1);
});

test('duplicate meeting refused', () => {
  let [state] = run(blankState(), 'add meeting Standup on 2027-01-05 at 09:00');
  let reply;
  [state, reply] = run(state, 'add meeting Standup on 2027-01-05 at 09:00');
  assert.match(reply, /already exists/);
  assert.strictEqual(state.meetings.length, 1);
});

test('clash warning, adjacent is fine', () => {
  let [state] = run(blankState(), 'add meeting A on 2027-01-05 at 10:00 for 60 minutes');
  let [, reply] = run(state, 'add meeting B on 2027-01-05 at 10:30 for 30 minutes');
  assert.match(reply, /Clash warning/);
  [state] = run(blankState(), 'add meeting A on 2027-01-05 at 10:00 for 60 minutes');
  [, reply] = run(state, 'add meeting B on 2027-01-05 at 11:00 for 30 minutes');
  assert.doesNotMatch(reply, /Clash warning/);
});

test('bad date refused', () => {
  const [state, reply] = run(blankState(), 'add meeting X on someday at 10:00');
  assert.match(reply, /could not read the date/);
  assert.strictEqual(state.meetings.length, 0);
});

test('default duration from memory', () => {
  const [state] = run(blankState(), 'remember default duration is 45',
    'add meeting Planning on 2027-01-06 at 09:00');
  assert.strictEqual(state.meetings[0].duration, 45);
});

test('meetings today filters', () => {
  const [state] = run(blankState(),
    'add meeting Today one on 2027-01-04 at 10:00',
    'add meeting Later on 2027-01-20 at 10:00');
  const [, reply] = run(state, 'meetings today');
  assert.match(reply, /Today one/);
  assert.doesNotMatch(reply, /Later/);
});

test('cancel notifies nobody', () => {
  const [state] = run(blankState(), 'add meeting A on 2027-01-05 at 10:00');
  const [, reply] = run(state, 'cancel meeting 1');
  assert.match(reply, /Nobody was notified/);
});

test('reschedule with clash', () => {
  const [state] = run(blankState(),
    'add meeting A on 2027-01-05 at 10:00 for 60 minutes',
    'add meeting B on 2027-01-06 at 10:00 for 60 minutes');
  const [, reply] = run(state, 'reschedule meeting 2 to 2027-01-05 at 10:30');
  assert.match(reply, /Clash warning/);
});

test('timed agenda splits duration', () => {
  const [state] = run(blankState(),
    'add meeting A on 2027-01-05 at 10:00 for 60 minutes',
    'add agenda item first topic to meeting 1',
    'add agenda item second topic to meeting 1');
  const [, reply] = run(state, 'build agenda for meeting 1');
  assert.match(reply, /10:00 to 10:30: first topic/);
  assert.match(reply, /10:30 to 11:00: second topic/);
});

test('notes summary and extract actions', () => {
  let [state] = run(blankState(), 'add meeting A on 2027-01-05 at 10:00',
    'add note to meeting 1: we decided to ship Friday',
    'add note to meeting 1: Alice will send the report');
  let [, reply] = run(state, 'summary for meeting 1');
  assert.match(reply, /Decisions: we decided to ship Friday/);
  [state, reply] = run(state, 'extract actions from meeting 1');
  assert.match(reply, /Extracted 1/);
  assert.strictEqual(state.actions[0].owner, 'Alice');
});

test('overdue action and done', () => {
  let [state, reply] = run(blankState(),
    'add action send the report owner Alice due 2027-01-02');
  assert.match(reply, /OVERDUE/);
  [state, reply] = run(state, 'done action 1');
  assert.match(reply, /\[done\]/);
});

test('cost needs rate then computes', () => {
  const [state] = run(blankState(),
    'add meeting A on 2027-01-05 at 10:00 for 60 minutes with Alice, Bob');
  let [, reply] = run(state, 'cost of meeting 1');
  assert.match(reply, /will not invent a rate/);
  [, reply] = run(state, 'cost of meeting 1 rate 50');
  assert.match(reply, /= 100\.00/);
});

test('weekly load', () => {
  const [state] = run(blankState(),
    'add meeting A on 2027-01-05 at 10:00 for 60 minutes with Alice, Bob',
    'add meeting B on 2027-01-06 at 10:00 for 30 minutes');
  const [, reply] = run(state, 'weekly load');
  assert.match(reply, /2 meeting\(s\), 90 minutes/);
});

test('follow up draft not sent', () => {
  const [state] = run(blankState(), 'add meeting A on 2027-01-05 at 10:00',
    'add note to meeting 1: we agreed on the launch date');
  const [, reply] = run(state, 'follow up draft for meeting 1');
  assert.match(reply, /not sent/);
});

test('delete all meetings gated', () => {
  let [state] = run(blankState(), 'add meeting A on 2027-01-05 at 10:00');
  let reply;
  [state, reply] = run(state, 'delete all meetings');
  assert.match(reply, /Approval needed #1/);
  assert.strictEqual(state.meetings.length, 1);
  [state, reply] = run(state, 'approve 1');
  assert.strictEqual(state.meetings.length, 0);
});

test('memory, reminders, follow ups, briefing', () => {
  const [state] = run(blankState(), 'remember team is Platform',
    'add meeting Today one on 2027-01-04 at 10:00',
    'remind me tomorrow to prepare slides', 'follow up on budget approval');
  const [, reply] = run(state, 'briefing');
  assert.match(reply, /Meetings today: 1/);
  assert.match(reply, /Team remembered: Platform/);
});

test('demo mode honest, gemini answer passes through', () => {
  const demo = handle(blankState(), 'what is the capital of France', { now: NOW });
  assert.strictEqual(demo.mode, 'demo');
  assert.match(demo.reply, /Offline demo mode/);
  const live = handle(blankState(), 'hello', { now: NOW, geminiAnswer: 'Hi there.' });
  assert.strictEqual(live.mode, 'live');
  assert.strictEqual(live.reply, 'Hi there.');
});
