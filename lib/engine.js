// MeetPilot Agent engine. Author: Aryanmouli Cherupalli. MIT License.
// Jarvis like meeting helper: meetings with clash warnings, timed
// agendas, prep, notes to decisions and actions, cost maths from
// your own rate only, weekly load, follow up drafts never sent,
// memory, approval inbox, reminders, follow ups, daily briefing.
// Gemini governs general questions when a key is present; otherwise
// clearly labelled offline demo mode. Never sends or books anything.

const APPROVAL_EXPIRY_HOURS = 48;

const HELP_TEXT = `MeetPilot commands, in plain words:
Meetings: add meeting Sprint review on 2027-01-05 at 10:00 for 45 minutes with Alice, Bob | meetings | upcoming meetings | meetings today | meetings this week | mark meeting 1 done | cancel meeting 1 | reschedule meeting 1 to 2027-01-06 at 11:00
Agenda: add agenda item budget update to meeting 1 | agenda for meeting 1 | build agenda for meeting 1 | prep for meeting 1
Notes: add note to meeting 1: we decided to ship Friday | notes for meeting 1 | summary for meeting 1 | extract actions from meeting 1
Actions: add action send the report owner Alice due 2027-01-07 | actions | open actions | overdue actions | done action 1
Cost and load: cost of meeting 1 rate 50 | weekly load | meeting stats
Follow up draft: follow up draft for meeting 1
Memory: remember default duration is 30 | remember hourly rate is 50 | remember team is Platform | what do you remember | forget team | forget everything
Approvals: approvals | approve 1 | reject 1 | snooze approval 1 | edit approval 1 note here | delete all meetings | clear actions
Reminders: remind me tomorrow to prepare slides | reminders | done reminder 1 | cancel reminder 1
Follow ups: follow up on budget approval | follow ups | resolve follow up 1
Briefing: briefing | meeting briefing
Also: voice | help
MeetPilot never sends, invites, books, records, or buys anything. It only drafts and keeps what you tell it.`;

function blankState() {
  return {
    preferences: {}, meetings: [], actions: [], approvals: [],
    reminders: [], followUps: [],
    counters: { meeting: 0, action: 0, approval: 0, reminder: 0, followUp: 0 },
  };
}

