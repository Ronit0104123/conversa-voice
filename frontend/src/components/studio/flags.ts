import type { FlagType, LabelAnswer } from "@/lib/types";

/** Names for automatic flags (backend/app/quality/flags.py). */
export const FLAG_LABEL: Record<FlagType, string> = {
  cut_off: "cut off",
  late_end: "ended late",
  talked_over: "talked over",
  slow_reply: "slow reply",
  slow_tool: "slow tool",
  missed_speech: "missed speech",
  caller_correction: "caller corrected",
  agent_asked_again: "asked again",
  asr_mismatch: "second listen differs",
};

/** Reviewers' answers (backend/app/quality/labels.py). */
export const ANSWER_LABEL: Record<LabelAnswer, string> = {
  incomplete: "not finished",
  complete: "finished",
  unsure: "can't tell",
  corrected: "transcript corrected",
  confirmed: "confirmed",
  dismissed: "not a problem",
};

export const ENDPOINT_FLAGS: FlagType[] = ["cut_off", "late_end"];
export const TRANSCRIPT_FLAGS: FlagType[] = ["missed_speech", "caller_correction", "agent_asked_again", "asr_mismatch"];
