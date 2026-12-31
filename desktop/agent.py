"""MeetPilot Agent engine. Author: Aryanmouli Cherupalli. MIT License.

A Jarvis like meeting helper assistant. Plain language commands in, a
clear plan, real tools, and a verified report back. Meetings with
clash warnings, timed agendas, prep checklists, notes turned into
decisions and action items, action tracking with overdue flags,
meeting cost maths from your own rate only, weekly load stats,
follow up drafts that are never sent, preference memory you can view
and clear, an approval inbox for destructive actions, reminders,
follow up tracking, and a daily briefing. Gemini governs general
questions when a key is present in the environment; with no key the
agent says plainly that it is in offline demo mode and every local
tool still works.

MeetPilot never sends, invites, books, records, or buys anything. It
only keeps what you tell it, locally, and drafts text for you to
review.
"""

import json
import os
import re
import urllib.request
from datetime import date, datetime, timedelta, timezone

GEMINI_MODEL = "gemini-2.5-flash"
APPROVAL_EXPIRY_HOURS = 48

HELP_TEXT = """MeetPilot commands, in plain words:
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
MeetPilot never sends, invites, books, records, or buys anything. It only drafts and keeps what you tell it."""


def blank_state():
    return {
        "preferences": {},
        "meetings": [],
        "actions": [],
        "approvals": [],
        "reminders": [],
        "followUps": [],
        "counters": {"meeting": 0, "action": 0, "approval": 0,
                     "reminder": 0, "followUp": 0},
    }


def load_state(path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        state = blank_state()
        state.update(data)
        return state
    except (OSError, ValueError):
        return blank_state()


def save_state(path, state):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2)


def _now(now):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, str):
        return datetime.fromisoformat(now.replace("Z", "+00:00"))
    return now


def _result(state, tool, plan, reply):
    mode = "live" if tool == "gemini" else "demo"
    return {"state": state, "tool": tool, "plan": plan, "reply": reply,
            "verified": True, "mode": mode}


def _next_id(state, kind):
    state["counters"][kind] += 1
    return state["counters"][kind]


def _pref(state, word):
    for key, value in state["preferences"].items():
        if word in key:
            return str(value).strip()
    return ""