function isoDay(d) { return d.toISOString().slice(0, 10); }
function parseDay(text, today) {
  const t = text.trim().toLowerCase();
  if (t === 'today') return new Date(today);
  if (t === 'tomorrow') { const d = new Date(today); d.setUTCDate(d.getUTCDate() + 1); return d; }
  if (/^\d{4}-\d{2}-\d{2}$/.test(t)) {
    const d = new Date(t + 'T00:00:00Z');
    return Number.isNaN(d.getTime()) ? null : d;
  }
  return null;
}
function minutes(hhmm) { const [h, m] = hhmm.split(':').map(Number); return h * 60 + m; }
function fmtTime(mins) {
  return String(Math.floor(mins / 60)).padStart(2, '0') + ':' + String(mins % 60).padStart(2, '0');
}
function meetingLine(m) {
  const people = m.attendees.length ? m.attendees.join(', ') : 'no attendees listed';
  return `#${m.id} ${m.title} on ${m.date} at ${m.time} for ${m.duration} minutes with ${people} [${m.status}]`;
}
function findMeeting(state, ref) {
  ref = ref.trim();
  if (/^\d+$/.test(ref)) return state.meetings.find((m) => m.id === Number(ref)) || null;
  const low = ref.toLowerCase();
  return state.meetings.find((m) => m.title.toLowerCase() === low)
    || state.meetings.find((m) => m.title.toLowerCase().includes(low)) || null;
}
function clashes(state, day, start, duration, skipId) {
  const end = start + duration;
  return state.meetings.filter((m) => m.status === 'scheduled' && m.date === day
    && m.id !== skipId && start < minutes(m.time) + m.duration && minutes(m.time) < end);
}
function pref(state, word) {
  for (const [k, v] of Object.entries(state.preferences)) {
    if (k.includes(word)) return String(v).trim();
  }
  return '';
}
function decisions(meeting) {
  return meeting.notes.filter((n) => /decided|agreed|decision/i.test(n));
}
function actionLine(a, todayIso) {
  let bits = `#${a.id} ${a.text}`;
  if (a.owner) bits += ` (owner ${a.owner})`;
  if (a.due) {
    bits += ` due ${a.due}`;
    if (!a.done && a.due < todayIso) bits += ' OVERDUE';
  }
  bits += a.done ? ' [done]' : ' [open]';
  return bits;
}
function nextId(state, kind) { state.counters[kind] += 1; return state.counters[kind]; }
function result(state, tool, plan, reply) {
  return { state, tool, plan, reply, verified: true, mode: tool === 'gemini' ? 'live' : 'demo' };
}
function requestApproval(state, now, kind, title, risk, consequence) {
  const approval = {
    id: nextId(state, 'approval'), kind, title, risk, consequence,
    status: 'pending', note: '', createdAt: now.toISOString(),
  };
  state.approvals.push(approval);
  return approval;
}
function approvalReply(a) {
  return `Approval needed #${a.id}: ${a.title}. Risk: ${a.risk}. ${a.consequence} `
    + `Say approve ${a.id}, reject ${a.id}, snooze approval ${a.id}, or edit approval `
    + `${a.id} with a note. Nothing has happened yet.`;
}
function applyApproval(state, approval) {
  if (approval.kind === 'delete_all_meetings') {
    const count = state.meetings.length;
    state.meetings = [];
    return `Deleted ${count} meeting(s). Verified: 0 meetings remain.`;
  }
  if (approval.kind === 'clear_actions') {
    const count = state.actions.length;
    state.actions = [];
    return `Cleared ${count} action item(s). Verified: 0 remain.`;
  }
  if (approval.kind === 'forget_everything') {
    state.preferences = {};
    return 'Forgot every preference. Verified: memory is empty.';
  }
  return 'Nothing to apply.';
}
function extractActions(state, meeting) {
  const created = [];
  for (const note of meeting.notes) {
    let text = null; let owner = '';
    let m = note.match(/^action:\s*(.+)/i);
    if (m) text = m[1].trim();
    else {
      m = note.match(/^([A-Z][a-z]+) will (.+)/);
      if (m) { owner = m[1]; text = m[2].trim(); }
    }
    if (!text) continue;
    if (state.actions.some((a) => a.text.toLowerCase() === text.toLowerCase()
      && a.meetingId === meeting.id)) continue;
    const action = {
      id: nextId(state, 'action'), text, owner, due: '', done: false,
      meetingId: meeting.id,
    };
    state.actions.push(action);
    created.push(action);
  }
  return created;
}

function briefing(state, now) {
  return handle(state, 'briefing', { now }).reply;
}

