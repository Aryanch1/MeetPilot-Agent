# MeetPilot Agent

A Jarvis like meeting helper assistant by Aryanmouli Cherupalli. Talk to it in plain words. It keeps your meetings, warns you before you double book yourself, builds timed agendas, turns notes into decisions and action items, shows what a meeting costs, and drafts the follow up. It never sends, invites, books, records, or buys anything.

## What it does

- Meetings in plain words: add, list today or this week, mark done, cancel locally, reschedule. Duplicate meetings are refused and overlapping meetings get a clear clash warning.
- Timed agendas: add agenda items and MeetPilot splits the meeting duration across them with real clock times. No agenda yet means an honest starter structure, labelled as such.
- Prep checklists built from the actual agenda, attendees, and open actions.
- Notes that work: save notes on a meeting, then get a summary with the decisions it can see in your own words, and extract action items from lines like "Alice will send the report" or "action: book the room". It never invents owners or tasks.
- Action items with owners and due dates, overdue flags, and one word to close them.
- Meeting cost maths from your own hourly rate only. No rate given means no number invented.
- Weekly load: meeting count, total minutes and hours, longest meeting, average attendees, and how many meetings still have no agenda.
- Follow up drafts built from recorded decisions and open actions, always marked not sent.
- Preference memory you can view and clear: team, default duration, hourly rate.
- An approval inbox for destructive actions (delete all meetings, clear actions, forget everything) with risk labels, a plain consequence line, approve, reject, snooze, and edit, plus expiry after 48 hours.
- Reminders, follow up tracking that closes only when you resolve it, and a daily meeting briefing.
- Voice input and output where the platform allows, with typed fallback.

## How it works

Every command runs the same loop: understand the request, plan the step, use a real local tool, verify against the stored state, then report back. Nothing counts as done until it is checked against what is actually saved.

Gemini governs general questions when a key is present. The key lives only in the `GEMINI_API_KEY` environment variable on desktop and server, or pasted by you into the mobile app and stored only on your device. It is never in the code. With no working key, MeetPilot says plainly that it is in offline demo mode and every local meeting tool still works.

## Run it

Desktop (Python 3, standard library only):

```bash
python desktop/cli.py "briefing"
python desktop/cli.py            # interactive, type help
python desktop/app.py            # desktop window
```

Windows exe: download `MeetPilot.exe` from the Releases page (tag `exe-v1.0.0`), built by GitHub Actions with PyInstaller. Double click it, no install needed. The exe is unsigned, so Windows SmartScreen may ask you to confirm the first time.

Android: download `MeetPilot.apk` from the Releases page (tag `apk-v1.0.0`), built by GitHub Actions from the Expo app in this repo. It is signed with a debug key, so Android may ask you to allow installing from your browser or files the first time.

Mobile and web from source (Expo):

```bash
npm install
npm start          # Expo dev server
npm run web        # web version
npm run export:web # static web export
```

Tests:

```bash
python -m unittest discover -s tests   # 32 Python tests
npm test                               # 18 JavaScript engine tests
npm run typecheck
npm run lint
```

## Example session

Real output from a local run. The full 30 command trial is in `examples/trial-session.txt`.

```text
you> add meeting Sprint review on 2027-01-04 at 10:00 for 60 minutes with Alice, Bob, Carol
MeetPilot: Added meeting #1 Sprint review on 2027-01-04 at 10:00 for 60 minutes with Alice, Bob, Carol [scheduled]. Verified in your list.

you> add meeting Design sync on 2027-01-04 at 10:30 for 30 minutes with Dana
MeetPilot: Added meeting #2 Design sync on 2027-01-04 at 10:30 for 30 minutes with Dana [scheduled]. Verified in your list.
Clash warning: it overlaps #1 Sprint review on 2027-01-04 at 10:00 for 60 minutes with Alice, Bob, Carol [scheduled]. I added it anyway because you asked; reschedule one of them if that was not intended.

you> build agenda for meeting 1
MeetPilot: Timed agenda for Sprint review (60 minutes):
10:00 to 10:20: shipped work demo
10:20 to 10:40: blockers and risks
10:40 to 11:00: next sprint plan

you> extract actions from meeting 1
MeetPilot: Extracted 3 action item(s) from Sprint review:
#1 send the release notes (owner Alice) [open]
#2 fix the login bug (owner Bob) [open]
#3 book the demo room [open]

you> cost of meeting 1
MeetPilot: Sprint review: 3 person(s) x 1 hour(s) x 50 per hour = 150.00. That is arithmetic from your rate, not a bill.
```

## Tech used

Python 3 standard library for the desktop engine, CLI, and Tkinter window. Expo and React Native with TypeScript for the mobile and web app, sharing the same engine logic in JavaScript. Gemini for general questions when a key is present, with a clearly labelled offline demo fallback. GitHub Actions builds the Windows exe with PyInstaller and the Android APK with Expo prebuild.

## License

MIT License. Copyright (c) 2026 Aryanmouli Cherupalli.