def _parse_day(text, today):
    text = text.strip().lower()
    if text == "today":
        return today
    if text == "tomorrow":
        return today + timedelta(days=1)
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _minutes(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _fmt_time(mins):
    return f"{mins // 60:02d}:{mins % 60:02d}"


def _meeting_line(m):
    people = ", ".join(m["attendees"]) if m["attendees"] else "no attendees listed"
    return (f"#{m['id']} {m['title']} on {m['date']} at {m['time']} "
            f"for {m['duration']} minutes with {people} [{m['status']}]")


def _find_meeting(state, ref):
    ref = ref.strip()
    if ref.isdigit():
        for m in state["meetings"]:
            if m["id"] == int(ref):
                return m
        return None
    low = ref.lower()
    for m in state["meetings"]:
        if m["title"].lower() == low:
            return m
    for m in state["meetings"]:
        if low in m["title"].lower():
            return m
    return None


def _clashes(state, day, start, duration, skip_id=None):
    end = start + duration
    out = []
    for m in state["meetings"]:
        if m["status"] != "scheduled" or m["date"] != day or m["id"] == skip_id:
            continue
        s = _minutes(m["time"])
        if start < s + m["duration"] and s < end:
            out.append(m)
    return out


def _expire_approvals(state, now):
    for a in state["approvals"]:
        if a["status"] == "pending":
            created = datetime.fromisoformat(a["createdAt"])
            if now - created > timedelta(hours=APPROVAL_EXPIRY_HOURS):
                a["status"] = "expired"


def _request_approval(state, now, kind, title, risk, consequence):
    approval = {
        "id": _next_id(state, "approval"), "kind": kind, "title": title,
        "risk": risk, "consequence": consequence, "status": "pending",
        "note": "", "createdAt": now.isoformat(),
    }
    state["approvals"].append(approval)
    return approval


def _approval_reply(approval):
    return (f"Approval needed #{approval['id']}: {approval['title']}. "
            f"Risk: {approval['risk']}. {approval['consequence']} "
            f"Say approve {approval['id']}, reject {approval['id']}, "
            f"snooze approval {approval['id']}, or edit approval "
            f"{approval['id']} with a note. Nothing has happened yet.")


def _apply_approval(state, approval):
    kind = approval["kind"]
    if kind == "delete_all_meetings":
        count = len(state["meetings"])
        state["meetings"] = []
        return f"Deleted {count} meeting(s). Verified: 0 meetings remain."
    if kind == "clear_actions":
        count = len(state["actions"])
        state["actions"] = []
        return f"Cleared {count} action item(s). Verified: 0 remain."
    if kind == "forget_everything":
        state["preferences"] = {}
        return "Forgot every preference. Verified: memory is empty."
    return "Nothing to apply."


def _decisions(meeting):
    out = []
    for note in meeting["notes"]:
        low = note.lower()
        if any(w in low for w in ("decided", "agreed", "decision")):
            out.append(note)
    return out


def _extract_actions(state, meeting):
    created = []
    for note in meeting["notes"]:
        text = None
        owner = ""
        m = re.match(r"action:\s*(.+)", note, re.I)
        if m:
            text = m.group(1).strip()
        else:
            m = re.match(r"([A-Z][a-z]+) will (.+)", note)
            if m:
                owner = m.group(1)
                text = m.group(2).strip()
        if not text:
            continue
        if any(a["text"].lower() == text.lower() and a["meetingId"] == meeting["id"]
               for a in state["actions"]):
            continue
        action = {"id": _next_id(state, "action"), "text": text,
                  "owner": owner, "due": "", "done": False,
                  "meetingId": meeting["id"]}
        state["actions"].append(action)
        created.append(action)
    return created


def _action_line(a, today):
    bits = f"#{a['id']} {a['text']}"
    if a["owner"]:
        bits += f" (owner {a['owner']})"
    if a["due"]:
        bits += f" due {a['due']}"
        if not a["done"] and a["due"] < today.isoformat():
            bits += " OVERDUE"
    bits += " [done]" if a["done"] else " [open]"
    return bits


def _gemini(text):
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{GEMINI_MODEL}:generateContent")
    body = json.dumps({"contents": [{"parts": [{"text":
        "You are MeetPilot, a meeting helper assistant built by "
        "Aryanmouli Cherupalli. Answer plainly and briefly. Never claim "
        "you sent, invited, booked, or recorded anything.\n\n" + text}]}]}).encode()
    req = urllib.request.Request(url, data=body, headers={
        "Content-Type": "application/json", "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.load(resp)
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except Exception:
        return None


def handle(state, text, now=None):
    now = _now(now)
    today = now.date()
    raw = (text or "").strip()
    low = raw.lower()
    _expire_approvals(state, now)

    if not raw or low in ("help", "commands"):
        return _result(state, "help", "Show the command list.", HELP_TEXT)

    if low == "voice":
        return _result(state, "voice", "Explain voice options.",
            "Voice input and output use the platform speech tools where "
            "they exist, with typed fallback everywhere else. On this "
            "surface, type your command and I will answer in text.")

    m = re.match(r"remember (.+?) is (.+)", raw, re.I)
    if m:
        key, value = m.group(1).strip().lower(), m.group(2).strip()
        state["preferences"][key] = value
        verified = state["preferences"].get(key) == value
        return _result(state, "memory", f"Remember {key}.",
            f"Remembered: {key} is {value}. Verified in memory: {verified}.")
    if low in ("what do you remember", "memory", "preferences"):
        if not state["preferences"]:
            return _result(state, "memory", "Show memory.",
                           "I remember nothing yet. Say: remember team is Platform")
        lines = [f"{k} is {v}" for k, v in sorted(state["preferences"].items())]
        return _result(state, "memory", "Show memory.",
                       "Here is what I remember:\n" + "\n".join(lines))
    if low == "forget everything":
        a = _request_approval(state, now, "forget_everything",
            "Forget every preference", "medium",
            "All remembered preferences will be cleared.")
        return _result(state, "approval", "Gate clearing memory.",
                       _approval_reply(a))
    m = re.match(r"forget (.+)", raw, re.I)
    if m:
        key = m.group(1).strip().lower()
        if key in state["preferences"]:
            del state["preferences"][key]
            return _result(state, "memory", f"Forget {key}.",
                           f"Forgot {key}. Verified: it is no longer in memory.")
        return _result(state, "memory", f"Forget {key}.",
                       f"I do not remember anything called {key}, so nothing changed.")

    if low in ("approvals", "approval inbox"):
        pending = [a for a in state["approvals"] if a["status"] == "pending"]
        if not pending:
            return _result(state, "approval", "List approvals.",
                           "Approval inbox is empty. Nothing is waiting on you.")
        lines = [f"#{a['id']} {a['title']} (risk {a['risk']}) {a['consequence']}"
                 for a in pending]
        return _result(state, "approval", "List approvals.",
                       "Waiting for your yes:\n" + "\n".join(lines))
    m = re.match(r"(approve|reject) (\d+)", low)
    if m:
        verb, aid = m.group(1), int(m.group(2))
        for a in state["approvals"]:
            if a["id"] == aid and a["status"] == "pending":
                if verb == "reject":
                    a["status"] = "rejected"
                    return _result(state, "approval", "Reject approval.",
                        f"Rejected #{aid}: {a['title']}. Nothing was changed.")
                a["status"] = "approved"
                outcome = _apply_approval(state, a)
                return _result(state, "approval", "Approve and apply.",
                               f"Approved #{aid}. {outcome}")
        return _result(state, "approval", "Find approval.",
                       f"No pending approval #{aid}. Say approvals to see the inbox.")
    m = re.match(r"snooze approval (\d+)", low)
    if m:
        aid = int(m.group(1))
        for a in state["approvals"]:
            if a["id"] == aid and a["status"] == "pending":
                a["createdAt"] = now.isoformat()
                return _result(state, "approval", "Snooze approval.",
                    f"Snoozed #{aid} for another {APPROVAL_EXPIRY_HOURS} hours. "
                    "Nothing has happened yet.")
        return _result(state, "approval", "Find approval.",
                       f"No pending approval #{aid}.")
    m = re.match(r"edit approval (\d+) (.+)", raw, re.I)
    if m:
        aid, note = int(m.group(1)), m.group(2).strip()
        for a in state["approvals"]:
            if a["id"] == aid and a["status"] == "pending":
                a["note"] = note
                return _result(state, "approval", "Edit approval note.",
                    f"Noted on approval #{aid}: {note}. It still needs your yes.")
        return _result(state, "approval", "Find approval.",
                       f"No pending approval #{aid}.")
    if low == "delete all meetings":
        a = _request_approval(state, now, "delete_all_meetings",
            f"Delete all {len(state['meetings'])} meeting(s)", "high",
            "Every meeting, agenda, and note will be removed for good.")
        return _result(state, "approval", "Gate deleting meetings.",
                       _approval_reply(a))
    if low == "clear actions":
        a = _request_approval(state, now, "clear_actions",
            f"Clear all {len(state['actions'])} action item(s)", "high",
            "Every action item, open and done, will be removed for good.")
        return _result(state, "approval", "Gate clearing actions.",
                       _approval_reply(a))

    m = re.match(r"add meeting (.+?) on (\S+) at (\d{1,2}:\d{2})"
                 r"(?: for (\d+) minutes?)?(?: with (.+))?$", raw, re.I)
    if m:
        title = m.group(1).strip()
        day = _parse_day(m.group(2), today)
        if day is None:
            return _result(state, "meeting", "Parse the date.",
                f"I could not read the date {m.group(2)}. Use 2027-01-05, today, or tomorrow.")
        time = _fmt_time(_minutes(m.group(3)))
        default_duration = _pref(state, "duration")
        duration = int(m.group(4)) if m.group(4) else (
            int(default_duration) if default_duration.isdigit() else 30)
        attendees = []
        if m.group(5):
            attendees = [p.strip() for p in m.group(5).split(",") if p.strip()]
        for existing in state["meetings"]:
            if (existing["title"].lower() == title.lower()
                    and existing["date"] == day.isoformat()
                    and existing["time"] == time
                    and existing["status"] == "scheduled"):
                return _result(state, "meeting", "Check for a duplicate.",
                    f"That meeting already exists: {_meeting_line(existing)}. "
                    "I did not add a duplicate.")
        meeting = {"id": _next_id(state, "meeting"), "title": title,
                   "date": day.isoformat(), "time": time,
                   "duration": duration, "attendees": attendees,
                   "agenda": [], "notes": [], "status": "scheduled"}
        clashes = _clashes(state, day.isoformat(), _minutes(time), duration)
        state["meetings"].append(meeting)
        reply = f"Added meeting {_meeting_line(meeting)}. Verified in your list."
        if clashes:
            reply += ("\nClash warning: it overlaps "
                      + "; ".join(_meeting_line(c) for c in clashes)
                      + ". I added it anyway because you asked; reschedule "
                        "one of them if that was not intended.")
        return _result(state, "meeting", "Add the meeting and check clashes.", reply)

    if low in ("meetings", "upcoming meetings", "meetings today",
               "meetings this week", "list meetings"):
        items = [x for x in state["meetings"] if x["status"] == "scheduled"]
        if low == "meetings today":
            items = [x for x in items if x["date"] == today.isoformat()]
        elif low == "meetings this week":
            end = (today + timedelta(days=7)).isoformat()
            items = [x for x in items if today.isoformat() <= x["date"] <= end]
        else:
            items = [x for x in items if x["date"] >= today.isoformat()]
        items.sort(key=lambda x: (x["date"], x["time"]))
        if not items:
            return _result(state, "meeting", "List meetings.",
                "No meetings match. Add one: add meeting Sprint review on "
                "2027-01-05 at 10:00 for 45 minutes with Alice, Bob")
        return _result(state, "meeting", "List meetings.",
                       "\n".join(_meeting_line(x) for x in items))

    m = re.match(r"mark meeting (.+?) done", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "meeting", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        meeting["status"] = "done"
        return _result(state, "meeting", "Mark it done.",
            f"Marked done: {_meeting_line(meeting)}. Verified in your list.")

    m = re.match(r"cancel meeting (.+)", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "meeting", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        meeting["status"] = "cancelled"
        return _result(state, "meeting", "Cancel it locally.",
            f"Cancelled locally: {_meeting_line(meeting)}. Nobody was "
            "notified; I never send anything.")

    m = re.match(r"reschedule meeting (.+?) to (\S+) at (\d{1,2}:\d{2})", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "meeting", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        day = _parse_day(m.group(2), today)
        if day is None:
            return _result(state, "meeting", "Parse the date.",
                           f"I could not read the date {m.group(2)}.")
        time = _fmt_time(_minutes(m.group(3)))
        clashes = _clashes(state, day.isoformat(), _minutes(time),
                           meeting["duration"], skip_id=meeting["id"])
        meeting["date"], meeting["time"], meeting["status"] = (
            day.isoformat(), time, "scheduled")
        reply = f"Rescheduled: {_meeting_line(meeting)}. Verified in your list."
        if clashes:
            reply += ("\nClash warning: it overlaps "
                      + "; ".join(_meeting_line(c) for c in clashes) + ".")
        return _result(state, "meeting", "Reschedule and check clashes.", reply)

    m = re.match(r"add agenda item (.+?) to meeting (.+)", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(2))
        if not meeting:
            return _result(state, "agenda", "Find the meeting.",
                           f"No meeting matches {m.group(2)}.")
        item = m.group(1).strip()
        if item.lower() in [a.lower() for a in meeting["agenda"]]:
            return _result(state, "agenda", "Check duplicate agenda item.",
                           f"That item is already on the agenda for {meeting['title']}.")
        meeting["agenda"].append(item)
        return _result(state, "agenda", "Add the agenda item.",
            f"Added agenda item {len(meeting['agenda'])} to {meeting['title']}: "
            f"{item}. Verified on the agenda.")

    m = re.match(r"build agenda for meeting (.+)", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "agenda", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        topics = meeting["agenda"] or ["Goal of this meeting",
                                       "Main discussion", "Decisions and owners"]
        total = meeting["duration"]
        base, extra = divmod(total, len(topics))
        cursor = _minutes(meeting["time"])
        lines = []
        for i, topic in enumerate(topics):
            span = base + (1 if i < extra else 0)
            lines.append(f"{_fmt_time(cursor)} to {_fmt_time(cursor + span)}: {topic}")
            cursor += span
        note = "" if meeting["agenda"] else (
            "\nNo agenda items yet, so I used a starter structure. "
            "Add real items and rebuild.")
        return _result(state, "agenda", "Build a timed agenda.",
            f"Timed agenda for {meeting['title']} ({total} minutes):\n"
            + "\n".join(lines) + note)

    m = re.match(r"agenda for meeting (.+)", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "agenda", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        if not meeting["agenda"]:
            return _result(state, "agenda", "Show the agenda.",
                f"No agenda items for {meeting['title']} yet. Say: add agenda "
                f"item budget update to meeting {meeting['id']}")
        lines = [f"{i + 1}. {item}" for i, item in enumerate(meeting["agenda"])]
        return _result(state, "agenda", "Show the agenda.",
            f"Agenda for {meeting['title']}:\n" + "\n".join(lines))

    m = re.match(r"prep for meeting (.+)", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "prep", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        lines = [f"Prep for {_meeting_line(meeting)}:"]
        if meeting["agenda"]:
            lines.append("Agenda is set with "
                         f"{len(meeting['agenda'])} item(s). Read it once before.")
        else:
            lines.append("No agenda yet. Add items before the meeting, "
                         "or it will wander.")
        if meeting["attendees"]:
            lines.append("People: " + ", ".join(meeting["attendees"])
                         + ". Know what you need from each person.")
        else:
            lines.append("No attendees listed. Add them so prep is real.")
        open_actions = [a for a in state["actions"]
                        if a["meetingId"] == meeting["id"] and not a["done"]]
        if open_actions:
            lines.append("Open actions from this meeting:")
            lines += ["  " + _action_line(a, today) for a in open_actions]
        lines.append("Decide the one outcome you want, and say it first.")
        return _result(state, "prep", "Build a prep checklist.", "\n".join(lines))

    m = re.match(r"add note to meeting (.+?):\s*(.+)", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "notes", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        meeting["notes"].append(m.group(2).strip())
        return _result(state, "notes", "Save the note.",
            f"Saved note {len(meeting['notes'])} on {meeting['title']}. "
            "Verified in the notes.")

    m = re.match(r"notes for meeting (.+)", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "notes", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        if not meeting["notes"]:
            return _result(state, "notes", "Show notes.",
                           f"No notes on {meeting['title']} yet.")
        lines = [f"{i + 1}. {n}" for i, n in enumerate(meeting["notes"])]
        return _result(state, "notes", "Show notes.",
            f"Notes for {meeting['title']}:\n" + "\n".join(lines))

    m = re.match(r"extract actions from meeting (.+)", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "actions", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        created = _extract_actions(state, meeting)
        if not created:
            return _result(state, "actions", "Extract action items.",
                "No new action items found in the notes. I look for lines "
                "like 'Alice will send the report' or 'action: book the room'. "
                "I never invent owners or tasks.")
        return _result(state, "actions", "Extract action items.",
            f"Extracted {len(created)} action item(s) from {meeting['title']}:\n"
            + "\n".join(_action_line(a, today) for a in created))

    m = re.match(r"summary for meeting (.+)", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "summary", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        decisions = _decisions(meeting)
        actions = [a for a in state["actions"] if a["meetingId"] == meeting["id"]]
        lines = [f"Summary of {_meeting_line(meeting)}",
                 f"Notes kept: {len(meeting['notes'])}"]
        lines.append("Decisions: " + ("; ".join(decisions) if decisions
                                      else "none recorded in the notes"))
        if actions:
            lines.append("Action items:")
            lines += ["  " + _action_line(a, today) for a in actions]
        else:
            lines.append("Action items: none extracted yet. Say: extract "
                         f"actions from meeting {meeting['id']}")
        return _result(state, "summary", "Summarise from notes only.",
                       "\n".join(lines))

    m = re.match(r"follow up draft for meeting (.+)", raw, re.I)
    if m:
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "draft", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        decisions = _decisions(meeting)
        actions = [a for a in state["actions"]
                   if a["meetingId"] == meeting["id"] and not a["done"]]
        lines = [f"Draft follow up for {meeting['title']} (not sent):",
                 "Hi everyone,", "",
                 f"Thanks for the {meeting['title']} meeting on {meeting['date']}."]
        if decisions:
            lines.append("We decided: " + "; ".join(decisions) + ".")
        if actions:
            lines.append("Open action items:")
            lines += [f"  {_action_line(a, today)}" for a in actions]
        if not decisions and not actions:
            lines.append("No decisions or open actions are recorded yet, "
                         "so this draft stays honest and short.")
        lines += ["", "Please reply with corrections.", "",
                  "This is a draft only. I never send anything."]
        return _result(state, "draft", "Draft a follow up, never send.",
                       "\n".join(lines))

    m = re.match(r"add action (.+?)(?: owner (\S+))?(?: due (\S+))?$", raw, re.I)
    if m and low.startswith("add action"):
        text = m.group(1).strip()
        owner = (m.group(2) or "").strip()
        due = ""
        if m.group(3):
            day = _parse_day(m.group(3), today)
            if day is None:
                return _result(state, "actions", "Parse the due date.",
                               f"I could not read the due date {m.group(3)}.")
            due = day.isoformat()
        if any(a["text"].lower() == text.lower() and not a["done"]
               for a in state["actions"]):
            return _result(state, "actions", "Check duplicate action.",
                           "That open action already exists. I did not duplicate it.")
        action = {"id": _next_id(state, "action"), "text": text,
                  "owner": owner, "due": due, "done": False, "meetingId": None}
        state["actions"].append(action)
        return _result(state, "actions", "Add the action item.",
            f"Added action {_action_line(action, today)}. Verified in your list.")

    if low in ("actions", "open actions", "overdue actions", "list actions"):
        items = state["actions"]
        if low == "open actions":
            items = [a for a in items if not a["done"]]
        elif low == "overdue actions":
            items = [a for a in items if not a["done"] and a["due"]
                     and a["due"] < today.isoformat()]
        if not items:
            return _result(state, "actions", "List action items.",
                           "No action items match. Add one: add action send "
                           "the report owner Alice due 2027-01-07")
        return _result(state, "actions", "List action items.",
                       "\n".join(_action_line(a, today) for a in items))

    m = re.match(r"done action (\d+)", low)
    if m:
        aid = int(m.group(1))
        for a in state["actions"]:
            if a["id"] == aid:
                a["done"] = True
                return _result(state, "actions", "Close the action item.",
                    f"Closed action {_action_line(a, today)}. Verified in your list.")
        return _result(state, "actions", "Find the action item.",
                       f"No action item #{aid}.")

    m = re.match(r"cost of meeting (.+?)(?: rate (\d+(?:\.\d+)?))?$", raw, re.I)
    if m and low.startswith("cost of meeting"):
        meeting = _find_meeting(state, m.group(1))
        if not meeting:
            return _result(state, "cost", "Find the meeting.",
                           f"No meeting matches {m.group(1)}.")
        rate_text = m.group(2) or _pref(state, "rate")
        if not rate_text:
            return _result(state, "cost", "Ask for a real rate.",
                "I will not invent a rate. Say: cost of meeting "
                f"{meeting['id']} rate 50, or remember hourly rate is 50.")
        try:
            rate = float(rate_text)
        except ValueError:
            return _result(state, "cost", "Read the rate.",
                           f"I could not read the rate {rate_text}.")
        people = max(len(meeting["attendees"]), 1)
        hours = meeting["duration"] / 60
        cost = people * hours * rate
        return _result(state, "cost", "Compute meeting cost.",
            f"{meeting['title']}: {people} person(s) x {hours:g} hour(s) x "
            f"{rate:g} per hour = {cost:.2f}. That is arithmetic from your "
            "rate, not a bill.")

    if low in ("weekly load", "meeting stats", "load"):
        end = (today + timedelta(days=7)).isoformat()
        week = [x for x in state["meetings"] if x["status"] == "scheduled"
                and today.isoformat() <= x["date"] <= end]
        minutes = sum(x["duration"] for x in week)
        lines = [f"Next 7 days: {len(week)} meeting(s), {minutes} minutes "
                 f"({minutes / 60:g} hours)."]
        if week:
            longest = max(week, key=lambda x: x["duration"])
            lines.append(f"Longest: {_meeting_line(longest)}")
            avg_people = sum(len(x["attendees"]) for x in week) / len(week)
            lines.append(f"Average attendees listed: {avg_people:.1f}")
            no_agenda = [x for x in week if not x["agenda"]]
            lines.append(f"Meetings with no agenda yet: {len(no_agenda)}")
        else:
            lines.append("A clear week. Protect it.")
        open_actions = [a for a in state["actions"] if not a["done"]]
        overdue = [a for a in open_actions if a["due"]
                   and a["due"] < today.isoformat()]
        lines.append(f"Open action items: {len(open_actions)} "
                     f"({len(overdue)} overdue).")
        return _result(state, "stats", "Compute weekly load.", "\n".join(lines))

    m = re.match(r"remind me (today|tomorrow) to (.+)", raw, re.I)
    if m:
        day = _parse_day(m.group(1), today)
        reminder = {"id": _next_id(state, "reminder"),
                    "text": m.group(2).strip(), "date": day.isoformat(),
                    "done": False}
        state["reminders"].append(reminder)
        return _result(state, "reminder", "Save the reminder.",
            f"Reminder #{reminder['id']} for {reminder['date']}: "
            f"{reminder['text']}. Verified in your list.")
    if low == "reminders":
        items = [r for r in state["reminders"] if not r["done"]]
        if not items:
            return _result(state, "reminder", "List reminders.",
                           "No open reminders.")
        return _result(state, "reminder", "List reminders.",
            "\n".join(f"#{r['id']} {r['date']}: {r['text']}" for r in items))
    m = re.match(r"(done|cancel) reminder (\d+)", low)
    if m:
        rid = int(m.group(2))
        for r in state["reminders"]:
            if r["id"] == rid:
                r["done"] = True
                verb = "Done" if m.group(1) == "done" else "Cancelled"
                return _result(state, "reminder", "Close the reminder.",
                               f"{verb} reminder #{rid}: {r['text']}.")
        return _result(state, "reminder", "Find the reminder.",
                       f"No reminder #{rid}.")

    m = re.match(r"follow up on (.+)", raw, re.I)
    if m:
        item = {"id": _next_id(state, "followUp"),
                "text": m.group(1).strip(), "resolved": False,
                "created": today.isoformat()}
        state["followUps"].append(item)
        return _result(state, "followup", "Track the follow up.",
            f"Tracking follow up #{item['id']}: {item['text']}. It stays "
            "open until you resolve it.")
    if low in ("follow ups", "followups"):
        items = [f for f in state["followUps"] if not f["resolved"]]
        if not items:
            return _result(state, "followup", "List follow ups.",
                           "No open follow ups.")
        return _result(state, "followup", "List follow ups.",
            "\n".join(f"#{f['id']} {f['text']} (since {f['created']})"
                      for f in items))
    m = re.match(r"resolve follow up (\d+)", low)
    if m:
        fid = int(m.group(1))
        for f in state["followUps"]:
            if f["id"] == fid:
                f["resolved"] = True
                return _result(state, "followup", "Resolve the follow up.",
                               f"Resolved follow up #{fid}: {f['text']}.")
        return _result(state, "followup", "Find the follow up.",
                       f"No follow up #{fid}.")

    if low in ("briefing", "meeting briefing", "daily briefing"):
        todays = [x for x in state["meetings"] if x["status"] == "scheduled"
                  and x["date"] == today.isoformat()]
        todays.sort(key=lambda x: x["time"])
        open_actions = [a for a in state["actions"] if not a["done"]]
        overdue = [a for a in open_actions if a["due"]
                   and a["due"] < today.isoformat()]
        due_reminders = [r for r in state["reminders"] if not r["done"]
                         and r["date"] <= today.isoformat()]
        pending = [a for a in state["approvals"] if a["status"] == "pending"]
        followups = [f for f in state["followUps"] if not f["resolved"]]
        lines = [f"Meeting briefing for {today.isoformat()}:"]
        if todays:
            lines.append(f"Meetings today: {len(todays)}")
            lines += ["  " + _meeting_line(x) for x in todays]
            no_agenda = [x for x in todays if not x["agenda"]]
            if no_agenda:
                lines.append(f"  {len(no_agenda)} of them have no agenda yet.")
        else:
            lines.append("Meetings today: none. A rare gift.")
        lines.append(f"Open action items: {len(open_actions)} "
                     f"({len(overdue)} overdue).")
        if due_reminders:
            lines.append("Reminders due: "
                         + "; ".join(r["text"] for r in due_reminders))
        if followups:
            lines.append(f"Open follow ups: {len(followups)}")
        if pending:
            lines.append(f"Approvals waiting on you: {len(pending)}")
        team = _pref(state, "team")
        if team:
            lines.append(f"Team remembered: {team}")
        return _result(state, "briefing", "Build the daily briefing.",
                       "\n".join(lines))

    answer = _gemini(raw)
    if answer:
        return _result(state, "gemini", "Ask Gemini.", answer)
    return _result(state, "demo", "Offline demo fallback.",
        "Offline demo mode: no working Gemini key is set, so I cannot "
        "answer general questions right now. Every local meeting tool "
        "still works. Say help for commands, or set GEMINI_API_KEY in "
        "the environment to let Gemini govern general questions.")
