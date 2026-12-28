// Saying a setting's value in the interface's own words.
//
// ONE WRITER FOR EVERY SURFACE THAT SHOWS ONE, saved or still pending: Réglages,
// the setting's panel and a tracker's policy rows. It lives in `lib/` because
// two features read it (invariant 7: they never import each other).
//
// B-090 IS WHY THIS EXISTS. The contract carried `displayedValue` — the engine's
// `v` field, a French summary RENDERED for a screen — and 59 of the 159 fields
// differed from the value the setting actually holds. Two of them were LOSSY: a
// four-element list read « multi, vf, vostfr +1 » and an eighteen-file list read
// « paths.json5, disks.json5, categories.json5 +15 », so the fourth element and
// the last fifteen files could not be recovered by any reader of the contract.
//
// A PRE-FORMATTED FRENCH VALUE CANNOT FEED A CONTROL, which is what made this
// unavoidable rather than merely untidy: a panel with eight field kinds has to
// EDIT what it shows, and « 4 entrées » is not something an editor can open.
//
// EVERY RULE HERE IS READ OFF THE DATA, not invented: the contract serves the
// value and no rendering of it (K8-G7). A number is written in the interface's
// language, with a comma in French.
//
// WHAT IS NOT DERIVED, and it is named rather than guessed: seven number fields
// render a decimal the value does not carry (`4` shows as « 4,0 »). JSON has no
// float-ness to read, so the contract gains a PRECISION and the backend is asked
// for it (D7). Deriving it from the number would mean inventing it.

// THE WORDS ARE THE RESOURCES', not this file's. A formatter is as much a
// producer of interface copy as a component is, and CLAUDE.md's rule does not
// stop at the component boundary: « no UI string lives in the code ».
import i18next from "i18next";
import fr from "../i18n/fr.json";

/** How many members of a list are named before the rest are counted. */
const NAMED_MEMBERS = 3;

/**
 * One of the formatter's own words.
 *
 * @param key The key, under the `settingValue` namespace.
 * @param values What it interpolates, if anything.
 * @returns The word.
 */
function say(key: string, values?: Record<string, unknown>): string {
  return i18next.t(`settingValue.${key}`, values ?? {});
}

/**
 * Pads one number to two digits, the way a clock reads.
 *
 * @param value The number.
 * @returns Two digits.
 */
function twoDigits(value: number | string): string {
  return String(value).padStart(2, "0");
}

// One cron field as the scheduler's arithmetic reads it: `*`, a number or a range, an optional step, in a list.
const CRON_FIELD = /^(\*|\d+(-\d+)?)(\/\d+)?(,(\*|\d+(-\d+)?)(\/\d+)?)*$/;
// The range of each of the five fields, as the scheduler bounds them (`personalscraper/scheduler.py`): minute, hour,
// day of the month, month, day of the week (7 is Sunday again).
const CRON_BOUNDS: readonly (readonly [number, number])[] = [[0, 59], [0, 23], [1, 31], [1, 12], [0, 7]];

/**
 * Whether one part of a cron field stays in its field's range, as the scheduler reads it: a step of one or more,
 * and `low <= first <= last <= high`.
 *
 * @param part One member of the field's list: `*`, a number or a range, with an optional step.
 * @param low The field's smallest value.
 * @param high The field's largest value.
 * @returns True when the scheduler takes it.
 */
function cronPartInRange(part: string, low: number, high: number): boolean {
  const [body, step] = part.split("/");
  if (step !== undefined && Number(step) < 1) return false;
  if (body === "*") return true;
  const [first, last] = body.includes("-") ? body.split("-").map(Number)
    : [Number(body), step === undefined ? Number(body) : high];
  return low <= first && first <= last && last <= high;
}

/** Why a text is no schedule the scheduler takes. */
export type ScheduleFault =
  /** Not five fields, or a field the scheduler's grammar does not read. */
  | { kind: "shape" }
  /** One field out of its range: which, what was typed there, and the range. */
  | { kind: "field"; index: number; typed: string; low: number; high: number }
  /** Five fields in range that name a date no month holds (31 February). */
  | { kind: "never" };

// The longest each month runs, January first; February as a leap year has it.
const MONTH_DAYS = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];

/**
 * The values one cron field names, as the scheduler expands it.
 *
 * @param field The field, already checked in range.
 * @param low The field's smallest value.
 * @param high The field's largest value.
 * @returns Every value the field names.
 */
