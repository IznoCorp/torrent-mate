// Today's date, as every surface that compares a date with it reads it.
//
// ONE CLOCK, AND IT CAN BE FROZEN. A season « à venir » and an episode « diffusé
// le » are both a comparison with today, and a prototype whose today moved with
// the wall clock would draw a different page every day it is opened — nothing
// could be compared with a recorded reference. So the boot may freeze it: with
// the mock layer built in, `app/shell.tsx` fills it with the layer's own frozen
// instant, and the dates the layer answers and the day the page compares them
// with are then one day. Without the layer it is the real date.
//
// A DOOR, not a constant, because what freezes it is the boot's business and
// `lib/` may not import the mock layer (only `app/` may).
import i18next from "i18next";

// The frozen day, once the boot has filled it; the real date until then.
let frozen: string | undefined;

/**
 * Freezes today's date, from the boot.
 *
 * @param date The day, as `YYYY-MM-DD`.
 */
export function freezeClock(date: string): void {
  frozen = date;
}

/**
 * Sets the page's clock at boot: frozen on the layer's day, or left real.
 *
 * THE DESIGN HOST READS THE REAL CLOCK (the operator, 2026-10-04; Q6 = B): it
 * is where the interface is developed against the real server, whose dates are
 * today's. Every other build freezes it, so what the unit
 * suite reads stays comparable.
 *
 * @param designHost Whether this is the design host's build.
 * @param frozenDay The layer's frozen day, as `YYYY-MM-DD`.
 */
export function bootClock(designHost: boolean, frozenDay: string): void {
  if (!designHost) freezeClock(frozenDay);
}

/**
 * Today's date.
 *
 * @returns The frozen day when the boot froze one, else the reader's own day — both as
 *     `YYYY-MM-DD`, the form the dates it is compared with are written in. NEVER THE UTC DAY: from midnight to one or
 *     two o'clock in Paris it is still yesterday's, and an episode of the day read as not aired.
 */
export function today(): string {
  return frozen ?? localDay(new Date());
}

/**
 * The instant the page reads « now » at, for what is compared with the layer's own dates.
 *
 * FROZEN WITH THE DAY: a deadline the layer serves is near or far from the layer's today, and read
 * against the wall clock the same seed would draw another page as the real date moves.
 *
 * @returns The frozen day's noon UTC when the boot froze one, else the real instant.
 */
export function pageNow(): Date {
  return frozen === undefined ? new Date() : new Date(epochOfDay(frozen) * 1000);
}

/**
 * Whether an instant falls on the reader's present day.
 *
 * @param epoch The instant, epoch seconds.
 * @returns True when it does, in the reader's own time zone.
 */
export function isToday(epoch: number): boolean {
  return new Date(epoch * 1000).toDateString() === new Date().toDateString();
}

/**
 * The time of day an instant falls on, as a sentence names it.
 *
 * @param epoch The instant, epoch seconds.
 * @returns The hour and the minute, in the interface's language.
 */
export function timeOfDay(epoch: number): string {
  const instant = new Date(epoch * 1000);
  return hourAndMinute(instant.getHours(), instant.getMinutes());
}

/**
 * An hour and its minute, as every sentence of the interface writes them: « 3 h 40 », « 03:40 » in English.
 *
 * THE ONE WRITING: a card said « 03 h 40 » of the very search its panel said « 3 h 40 » of.
 *
 * @param hour The hour, 0 to 23.
 * @param minute The minute.
 * @returns The time of day, in the interface's language.
 */
export function hourAndMinute(hour: number, minute: number): string {
  // ENGLISH WRITES « 03:40 »: each language says how many digits its hour holds.
  const digits = Number(i18next.t("surfaces.clock.hourDigits"));
  return i18next.t("surfaces.clock.timeOfDay", {
    hour: String(hour).padStart(digits, "0"), minute: String(minute).padStart(2, "0"),
  });
}

/**
 * The moment an instant falls on, as « depuis … » names it: its time alone on
 * the day it is read, the day and the time before it — « 2 h 00 » about a
 * tracker down since 12 September read as this morning (M4 of the lot's
 * reading).
 *
 * READ AGAINST THE WALL CLOCK, not the frozen day: what « since » names — a
 * block, a service down — is posed and served against the instant it is read
 * at, never against the layer's frozen catalogue day.
 *
 * @param epoch The instant, epoch seconds.
 * @param now The moment it is read at.
 * @returns The moment, in the interface's language.
 */
export function momentOf(epoch: number, now: Date = new Date()): string {
  const instant = new Date(epoch * 1000);
  if (instant.toDateString() === now.toDateString()) return timeOfDay(epoch);
  return i18next.t("surfaces.clock.dayAndTime", {
    day: dayAndMonth(instant),
    time: timeOfDay(epoch),
  });
}

// ONE FORMATTER PER LANGUAGE: building one costs far more than using it, and a re-read draws a page's
// lines many times over — Système's pull wheel stopped late on a slow processor.
const dayAndMonthFormats = new Map<string, Intl.DateTimeFormat>();

/**
 * The day and the month an instant falls on.
 *
 * @param instant The instant.
 * @returns Them, in the interface's language.
 */
export function dayAndMonth(instant: Date): string {
  let format = dayAndMonthFormats.get(i18next.language);
  if (format === undefined) {
    format = new Intl.DateTimeFormat(i18next.language, { day: "numeric", month: "long" });
    dayAndMonthFormats.set(i18next.language, format);
  }
  return format.formatToParts(instant).map(({ type, value }) => (type === "day" ? dayInMonth(Number(value)) : value)).join("");
}

/**
 * A day of the month as a date writes it: French says its first « 1er », every other day by its number.
 *
 * @param day The day, 1 to 31.
 * @returns The words, in the interface's language.
 */
