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

/**
 * Says one cron expression in words.
 *
 * FOUR SHAPES, AND THEY ARE THE ONES THE DATA HOLDS: every hour at a minute;
 * one or more hours every day; and one hour on one weekday. An expression
 * outside them answers with ITSELF rather than with a sentence — the engine's
 * own last resort, and the only honest one: a schedule nobody can read is not a
 * schedule that runs at midnight.
 *
 * @param expression The cron expression.
 * @returns The sentence, or the expression when it cannot be read.
 */
export function scheduleInWords(expression: string): string {
  const fields = expression.trim().split(/\s+/);
  if (fields.length !== 5) return expression;
  const [minute, hours, dayOfMonth, month, weekday] = fields;
  if (dayOfMonth !== "*" || month !== "*") return expression;
  if (!/^\d+$/.test(minute)) return expression;

  if (hours === "*" && weekday === "*") {
    return say("everyHourAtMinute", { minute: Number(minute) });
  }
  if (!/^\d+(,\d+)*$/.test(hours)) return expression;
  const said = hours
    .split(",")
    .map((hour) => say("clockTime", { hour: twoDigits(hour), minute: twoDigits(minute) }));
  if (/^\d$/.test(weekday)) {
    if (said.length !== 1) return expression;
    return say("onDayAt", { day: say(`days.${weekday}`), time: said[0] });
  }
  if (weekday !== "*") return expression;
  if (said.length === 1) return say("everyDayAt", { time: said[0] });
  return say("atTimes", {
    first: said.slice(0, -1).join(", "),
    last: said[said.length - 1],
  });
}

// The units a duration is written in, as the configuration's grammar names them, and their length in seconds —
// the largest first, so bare seconds are said in the largest unit they fill whole.
const DURATION_UNITS = [["w", 604_800], ["d", 86_400], ["h", 3_600], ["m", 60], ["s", 1]] as const;
// A duration as the configuration writes it: a whole number, then one unit.
const WRITTEN_DURATION = /^(\d+)\s*([smhdw])$/i;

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
 * Says one setting's value in the interface's own words.
 *
 * @param kind The setting's kind, as the contract names it.
 * @param value What the setting holds.
 * @param precision How many decimals the value is written with at least, when it has one.
 * @returns What the panel shows for it.
 */
export function settingInWords(
  kind: string,
  value: unknown,
  precision?: number,
): string {
  // AN EMPTY TEXT IS NOT SET: said as one, never drawn as nothing.
  if (value === null || value === undefined || value === "") return say("undefined");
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
    if (said.length <= NAMED_MEMBERS) return said.join(", ");
    return say("andMore", {
      named: said.slice(0, NAMED_MEMBERS).join(", "),
      rest: said.length - NAMED_MEMBERS,
    });
  }
  if (kind === "schedule") return scheduleInWords(String(value));
  return String(value);
}