function cronValues(field: string, low: number, high: number): Set<number> {
  const values = new Set<number>();
  for (const part of field.split(",")) {
    const [body, step] = part.split("/");
    const [first, last] = body === "*" ? [low, high]
      : body.includes("-") ? body.split("-").map(Number)
      : [Number(body), step === undefined ? Number(body) : high];
    for (let value = first; value <= last; value += Number(step ?? 1)) values.add(value);
  }
  return values;
}

/**
 * Why a text is not a schedule the scheduler takes, or null when it is one.
 *
 * THE SERVER'S OWN RULES, mirrored (`personalscraper/scheduler.py`): five fields, each in its range, and a date
 * that comes some day. « 61 25 * * * » has the right shape and was refused for not having it; « 40 3 31 2 * » was
 * filed as a pending edit, and the save refused it as a schedule that never matches.
 *
 * @param expression The cron expression.
 * @returns The fault, or null.
 */
export function scheduleFault(expression: string): ScheduleFault | null {
  const fields = expression.trim().split(/\s+/);
  if (fields.length !== CRON_BOUNDS.length || !fields.every((field) => CRON_FIELD.test(field))) return { kind: "shape" };
  for (const [index, field] of fields.entries()) {
    const [low, high] = CRON_BOUNDS[index];
    if (!field.split(",").every((part) => cronPartInRange(part, low, high))) return { kind: "field", index, typed: field, low, high };
  }
  // A DAY OF THE MONTH FIRES ALONE only when no day of the week is named: named together, either fires.
  if (fields[2] !== "*" && fields[4] === "*") {
    const days = cronValues(fields[2], ...CRON_BOUNDS[2]);
    const months = cronValues(fields[3], ...CRON_BOUNDS[3]);
    const comes = [...months].some((month) => [...days].some((day) => day <= MONTH_DAYS[month - 1]));
    if (!comes) return { kind: "never" };
  }
  return null;
}

/**
 * Whether a text is a schedule the scheduler takes: five fields, each in its range, on a date that comes.
 *
 * @param expression The cron expression.
 * @returns True when it is one.
 */
export function validSchedule(expression: string): boolean {
  return scheduleFault(expression) === null;
}

/**
 * Several words as one enumeration: « lundi, mercredi et vendredi ».
 *
 * @param words The words, one at least.
 * @returns The enumeration.
 */
function enumerated(words: readonly string[]): string {
  if (words.length === 1) return words[0];
  return say("andLast", { first: words.slice(0, -1).join(", "), last: words[words.length - 1] });
}

/**
 * The step of a set of values spread evenly over its whole range, wrapping round: 12 for hours 3 and 15.
 *
 * @param values The values, ascending.
 * @param span How many values the range holds.
 * @returns The step, or null when the spread is not even.
 */
export function evenStep(values: readonly number[], span: number): number | null {
  const step = span / values.length;
  if (!Number.isInteger(step)) return null;
  return values.every((value, index) => value === values[0] + index * step) ? step : null;
}

/**
 * When in the day a schedule fires, in words.
 *
 * @param minutes The minutes it names, ascending.
 * @param hours The hours it names, ascending.
 * @returns The words.
 */
function momentsInWords(minutes: readonly number[], hours: readonly number[]): string {
  const everyHour = hours.length === 24;
  const clock = (hour: number, minute: number) => say("clockTime", { hour: twoDigits(hour), minute: twoDigits(minute) });
  if (minutes.length === 1) {
    if (everyHour) return say("everyHourAtMinute", { minute: minutes[0] });
    const step = evenStep(hours, 24);
    // TWO TIMES A DAY ARE NAMED; an even spread of three and more is an interval.
    if (step !== null && hours.length > 2) return say("everyHoursFrom", { hours: step, time: clock(hours[0], minutes[0]) });
    return say("atTime", { time: enumerated(hours.map((hour) => clock(hour, minutes[0]))) });
  }
  const step = minutes[0] === 0 ? evenStep(minutes, 60) : null;
  const often = step === null ? say("atMinutes", { minutes: enumerated(minutes.map(String)) })
    : step === 1 ? say("everyMinute") : say("everyMinutes", { minutes: step });
  return everyHour ? often : say("duringHours", { often, hours: enumerated(hours.map(String)) });
}

/**
 * The days a schedule fires on, in words.
 *
 * @param dayOfMonth The day-of-the-month field.
 * @param month The month field.
 * @param weekday The day-of-the-week field.
 * @returns The words, or null when it fires every day.
 */
