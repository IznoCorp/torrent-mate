// A schedule as a person chooses it — at an interval, each day, each week — and the cron code it stands for.
//
// THE FILE KEEPS THE CODE, the panel offers the choice. A code none of the three choices says is typed as a code, and
// one of them that is READ gives back the very text the file holds: only a choice changed writes a new code, so
// « Valider » over a panel nobody touched changes nothing.
import { evenStep, validSchedule } from "../../lib/setting-words";

/** How often: at an interval of hours, each day at a time, or each week on a day at a time. */
export type ScheduleChoice =
  | { kind: "hours"; every: number; time: string }
  | { kind: "day"; time: string }
  | { kind: "week"; weekday: number; time: string };

/** What the field offers: the three choices, and the code itself. */
export type ScheduleKind = ScheduleChoice["kind"] | "code";

/** The kinds, in the order they are offered. */
export const SCHEDULE_KINDS: readonly ScheduleKind[] = ["hours", "day", "week", "code"];

/** The intervals offered: those a day holds a whole number of, so the passes keep the same hours every day. */
export const INTERVALS: readonly number[] = [1, 2, 3, 4, 6, 8, 12];

const HOURS_A_DAY = 24;
/** The time a choice starts from when the schedule had none. */
const DEFAULT_TIME = "03:00";

/** Two digits, as a time field reads them. */
const two = (value: number): string => String(value).padStart(2, "0");

/**
 * The hours one cron field names, when it is written plainly: `*`, `*` over a step, or a list of hours.
 *
 * @param field The field.
 * @returns The hours, ascending, or null for any other writing.
 */
function hoursOf(field: string): number[] | null {
  const step = /^\*(?:\/(\d+))?$/.exec(field);
  if (step !== null) {
    const by = Number(step[1] ?? 1);
    return Array.from({ length: Math.ceil(HOURS_A_DAY / by) }, (_, index) => index * by);
  }
  if (!/^\d+(,\d+)*$/.test(field)) return null;
  return [...new Set(field.split(",").map(Number))].sort((one, other) => one - other);
}

/**
 * The choice a code stands for.
 *
 * @param code The cron code.
 * @returns The choice, or null when the code says something else, or is none the scheduler takes.
 */
export function choiceOf(code: string): ScheduleChoice | null {
  if (!validSchedule(code)) return null;
  const [minute, hour, dayOfMonth, month, weekday] = code.trim().split(/\s+/);
  if (dayOfMonth !== "*" || month !== "*" || !/^\d+$/.test(minute)) return null;
  const hours = hoursOf(hour);
  if (hours === null) return null;
  const time = `${two(hours[0])}:${two(Number(minute))}`;
  if (hours.length === 1) {
    if (weekday === "*") return { kind: "day", time };
    return /^\d$/.test(weekday) ? { kind: "week", weekday: Number(weekday) % 7, time } : null;
  }
  const every = evenStep(hours, HOURS_A_DAY);
  return weekday === "*" && every !== null && INTERVALS.includes(every) ? { kind: "hours", every, time } : null;
}

/**
 * The code a choice is written as.
 *
 * @param choice The choice; one with no time yet stands for no code.
 * @returns The cron code, or an empty text.
 */
export function codeOf(choice: ScheduleChoice): string {
  const read = /^(\d{2}):(\d{2})/.exec(choice.time);
  if (read === null) return "";
  const [hour, minute] = [Number(read[1]), Number(read[2])];
  if (choice.kind === "day") return `${minute} ${hour} * * *`;
  if (choice.kind === "week") return `${minute} ${hour} * * ${choice.weekday}`;
  if (choice.every === 1) return `${minute} * * * *`;
  const first = hour % choice.every;
  if (first === 0) return `${minute} */${choice.every} * * *`;
  const hours = Array.from({ length: HOURS_A_DAY / choice.every }, (_, index) => first + index * choice.every);
  return `${minute} ${hours.join(",")} * * *`;
}

/**
 * The choice of another kind, keeping the time of the one it replaces.
 *
 * @param kind The kind asked.
 * @param from The choice in force, or null when a code stood there.
 * @returns The choice.
 */
export function choiceAs(kind: ScheduleChoice["kind"], from: ScheduleChoice | null): ScheduleChoice {
  const time = from?.time || DEFAULT_TIME;
  if (kind === "hours") return { kind, every: from?.kind === "hours" ? from.every : 6, time };
  if (kind === "week") return { kind, weekday: from?.kind === "week" ? from.weekday : 1, time };
  return { kind, time };
}