export function dayInMonth(day: number): string {
  return day === 1 ? i18next.t("settingValue.firstOfMonth") : String(day);
}

/**
 * A moment, as a sentence says it: the day and the month.
 *
 * The one date a row says about when something began — a follow's « suivi
 * depuis le », a tracker's « ajouté le » — read off an epoch the server serves,
 * never off a string it pre-formatted (K3-G10).
 *
 * @param epochSeconds The moment, Unix-epoch seconds.
 * @returns The day in the interface's language.
 */
export function dayOf(epochSeconds: number): string {
  return dayAndMonth(new Date(epochSeconds * 1000));
}

/**
 * A moment as a ladder line and a decision say it: the day, then the time — « 10 août, 1 h 12 ».
 *
 * The one wording of a rung passed and of a decision filed or settled, read off the epoch the
 * server serves, never off a string it pre-formatted (K4b-G3).
 *
 * @param epochSeconds The moment, Unix-epoch seconds.
 * @returns The day and the time in the interface's language.
 */
export function stampOf(epochSeconds: number): string {
  return i18next.t("surfaces.clock.stamp", {
    day: dayOf(epochSeconds),
    time: timeOfDay(epochSeconds),
  });
}

/**
 * A moment as a decision says it: today or yesterday by name, an older day by its date — « aujourd'hui,
 * 6 h 16 », « hier, 22 h 51 », « 15 juillet, 14 h 52 ».
 *
 * THE WORDS THE MAQUETTE SHOWS, read off the epoch the server serves (K4b-G3): the day is named
 * against the interface's today, frozen with the mock layer, so the same seed reads the same page.
 *
 * @param epochSeconds The moment, Unix-epoch seconds.
 * @returns The day and the time in the interface's language.
 */
export function dayStampOf(epochSeconds: number): string {
  const day = localDay(new Date(epochSeconds * 1000));
  const time = timeOfDay(epochSeconds);
  const current = today();
  if (day === current) return i18next.t("surfaces.clock.today", { time });
  const [year, month, date] = current.split("-").map(Number);
  if (day === localDay(new Date(year, month - 1, date - 1))) return i18next.t("surfaces.clock.yesterday", { time });
  return stampOf(epochSeconds);
}

/**
 * The local day an instant falls on, in the form `today()` answers.
 *
 * @param instant The instant.
 * @returns Its day, `YYYY-MM-DD`, in the reader's zone.
 */
export function localDay(instant: Date): string {
  const two = (value: number) => String(value).padStart(2, "0");
  return `${instant.getFullYear()}-${two(instant.getMonth() + 1)}-${two(instant.getDate())}`;
}

// A minute and an hour, in seconds.
const MINUTE_S = 60;
const HOUR_MINUTES = 60;

/**
 * How long a rung in motion has been going, as its line says it — « en cours depuis 4 min ».
 *
 * RELATIVE, computed from the epoch it started at and the reader's now (K4b-G3), in whole
 * minutes, the words the run list uses for a passage under way; under the first minute in
 * words, as « 0 min » would read as not begun; past the hour, in hours and minutes alone: the line's mark says it runs,
 * and the whole phrase wrapped beside « bande-annonce récupérée » at 360 px.
 *
 * @param epochSeconds When it started, Unix-epoch seconds.
 * @param now The instant it is read at, epoch milliseconds.
 * @returns The elapsed time in words.
 */
export function runningSince(epochSeconds: number, now: number = Date.now()): string {
  const minutes = Math.floor(Math.max(0, now / 1000 - epochSeconds) / MINUTE_S);
  if (minutes === 0) return i18next.t("surfaces.ladder.nowJustNow");
  if (minutes < HOUR_MINUTES) return i18next.t("surfaces.ladder.nowSince", { count: minutes });
  return i18next.t("surfaces.ladder.nowSinceHours", {
    hours: Math.floor(minutes / HOUR_MINUTES),
    minutes: String(minutes % HOUR_MINUTES).padStart(2, "0"),
  });
}

// Noon, in hours: a bare day read at noon UTC is the same day in every zone the interface runs in.
const NOON_UTC = 12;

/**
 * The instant a bare day stands for, as the layer and an optimistic write date a day with it.
 *
 * @param date The day, `YYYY-MM-DD`.
 * @returns Its noon UTC, epoch seconds.
 */
export function epochOfDay(date: string): number {
  const [year, month, day] = date.split("-").map(Number);
  return Date.UTC(year, month - 1, day, NOON_UTC) / 1000;
}

/**
 * A calendar date as the sheet writes it: the day, the month's short name, the year.
 *
 * @param iso The date, as `YYYY-MM-DD`.
 * @returns The written date, or null when there is none — an announced episode
 *     often has no air date yet, and the caller decides what to show instead.
 */
export function dateLabel(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const [year, month, day] = iso.split("-").map(Number);
  const names = i18next.t("common.monthsShort", { returnObjects: true }) as string[];
  return `${dayInMonth(day)} ${names[month - 1]} ${year}`;
}

/** One format per language: building one costs more than using it, and a drag says a month at every step. */
const monthFormats = new Map<string, Intl.DateTimeFormat>();

/**
 * A month as it is said: its name and its year.
 *
 * @param month The month, as `YYYY-MM`.
 * @returns The words, in the interface's language.
 */
export function monthOf(month: string): string {
  const [year, rank] = month.split("-").map(Number);
  let format = monthFormats.get(i18next.language);
  if (format === undefined) {
    format = new Intl.DateTimeFormat(i18next.language, { month: "long", year: "numeric" });
    monthFormats.set(i18next.language, format);
  }
  return format.format(new Date(year, rank - 1, 1));
}