function daysInWords(dayOfMonth: string, month: string, weekday: string): string | null {
  const parts: string[] = [];
  if (dayOfMonth !== "*") {
    const days = [...cronValues(dayOfMonth, ...CRON_BOUNDS[2])].sort((one, other) => one - other);
    parts.push(say(days.length === 1 ? "onMonthDay" : "onMonthDays", { days: enumerated(days.map((day) => (day === 1 ? say("firstOfMonth") : String(day)))) }));
  }
  if (weekday !== "*") {
    // SUNDAY IS 0 AND 7, and the week is read from Monday.
    const days = [...new Set([...cronValues(weekday, ...CRON_BOUNDS[4])].map((day) => day % 7))]
      .sort((one, other) => (one + 6) % 7 - (other + 6) % 7);
    if (days.length < 7 || parts.length > 0) {
      parts.push(say(days.length === 1 ? "onWeekday" : "onWeekdays", { days: enumerated(days.map((day) => say(`days.${day}`))) }));
    }
  }
  // NAMED TOGETHER, EITHER FIRES: a day of the month and a day of the week are an « or », never an « and ».
  const days = parts.length === 2 ? say("eitherDay", { first: parts[0], second: parts[1] }) : (parts[0] ?? null);
  if (month === "*") return days;
  const name = new Intl.DateTimeFormat(i18next.language, { month: "long", timeZone: "UTC" });
  const months = [...cronValues(month, ...CRON_BOUNDS[3])].sort((one, other) => one - other);
  if (months.length === 12) return days;
  const said = say("inMonths", { months: enumerated(months.map((one) => name.format(new Date(Date.UTC(2024, one - 1, 1))))) });
  return days === null ? said : `${days}, ${said}`;
}

/**
 * Says one cron expression in words.
 *
 * EVERY SCHEDULE THE SCHEDULER TAKES HAS WORDS: a code typed by hand is read back in the panel, and one that only
 * answered with itself said nothing. An expression it refuses answers with ITSELF rather than with a sentence: a
 * schedule nobody can read is not a schedule that runs at midnight, and no clock reads « 25 h 61 ».
 *
 * @param expression The cron expression.
 * @returns The sentence, or the expression when the scheduler does not take it.
 */
export function scheduleInWords(expression: string): string {
  if (!validSchedule(expression)) return expression;
  const [minute, hour, dayOfMonth, month, weekday] = expression.trim().split(/\s+/);
  const ascending = (field: string, index: number) => [...cronValues(field, ...CRON_BOUNDS[index])].sort((one, other) => one - other);
  const minutes = ascending(minute, 0);
  const hours = ascending(hour, 1);
  const days = daysInWords(dayOfMonth, month, weekday);
  if (minutes.length === 1 && hours.length === 1) {
    const time = say("clockTime", { hour: twoDigits(hours[0]), minute: twoDigits(minutes[0]) });
    if (days === null) return say("everyDayAt", { time });
    if (/^\d$/.test(weekday) && dayOfMonth === "*" && month === "*") {
      return say("onDayAt", { day: say(`days.${Number(weekday) % 7}`), time });
    }
  }
  const moments = momentsInWords(minutes, hours);
  return days === null ? moments : `${moments}, ${days}`;
}

// The units a duration is written in, as the configuration's grammar names them, and their length in seconds —
// the largest first, so bare seconds are said in the largest unit they fill whole.
const DURATION_UNITS = [["w", 604_800], ["d", 86_400], ["h", 3_600], ["m", 60], ["s", 1]] as const;
// A duration as the configuration writes it: a whole number, then one unit.
const WRITTEN_DURATION = /^(\d+)\s*([smhdw])$/i;
// A duration as the configuration TAKES it when typed: the same, with nothing between the number and its unit
// (`conf/models/_duration.py` refuses a sign, a decimal, a space inside and a bare number).
const TYPED_DURATION = /^\d+[smhdw]$/i;

/**
 * Whether a typed text is a duration the configuration takes.
 *
 * @param text What was typed.
 * @returns True when it is a whole number followed by one of s, m, h, d, w.
 */
export function validDuration(text: string): boolean {
  return TYPED_DURATION.test(text.trim());
}

// A size as the ranking file writes a threshold: a number, then a decimal unit.
const WRITTEN_SIZE = /^(\d+(?:\.\d+)?)\s*([kmgt]b)$/i;

/**
 * A ranking threshold's « at » in the interface's words: a size in its unit (« 1 Go »), anything else as it is.
 *
 * @param at The threshold as the file writes it.
 * @returns What the editor prints.
 */