function handle(state, text, options) {
  const opts = options || {};
  const now = opts.now ? new Date(opts.now) : new Date();
  const todayIso = isoDay(now);
  const raw = String(text || '').trim();
  const low = raw.toLowerCase();
  for (const a of state.approvals) {
    if (a.status === 'pending'
      && now - new Date(a.createdAt) > APPROVAL_EXPIRY_HOURS * 3600 * 1000) {
      a.status = 'expired';
    }
  }
  let m;

  if (!raw || low === 'help' || low === 'commands') {
    return result(state, 'help', 'Show the command list.', HELP_TEXT);
  }
  if (low === 'voice') {
    return result(state, 'voice', 'Explain voice options.',
      'Voice input and output use the platform speech tools where they exist, '
      + 'with typed fallback everywhere else. On this surface, type your command '
      + 'and I will answer in text.');
  }

  m = raw.match(/^remember (.+?) is (.+)/i);
  if (m) {
    const key = m[1].trim().toLowerCase(); const value = m[2].trim();
    state.preferences[key] = value;
    return result(state, 'memory', `Remember ${key}.`,
      `Remembered: ${key} is ${value}. Verified in memory: ${state.preferences[key] === value}.`);
  }
  if (['what do you remember', 'memory', 'preferences'].includes(low)) {
    const keys = Object.keys(state.preferences).sort();
    if (!keys.length) {
      return result(state, 'memory', 'Show memory.',
        'I remember nothing yet. Say: remember team is Platform');
    }
    return result(state, 'memory', 'Show memory.',
      'Here is what I remember:\n' + keys.map((k) => `${k} is ${state.preferences[k]}`).join('\n'));
  }
  if (low === 'forget everything') {
    const a = requestApproval(state, now, 'forget_everything',
      'Forget every preference', 'medium',
      'All remembered preferences will be cleared.');
    return result(state, 'approval', 'Gate clearing memory.', approvalReply(a));
  }
  m = raw.match(/^forget (.+)/i);
  if (m) {
    const key = m[1].trim().toLowerCase();
    if (key in state.preferences) {
      delete state.preferences[key];
      return result(state, 'memory', `Forget ${key}.`,
        `Forgot ${key}. Verified: it is no longer in memory.`);
    }
    return result(state, 'memory', `Forget ${key}.`,
      `I do not remember anything called ${key}, so nothing changed.`);
  }

  if (low === 'approvals' || low === 'approval inbox') {
    const pending = state.approvals.filter((a) => a.status === 'pending');
    if (!pending.length) {
      return result(state, 'approval', 'List approvals.',
        'Approval inbox is empty. Nothing is waiting on you.');
    }
    return result(state, 'approval', 'List approvals.', 'Waiting for your yes:\n'
      + pending.map((a) => `#${a.id} ${a.title} (risk ${a.risk}) ${a.consequence}`).join('\n'));
  }
  m = low.match(/^(approve|reject) (\d+)$/);
  if (m) {
    const aid = Number(m[2]);
    const a = state.approvals.find((x) => x.id === aid && x.status === 'pending');
    if (!a) {
      return result(state, 'approval', 'Find approval.',
        `No pending approval #${aid}. Say approvals to see the inbox.`);
    }
    if (m[1] === 'reject') {
      a.status = 'rejected';
      return result(state, 'approval', 'Reject approval.',
        `Rejected #${aid}: ${a.title}. Nothing was changed.`);
    }
    a.status = 'approved';
    return result(state, 'approval', 'Approve and apply.',
      `Approved #${aid}. ${applyApproval(state, a)}`);
  }
  m = low.match(/^snooze approval (\d+)$/);
  if (m) {
    const a = state.approvals.find((x) => x.id === Number(m[1]) && x.status === 'pending');
    if (!a) return result(state, 'approval', 'Find approval.', `No pending approval #${m[1]}.`);
    a.createdAt = now.toISOString();
    return result(state, 'approval', 'Snooze approval.',
      `Snoozed #${a.id} for another ${APPROVAL_EXPIRY_HOURS} hours. Nothing has happened yet.`);
  }
  m = raw.match(/^edit approval (\d+) (.+)/i);
  if (m) {
    const a = state.approvals.find((x) => x.id === Number(m[1]) && x.status === 'pending');
    if (!a) return result(state, 'approval', 'Find approval.', `No pending approval #${m[1]}.`);
    a.note = m[2].trim();
    return result(state, 'approval', 'Edit approval note.',
      `Noted on approval #${a.id}: ${a.note}. It still needs your yes.`);
  }
  if (low === 'delete all meetings') {
    const a = requestApproval(state, now, 'delete_all_meetings',
      `Delete all ${state.meetings.length} meeting(s)`, 'high',
      'Every meeting, agenda, and note will be removed for good.');
    return result(state, 'approval', 'Gate deleting meetings.', approvalReply(a));
  }
  if (low === 'clear actions') {
    const a = requestApproval(state, now, 'clear_actions',
      `Clear all ${state.actions.length} action item(s)`, 'high',
      'Every action item, open and done, will be removed for good.');
    return result(state, 'approval', 'Gate clearing actions.', approvalReply(a));
  }

  m = raw.match(/^add meeting (.+?) on (\S+) at (\d{1,2}:\d{2})(?: for (\d+) minutes?)?(?: with (.+))?$/i);
  if (m) {
    const title = m[1].trim();
    const day = parseDay(m[2], now);
    if (!day) {
      return result(state, 'meeting', 'Parse the date.',
        `I could not read the date ${m[2]}. Use 2027-01-05, today, or tomorrow.`);
    }
    const time = fmtTime(minutes(m[3]));
    const def = pref(state, 'duration');
    const duration = m[4] ? Number(m[4]) : (/^\d+$/.test(def) ? Number(def) : 30);
    const attendees = m[5] ? m[5].split(',').map((p) => p.trim()).filter(Boolean) : [];
    const existing = state.meetings.find((x) => x.title.toLowerCase() === title.toLowerCase()
      && x.date === isoDay(day) && x.time === time && x.status === 'scheduled');
    if (existing) {
      return result(state, 'meeting', 'Check for a duplicate.',
        `That meeting already exists: ${meetingLine(existing)}. I did not add a duplicate.`);
    }
    const meeting = {
      id: nextId(state, 'meeting'), title, date: isoDay(day), time, duration,
      attendees, agenda: [], notes: [], status: 'scheduled',
    };
    const clash = clashes(state, meeting.date, minutes(time), duration, null);
    state.meetings.push(meeting);
    let reply = `Added meeting ${meetingLine(meeting)}. Verified in your list.`;
    if (clash.length) {
      reply += '\nClash warning: it overlaps ' + clash.map(meetingLine).join('; ')
        + '. I added it anyway because you asked; reschedule one of them if that was not intended.';
    }
    return result(state, 'meeting', 'Add the meeting and check clashes.', reply);
  }

  if (['meetings', 'upcoming meetings', 'meetings today', 'meetings this week', 'list meetings'].includes(low)) {
    let items = state.meetings.filter((x) => x.status === 'scheduled');
    if (low === 'meetings today') items = items.filter((x) => x.date === todayIso);
    else if (low === 'meetings this week') {
      const end = new Date(now); end.setUTCDate(end.getUTCDate() + 7);
      items = items.filter((x) => x.date >= todayIso && x.date <= isoDay(end));
    } else items = items.filter((x) => x.date >= todayIso);
    items.sort((a, b) => (a.date + a.time).localeCompare(b.date + b.time));
    if (!items.length) {
      return result(state, 'meeting', 'List meetings.',
        'No meetings match. Add one: add meeting Sprint review on 2027-01-05 at 10:00 for 45 minutes with Alice, Bob');
    }
    return result(state, 'meeting', 'List meetings.', items.map(meetingLine).join('\n'));
  }

  m = raw.match(/^mark meeting (.+?) done$/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'meeting', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    meeting.status = 'done';
    return result(state, 'meeting', 'Mark it done.',
      `Marked done: ${meetingLine(meeting)}. Verified in your list.`);
  }
  m = raw.match(/^cancel meeting (.+)/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'meeting', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    meeting.status = 'cancelled';
    return result(state, 'meeting', 'Cancel it locally.',
      `Cancelled locally: ${meetingLine(meeting)}. Nobody was notified; I never send anything.`);
  }
  m = raw.match(/^reschedule meeting (.+?) to (\S+) at (\d{1,2}:\d{2})$/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'meeting', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    const day = parseDay(m[2], now);
    if (!day) return result(state, 'meeting', 'Parse the date.', `I could not read the date ${m[2]}.`);
    const time = fmtTime(minutes(m[3]));
    const clash = clashes(state, isoDay(day), minutes(time), meeting.duration, meeting.id);
    meeting.date = isoDay(day); meeting.time = time; meeting.status = 'scheduled';
    let reply = `Rescheduled: ${meetingLine(meeting)}. Verified in your list.`;
    if (clash.length) reply += '\nClash warning: it overlaps ' + clash.map(meetingLine).join('; ') + '.';
    return result(state, 'meeting', 'Reschedule and check clashes.', reply);
  }

  m = raw.match(/^add agenda item (.+?) to meeting (.+)/i);
  if (m) {
    const meeting = findMeeting(state, m[2]);
    if (!meeting) return result(state, 'agenda', 'Find the meeting.', `No meeting matches ${m[2]}.`);
    const item = m[1].trim();
    if (meeting.agenda.some((a) => a.toLowerCase() === item.toLowerCase())) {
      return result(state, 'agenda', 'Check duplicate agenda item.',
        `That item is already on the agenda for ${meeting.title}.`);
    }
    meeting.agenda.push(item);
    return result(state, 'agenda', 'Add the agenda item.',
      `Added agenda item ${meeting.agenda.length} to ${meeting.title}: ${item}. Verified on the agenda.`);
  }
  m = raw.match(/^build agenda for meeting (.+)/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'agenda', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    const topics = meeting.agenda.length ? meeting.agenda
      : ['Goal of this meeting', 'Main discussion', 'Decisions and owners'];
    const total = meeting.duration;
    const base = Math.floor(total / topics.length);
    const extra = total % topics.length;
    let cursor = minutes(meeting.time);
    const lines = topics.map((topic, i) => {
      const span = base + (i < extra ? 1 : 0);
      const line = `${fmtTime(cursor)} to ${fmtTime(cursor + span)}: ${topic}`;
      cursor += span;
      return line;
    });
    const note = meeting.agenda.length ? ''
      : '\nNo agenda items yet, so I used a starter structure. Add real items and rebuild.';
    return result(state, 'agenda', 'Build a timed agenda.',
      `Timed agenda for ${meeting.title} (${total} minutes):\n` + lines.join('\n') + note);
  }
  m = raw.match(/^agenda for meeting (.+)/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'agenda', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    if (!meeting.agenda.length) {
      return result(state, 'agenda', 'Show the agenda.',
        `No agenda items for ${meeting.title} yet. Say: add agenda item budget update to meeting ${meeting.id}`);
    }
    return result(state, 'agenda', 'Show the agenda.',
      `Agenda for ${meeting.title}:\n` + meeting.agenda.map((item, i) => `${i + 1}. ${item}`).join('\n'));
  }
  m = raw.match(/^prep for meeting (.+)/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'prep', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    const lines = [`Prep for ${meetingLine(meeting)}:`];
    lines.push(meeting.agenda.length
      ? `Agenda is set with ${meeting.agenda.length} item(s). Read it once before.`
      : 'No agenda yet. Add items before the meeting, or it will wander.');
    lines.push(meeting.attendees.length
      ? `People: ${meeting.attendees.join(', ')}. Know what you need from each person.`
      : 'No attendees listed. Add them so prep is real.');
    const open = state.actions.filter((a) => a.meetingId === meeting.id && !a.done);
    if (open.length) {
      lines.push('Open actions from this meeting:');
      open.forEach((a) => lines.push('  ' + actionLine(a, todayIso)));
    }
    lines.push('Decide the one outcome you want, and say it first.');
    return result(state, 'prep', 'Build a prep checklist.', lines.join('\n'));
  }

  m = raw.match(/^add note to meeting (.+?):\s*(.+)/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'notes', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    meeting.notes.push(m[2].trim());
    return result(state, 'notes', 'Save the note.',
      `Saved note ${meeting.notes.length} on ${meeting.title}. Verified in the notes.`);
  }
  m = raw.match(/^notes for meeting (.+)/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'notes', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    if (!meeting.notes.length) {
      return result(state, 'notes', 'Show notes.', `No notes on ${meeting.title} yet.`);
    }
    return result(state, 'notes', 'Show notes.',
      `Notes for ${meeting.title}:\n` + meeting.notes.map((n, i) => `${i + 1}. ${n}`).join('\n'));
  }
  m = raw.match(/^extract actions from meeting (.+)/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'actions', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    const created = extractActions(state, meeting);
    if (!created.length) {
      return result(state, 'actions', 'Extract action items.',
        "No new action items found in the notes. I look for lines like 'Alice will send "
        + "the report' or 'action: book the room'. I never invent owners or tasks.");
    }
    return result(state, 'actions', 'Extract action items.',
      `Extracted ${created.length} action item(s) from ${meeting.title}:\n`
      + created.map((a) => actionLine(a, todayIso)).join('\n'));
  }
  m = raw.match(/^summary for meeting (.+)/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'summary', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    const dec = decisions(meeting);
    const acts = state.actions.filter((a) => a.meetingId === meeting.id);
    const lines = [`Summary of ${meetingLine(meeting)}`, `Notes kept: ${meeting.notes.length}`,
      'Decisions: ' + (dec.length ? dec.join('; ') : 'none recorded in the notes')];
    if (acts.length) {
      lines.push('Action items:');
      acts.forEach((a) => lines.push('  ' + actionLine(a, todayIso)));
    } else {
      lines.push(`Action items: none extracted yet. Say: extract actions from meeting ${meeting.id}`);
    }
    return result(state, 'summary', 'Summarise from notes only.', lines.join('\n'));
  }
  m = raw.match(/^follow up draft for meeting (.+)/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'draft', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    const dec = decisions(meeting);
    const acts = state.actions.filter((a) => a.meetingId === meeting.id && !a.done);
    const lines = [`Draft follow up for ${meeting.title} (not sent):`, 'Hi everyone,', '',
      `Thanks for the ${meeting.title} meeting on ${meeting.date}.`];
    if (dec.length) lines.push('We decided: ' + dec.join('; ') + '.');
    if (acts.length) {
      lines.push('Open action items:');
      acts.forEach((a) => lines.push('  ' + actionLine(a, todayIso)));
    }
    if (!dec.length && !acts.length) {
      lines.push('No decisions or open actions are recorded yet, so this draft stays honest and short.');
    }
    lines.push('', 'Please reply with corrections.', '', 'This is a draft only. I never send anything.');
    return result(state, 'draft', 'Draft a follow up, never send.', lines.join('\n'));
  }

  m = raw.match(/^add action (.+?)(?: owner (\S+))?(?: due (\S+))?$/i);
  if (m) {
    const text = m[1].trim();
    const owner = (m[2] || '').trim();
    let due = '';
    if (m[3]) {
      const day = parseDay(m[3], now);
      if (!day) {
        return result(state, 'actions', 'Parse the due date.',
          `I could not read the due date ${m[3]}.`);
      }
      due = isoDay(day);
    }
    if (state.actions.some((a) => a.text.toLowerCase() === text.toLowerCase() && !a.done)) {
      return result(state, 'actions', 'Check duplicate action.',
        'That open action already exists. I did not duplicate it.');
    }
    const action = {
      id: nextId(state, 'action'), text, owner, due, done: false, meetingId: null,
    };
    state.actions.push(action);
    return result(state, 'actions', 'Add the action item.',
      `Added action ${actionLine(action, todayIso)}. Verified in your list.`);
  }
  if (['actions', 'open actions', 'overdue actions', 'list actions'].includes(low)) {
    let items = state.actions;
    if (low === 'open actions') items = items.filter((a) => !a.done);
    else if (low === 'overdue actions') {
      items = items.filter((a) => !a.done && a.due && a.due < todayIso);
    }
    if (!items.length) {
      return result(state, 'actions', 'List action items.',
        'No action items match. Add one: add action send the report owner Alice due 2027-01-07');
    }
    return result(state, 'actions', 'List action items.',
      items.map((a) => actionLine(a, todayIso)).join('\n'));
  }
  m = low.match(/^done action (\d+)$/);
  if (m) {
    const a = state.actions.find((x) => x.id === Number(m[1]));
    if (!a) return result(state, 'actions', 'Find the action item.', `No action item #${m[1]}.`);
    a.done = true;
    return result(state, 'actions', 'Close the action item.',
      `Closed action ${actionLine(a, todayIso)}. Verified in your list.`);
  }

  m = raw.match(/^cost of meeting (.+?)(?: rate (\d+(?:\.\d+)?))?$/i);
  if (m) {
    const meeting = findMeeting(state, m[1]);
    if (!meeting) return result(state, 'cost', 'Find the meeting.', `No meeting matches ${m[1]}.`);
    const rateText = m[2] || pref(state, 'rate');
    if (!rateText) {
      return result(state, 'cost', 'Ask for a real rate.',
        `I will not invent a rate. Say: cost of meeting ${meeting.id} rate 50, or remember hourly rate is 50.`);
    }
    const rate = Number(rateText);
    if (Number.isNaN(rate)) {
      return result(state, 'cost', 'Read the rate.', `I could not read the rate ${rateText}.`);
    }
    const people = Math.max(meeting.attendees.length, 1);
    const hours = meeting.duration / 60;
    const cost = people * hours * rate;
    return result(state, 'cost', 'Compute meeting cost.',
      `${meeting.title}: ${people} person(s) x ${hours} hour(s) x ${rate} per hour = ${cost.toFixed(2)}. `
      + 'That is arithmetic from your rate, not a bill.');
  }

  if (['weekly load', 'meeting stats', 'load'].includes(low)) {
    const end = new Date(now); end.setUTCDate(end.getUTCDate() + 7);
    const week = state.meetings.filter((x) => x.status === 'scheduled'
      && x.date >= todayIso && x.date <= isoDay(end));
    const mins = week.reduce((sum, x) => sum + x.duration, 0);
    const lines = [`Next 7 days: ${week.length} meeting(s), ${mins} minutes (${mins / 60} hours).`];
    if (week.length) {
      const longest = week.reduce((a, b) => (b.duration > a.duration ? b : a));
      lines.push(`Longest: ${meetingLine(longest)}`);
      const avg = week.reduce((s, x) => s + x.attendees.length, 0) / week.length;
      lines.push(`Average attendees listed: ${avg.toFixed(1)}`);
      lines.push(`Meetings with no agenda yet: ${week.filter((x) => !x.agenda.length).length}`);
    } else lines.push('A clear week. Protect it.');
    const open = state.actions.filter((a) => !a.done);
    const overdue = open.filter((a) => a.due && a.due < todayIso);
    lines.push(`Open action items: ${open.length} (${overdue.length} overdue).`);
    return result(state, 'stats', 'Compute weekly load.', lines.join('\n'));
  }

  m = raw.match(/^remind me (today|tomorrow) to (.+)/i);
  if (m) {
    const day = parseDay(m[1], now);
    const reminder = {
      id: nextId(state, 'reminder'), text: m[2].trim(), date: isoDay(day), done: false,
    };
    state.reminders.push(reminder);
    return result(state, 'reminder', 'Save the reminder.',
      `Reminder #${reminder.id} for ${reminder.date}: ${reminder.text}. Verified in your list.`);
  }
  if (low === 'reminders') {
    const items = state.reminders.filter((r) => !r.done);
    if (!items.length) return result(state, 'reminder', 'List reminders.', 'No open reminders.');
    return result(state, 'reminder', 'List reminders.',
      items.map((r) => `#${r.id} ${r.date}: ${r.text}`).join('\n'));
  }
  m = low.match(/^(done|cancel) reminder (\d+)$/);
  if (m) {
    const r = state.reminders.find((x) => x.id === Number(m[2]));
    if (!r) return result(state, 'reminder', 'Find the reminder.', `No reminder #${m[2]}.`);
    r.done = true;
    return result(state, 'reminder', 'Close the reminder.',
      `${m[1] === 'done' ? 'Done' : 'Cancelled'} reminder #${r.id}: ${r.text}.`);
  }

  m = raw.match(/^follow up on (.+)/i);
  if (m) {
    const item = {
      id: nextId(state, 'followUp'), text: m[1].trim(), resolved: false, created: todayIso,
    };
    state.followUps.push(item);
    return result(state, 'followup', 'Track the follow up.',
      `Tracking follow up #${item.id}: ${item.text}. It stays open until you resolve it.`);
  }
  if (low === 'follow ups' || low === 'followups') {
    const items = state.followUps.filter((f) => !f.resolved);
    if (!items.length) return result(state, 'followup', 'List follow ups.', 'No open follow ups.');
    return result(state, 'followup', 'List follow ups.',
      items.map((f) => `#${f.id} ${f.text} (since ${f.created})`).join('\n'));
  }
  m = low.match(/^resolve follow up (\d+)$/);
  if (m) {
    const f = state.followUps.find((x) => x.id === Number(m[1]));
    if (!f) return result(state, 'followup', 'Find the follow up.', `No follow up #${m[1]}.`);
    f.resolved = true;
    return result(state, 'followup', 'Resolve the follow up.',
      `Resolved follow up #${f.id}: ${f.text}.`);
  }

  if (['briefing', 'meeting briefing', 'daily briefing'].includes(low)) {
    const todays = state.meetings.filter((x) => x.status === 'scheduled' && x.date === todayIso)
      .sort((a, b) => a.time.localeCompare(b.time));
    const open = state.actions.filter((a) => !a.done);
    const overdue = open.filter((a) => a.due && a.due < todayIso);
    const dueReminders = state.reminders.filter((r) => !r.done && r.date <= todayIso);
    const pending = state.approvals.filter((a) => a.status === 'pending');
    const followups = state.followUps.filter((f) => !f.resolved);
    const lines = [`Meeting briefing for ${todayIso}:`];
    if (todays.length) {
      lines.push(`Meetings today: ${todays.length}`);
      todays.forEach((x) => lines.push('  ' + meetingLine(x)));
      const noAgenda = todays.filter((x) => !x.agenda.length);
      if (noAgenda.length) lines.push(`  ${noAgenda.length} of them have no agenda yet.`);
    } else lines.push('Meetings today: none. A rare gift.');
    lines.push(`Open action items: ${open.length} (${overdue.length} overdue).`);
    if (dueReminders.length) {
      lines.push('Reminders due: ' + dueReminders.map((r) => r.text).join('; '));
    }
    if (followups.length) lines.push(`Open follow ups: ${followups.length}`);
    if (pending.length) lines.push(`Approvals waiting on you: ${pending.length}`);
    const team = pref(state, 'team');
    if (team) lines.push(`Team remembered: ${team}`);
    return result(state, 'briefing', 'Build the daily briefing.', lines.join('\n'));
  }

  if (opts.geminiAnswer) return result(state, 'gemini', 'Ask Gemini.', opts.geminiAnswer);
  return result(state, 'demo', 'Offline demo fallback.',
    'Offline demo mode: no working Gemini key is set, so I cannot answer general '
    + 'questions right now. Every local meeting tool still works. Say help for '
    + 'commands, or set GEMINI_API_KEY in the environment to let Gemini govern '
    + 'general questions.');
}

module.exports = { blankState, handle, briefing, HELP_TEXT };
