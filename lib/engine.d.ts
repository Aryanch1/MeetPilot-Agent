export interface MeetApproval {
  id: number; kind: string; title: string; risk: string;
  consequence: string; status: string; note: string; createdAt: string;
}
export interface MeetMeeting {
  id: number; title: string; date: string; time: string;
  duration: number; attendees: string[]; agenda: string[];
  notes: string[]; status: string;
}
export interface MeetAction {
  id: number; text: string; owner: string; due: string;
  done: boolean; meetingId: number | null;
}
export interface MeetReminder {
  id: number; text: string; date: string; done: boolean;
}
export interface MeetFollowUp {
  id: number; text: string; resolved: boolean; created: string;
}
export interface MeetState {
  preferences: Record<string, string>;
  meetings: MeetMeeting[];
  actions: MeetAction[];
  approvals: MeetApproval[];
  reminders: MeetReminder[];
  followUps: MeetFollowUp[];
  counters: {
    meeting: number; action: number; approval: number;
    reminder: number; followUp: number;
  };
}
export interface MeetResult {
  state: MeetState; tool: string; plan: string; reply: string;
  verified: boolean; mode: string;
}
export function blankState(): MeetState;
export function handle(
  state: MeetState,
  command: string,
  options?: { now?: Date | string; geminiAnswer?: string; mode?: string }
): MeetResult;
export function briefing(state: MeetState, now: Date): string;