export function thresholdInWords(at: unknown): string {
  const size = WRITTEN_SIZE.exec(String(at).trim());
  if (size === null) return String(at);
  return `${settingInWords("number", Number(size[1]))} ${i18next.t(`settings.units.${size[2].toLowerCase()}`)}`;
}

/**
 * A duration in the interface's words: « 72 heures », « 5 jours ».
 *
 * @param value The duration as served: the configuration's text (`<int><unit>`, the unit one of s, m, h, d, w)
 *     or whole seconds.
 * @returns The duration in words; a value that is neither is said as served.
 */
function durationInWords(value: unknown): string {
  if (typeof value === "number" && Number.isInteger(value) && value >= 0) {
    const [unit, length] = DURATION_UNITS.find(([, seconds]) => value % seconds === 0 && value >= seconds) ?? ["s", 1];
    return say(`duration.${unit}`, { count: value / length });
  }
  const written = WRITTEN_DURATION.exec(String(value).trim());
  if (written === null) return String(value);
  const count = Number(written[1]);
  // ZERO HAS ONE WORDING, whatever unit the file wrote it in: « 0h » is the nothing whole seconds say « 0 seconde ».
  return say(`duration.${count === 0 ? "s" : written[2].toLowerCase()}`, { count });
}

/**
 * What a setting emptied on purpose says in place of a value: « aucune valeur » read as a threshold nobody had set,
 * over an alert that was switched off.
 *
 * @param key The setting's key; a tracker's entry stands under `*` in the table.
 * @returns The words, or undefined for a setting whose emptiness has no effect of its own.
 */
export function withoutValue(key: string): string | undefined {
  const held = i18next.getResource?.(i18next.resolvedLanguage ?? i18next.language, "translation", "settings.withoutValue");
  const table: Record<string, string> = held ?? fr.settings.withoutValue;
  return table[key.replace(/^(tracker\.providers)\.[^.]+\./, "$1.*.")];
}

/**
 * Says one setting's value in the interface's own words.
 *
 * @param kind The setting's kind, as the contract names it.
 * @param value What the setting holds.
 * @param precision How many decimals the value is written with at least, when it has one.
 * @param whole Whether a list names every member: the setting's panel, whose field lists them all just above. A
 *     row keeps the cut, for its width.
 * @returns What the panel shows for it.
 */
export function settingInWords(
  kind: string,
  value: unknown,
  precision?: number,
  whole = false,
): string {
  // AN EMPTY TEXT IS NOT SET: said as one, never drawn as nothing. A job with no schedule of its own still runs, at
  // the default one (`app/schedulers/jobs.py`).
  if (value === null || value === undefined || value === "") return say(kind === "schedule" ? "defaultSchedule" : "undefined");
  // A SWITCH'S VALUE IS SAID IN THE SWITCH'S WORD: the field says « actif »,
  // and a saved value saying « oui » for it gave one value two words.
  if (typeof value === "boolean") return i18next.t(value ? "states.active" : "states.inactive");
  // A DURATION IS SAID IN WORDS (row 836, L15): the catalogue serves the configuration's own text (« 72h ») or
  // its seconds, never a sentence.
  if (kind === "duration") return durationInWords(value);
  if (typeof value === "number") {
    // THE PRECISION IS THE CONTRACT'S, never derived. `4` and `4.0` are one
    // number in JSON and two different settings on screen — a size in whole
    // gigabytes and a ratio written to one decimal — and only the schema knows
    // which. Absent, the number says itself. NEVER ROUNDED, so a value typed and
    // not yet written reads as it will be saved; never grouped, a port is no sum.
    return new Intl.NumberFormat(i18next.language, {
      useGrouping: false,
      minimumFractionDigits: precision ?? 0,
      maximumFractionDigits: 20,
    }).format(value);
  }
  if (Array.isArray(value)) {
    if (value.length === 0) return say("none");
    // A LIST OF THINGS IS COUNTED, a list of words is named. The difference is
    // what the members ARE: a disk or a staging directory is an entry with
    // fields, and naming three of eight would say less than counting them.
    if (value.some((member) => typeof member === "object" && member !== null)) {
      return say("entries", { count: value.length });
    }
    const said = value.map(String);
    if (whole || said.length <= NAMED_MEMBERS) return said.join(", ");
    return say("andMore", {
      named: said.slice(0, NAMED_MEMBERS).join(", "),
      rest: said.length - NAMED_MEMBERS,
    });
  }
  if (kind === "schedule") return scheduleInWords(String(value));
  return String(value);
}
