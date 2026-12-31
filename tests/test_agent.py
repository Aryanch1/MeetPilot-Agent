"""MeetPilot tests. Author: Aryanmouli Cherupalli. MIT License."""

import os
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "desktop"))
from agent import blank_state, handle  # noqa: E402

NOW = datetime(2027, 1, 4, 9, 0, tzinfo=timezone.utc)


def run(state, *commands):
    reply = ""
    for command in commands:
        result = handle(state, command, now=NOW)
        state = result["state"]
        reply = result["reply"]
    return state, reply


class MeetPilotTests(unittest.TestCase):
    def setUp(self):
        self.state = blank_state()

    def test_help_lists_commands(self):
        _, reply = run(self.state, "help")
        self.assertIn("add meeting", reply)
        self.assertIn("never sends", reply)

    def test_add_meeting_and_list(self):
        state, reply = run(
            self.state,
            "add meeting Sprint review on 2027-01-05 at 10:00 for 45 minutes with Alice, Bob")
        self.assertIn("Added meeting #1 Sprint review", reply)
        self.assertEqual(len(state["meetings"]), 1)
        _, reply = run(state, "meetings")
        self.assertIn("Sprint review", reply)

    def test_duplicate_meeting_refused(self):
        state, _ = run(self.state, "add meeting Standup on 2027-01-05 at 09:00")
        state, reply = run(state, "add meeting Standup on 2027-01-05 at 09:00")
        self.assertIn("already exists", reply)
        self.assertEqual(len(state["meetings"]), 1)

    def test_clash_warning(self):
        state, _ = run(self.state, "add meeting A on 2027-01-05 at 10:00 for 60 minutes")
        _, reply = run(state, "add meeting B on 2027-01-05 at 10:30 for 30 minutes")
        self.assertIn("Clash warning", reply)

    def test_no_clash_when_adjacent(self):
        state, _ = run(self.state, "add meeting A on 2027-01-05 at 10:00 for 60 minutes")
        _, reply = run(state, "add meeting B on 2027-01-05 at 11:00 for 30 minutes")
        self.assertNotIn("Clash warning", reply)

    def test_bad_date_refused(self):
        state, reply = run(self.state, "add meeting X on someday at 10:00")
        self.assertIn("could not read the date", reply)
        self.assertEqual(len(state["meetings"]), 0)

    def test_default_duration_from_memory(self):
        state, _ = run(self.state, "remember default duration is 45",
                       "add meeting Planning on 2027-01-06 at 09:00")
        self.assertEqual(state["meetings"][0]["duration"], 45)

    def test_meetings_today_and_week(self):
        state, _ = run(self.state,
                       "add meeting Today one on 2027-01-04 at 10:00",
                       "add meeting Later on 2027-01-20 at 10:00")
        _, reply = run(state, "meetings today")
        self.assertIn("Today one", reply)
        self.assertNotIn("Later", reply)
        _, reply = run(state, "meetings this week")
        self.assertIn("Today one", reply)
        self.assertNotIn("Later", reply)

    def test_mark_done_and_cancel(self):
        state, _ = run(self.state, "add meeting A on 2027-01-05 at 10:00",
                       "add meeting B on 2027-01-05 at 12:00")
        state, reply = run(state, "mark meeting 1 done")
        self.assertIn("Marked done", reply)
        state, reply = run(state, "cancel meeting 2")
        self.assertIn("Nobody was notified", reply)
        _, reply = run(state, "meetings")
        self.assertIn("No meetings match", reply)

    def test_reschedule_with_clash(self):
        state, _ = run(self.state, "add meeting A on 2027-01-05 at 10:00 for 60 minutes",
                       "add meeting B on 2027-01-06 at 10:00 for 60 minutes")
        _, reply = run(state, "reschedule meeting 2 to 2027-01-05 at 10:30")
        self.assertIn("Rescheduled", reply)
        self.assertIn("Clash warning", reply)

    def test_agenda_add_duplicate_and_list(self):
        state, _ = run(self.state, "add meeting A on 2027-01-05 at 10:00",
                       "add agenda item budget update to meeting 1")
        state, reply = run(state, "add agenda item budget update to meeting 1")
        self.assertIn("already on the agenda", reply)
        _, reply = run(state, "agenda for meeting 1")
        self.assertIn("1. budget update", reply)

    def test_build_agenda_timed(self):
        state, _ = run(self.state,
                       "add meeting A on 2027-01-05 at 10:00 for 60 minutes",
                       "add agenda item first topic to meeting 1",
                       "add agenda item second topic to meeting 1")
        _, reply = run(state, "build agenda for meeting 1")
        self.assertIn("10:00 to 10:30: first topic", reply)
        self.assertIn("10:30 to 11:00: second topic", reply)

    def test_build_agenda_starter_when_empty(self):
        state, _ = run(self.state, "add meeting A on 2027-01-05 at 10:00 for 30 minutes")
        _, reply = run(state, "build agenda for meeting 1")
        self.assertIn("starter structure", reply)

    def test_prep_checklist(self):
        state, _ = run(self.state,
                       "add meeting A on 2027-01-05 at 10:00 with Alice")
        _, reply = run(state, "prep for meeting 1")
        self.assertIn("No agenda yet", reply)
        self.assertIn("Alice", reply)

    def test_notes_summary_decisions(self):
        state, _ = run(self.state, "add meeting A on 2027-01-05 at 10:00",
                       "add note to meeting 1: we decided to ship Friday",
                       "add note to meeting 1: general chat about hiring")
        _, reply = run(state, "summary for meeting 1")
        self.assertIn("Decisions: we decided to ship Friday", reply)
        self.assertIn("Notes kept: 2", reply)

    def test_extract_actions(self):
        state, _ = run(self.state, "add meeting A on 2027-01-05 at 10:00",
                       "add note to meeting 1: Alice will send the report",
                       "add note to meeting 1: action: book the room",
                       "add note to meeting 1: nothing to do here")
        state, reply = run(state, "extract actions from meeting 1")
        self.assertIn("Extracted 2", reply)
        self.assertEqual(state["actions"][0]["owner"], "Alice")
        _, reply = run(state, "extract actions from meeting 1")
        self.assertIn("No new action items", reply)

    def test_add_action_overdue_and_done(self):
        state, reply = run(self.state,
                           "add action send the report owner Alice due 2027-01-02")
        self.assertIn("OVERDUE", reply)
        _, reply = run(state, "overdue actions")
        self.assertIn("send the report", reply)
        state, reply = run(state, "done action 1")
        self.assertIn("[done]", reply)
        _, reply = run(state, "overdue actions")
        self.assertIn("No action items match", reply)

    def test_duplicate_action_refused(self):
        state, _ = run(self.state, "add action send the report")
        state, reply = run(state, "add action send the report")
        self.assertIn("already exists", reply)
        self.assertEqual(len(state["actions"]), 1)

    def test_cost_needs_rate_then_computes(self):
        state, _ = run(self.state,
                       "add meeting A on 2027-01-05 at 10:00 for 60 minutes with Alice, Bob")
        _, reply = run(state, "cost of meeting 1")
        self.assertIn("will not invent a rate", reply)
        _, reply = run(state, "cost of meeting 1 rate 50")
        self.assertIn("= 100.00", reply)

    def test_cost_uses_remembered_rate(self):
        state, _ = run(self.state, "remember hourly rate is 40",
                       "add meeting A on 2027-01-05 at 10:00 for 30 minutes with Alice")
        _, reply = run(state, "cost of meeting 1")
        self.assertIn("= 20.00", reply)

    def test_weekly_load(self):
        state, _ = run(self.state,
                       "add meeting A on 2027-01-05 at 10:00 for 60 minutes with Alice, Bob",
                       "add meeting B on 2027-01-06 at 10:00 for 30 minutes")
        _, reply = run(state, "weekly load")
        self.assertIn("2 meeting(s), 90 minutes", reply)
        self.assertIn("no agenda yet: 2", reply)

    def test_follow_up_draft_not_sent(self):
        state, _ = run(self.state, "add meeting A on 2027-01-05 at 10:00",
                       "add note to meeting 1: we agreed on the launch date",
                       "extract actions from meeting 1")
        _, reply = run(state, "follow up draft for meeting 1")
        self.assertIn("not sent", reply)
        self.assertIn("never send", reply)

    def test_memory_view_and_forget(self):
        state, _ = run(self.state, "remember team is Platform")
        _, reply = run(state, "what do you remember")
        self.assertIn("team is Platform", reply)
        state, reply = run(state, "forget team")
        self.assertIn("Forgot team", reply)
        self.assertEqual(state["preferences"], {})

    def test_delete_all_meetings_gated(self):
        state, _ = run(self.state, "add meeting A on 2027-01-05 at 10:00")
        state, reply = run(state, "delete all meetings")
        self.assertIn("Approval needed #1", reply)
        self.assertEqual(len(state["meetings"]), 1)
        state, reply = run(state, "reject 1")
        self.assertIn("Nothing was changed", reply)
        self.assertEqual(len(state["meetings"]), 1)
        state, _ = run(state, "delete all meetings")
        state, reply = run(state, "approve 2")
        self.assertIn("0 meetings remain", reply)
        self.assertEqual(len(state["meetings"]), 0)

    def test_clear_actions_gated_and_snooze_edit(self):
        state, _ = run(self.state, "add action send the report")
        state, _ = run(state, "clear actions")
        state, reply = run(state, "edit approval 1 checked twice")
        self.assertIn("still needs your yes", reply)
        state, reply = run(state, "snooze approval 1")
        self.assertIn("Snoozed #1", reply)
        state, reply = run(state, "approve 1")
        self.assertEqual(len(state["actions"]), 0)

    def test_approval_expiry(self):
        state, _ = run(self.state, "delete all meetings")
        later = datetime(2027, 1, 7, 10, 0, tzinfo=timezone.utc)
        result = handle(state, "approvals", now=later)
        self.assertIn("empty", result["reply"])

    def test_reminders_and_follow_ups(self):
        state, _ = run(self.state, "remind me tomorrow to prepare slides",
                       "follow up on budget approval")
        _, reply = run(state, "reminders")
        self.assertIn("prepare slides", reply)
        _, reply = run(state, "follow ups")
        self.assertIn("budget approval", reply)
        state, _ = run(state, "done reminder 1", "resolve follow up 1")
        _, reply = run(state, "briefing")
        self.assertNotIn("prepare slides", reply)

    def test_briefing(self):
        state, _ = run(self.state,
                       "add meeting Today one on 2027-01-04 at 10:00",
                       "add action overdue thing due 2027-01-01")
        _, reply = run(state, "briefing")
        self.assertIn("Meetings today: 1", reply)
        self.assertIn("1 overdue", reply)
        self.assertIn("no agenda yet", reply)

    def test_voice_fallback(self):
        _, reply = run(self.state, "voice")
        self.assertIn("typed fallback", reply)

    def test_demo_mode_honest(self):
        os.environ.pop("GEMINI_API_KEY", None)
        result = handle(self.state, "what is the capital of France", now=NOW)
        self.assertEqual(result["mode"], "demo")
        self.assertIn("Offline demo mode", result["reply"])

    def test_fake_key_falls_back(self):
        os.environ["GEMINI_API_KEY"] = "fake-key-for-test"
        try:
            result = handle(self.state, "hello there", now=NOW)
            self.assertEqual(result["mode"], "demo")
            self.assertIn("no working Gemini key", result["reply"])
        finally:
            os.environ.pop("GEMINI_API_KEY", None)

    def test_unknown_meeting(self):
        _, reply = run(self.state, "prep for meeting 99")
        self.assertIn("No meeting matches 99", reply)


if __name__ == "__main__":
    unittest.main()
