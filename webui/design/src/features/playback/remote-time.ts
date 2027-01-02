// The times the remote says: a length in words, and the hour a playback ends.
import i18next from "i18next";

const say = (key: string, values: Record<string, string | number>): string =>
  i18next.t(`screens.playback.remote.time.${key}`, values);

const two = (value: number) => String(value).padStart(2, "0");

/**
 * A length in words: hours and minutes, the seconds only under an hour.
 *
 * @param seconds The length.
 * @returns « 31 min », « 1 h 12 min », « 10 s ».
 */
export function spokenOf(seconds: number): string {
  const all = Math.max(0, Math.round(seconds));
  const hours = Math.floor(all / 3600);
  const minutes = Math.floor(all / 60) % 60;
  const rest = all % 60;
  const words = [
    hours ? say("h", { h: hours }) : "",
    minutes ? say("min", { min: minutes }) : "",
    !hours && rest ? say("s", { s: rest }) : "",
  ].filter(Boolean).join(" ");
  return words || say("s", { s: 0 });
}

/** What is left, said to the minute above. */
export const restOf = (seconds: number): string => spokenOf(Math.ceil(seconds / 60) * 60);

/**
 * The hour a playback ends.
 *
 * @param clock The instant now, epoch milliseconds.
 * @param left What is left, seconds.
 * @returns « 21 h 42 », on the reader's own clock.
 */
export function endHourOf(clock: number, left: number): string {
  const end = new Date(clock + left * 1000);
  return say("hour", { h: end.getHours(), mm: two(end.getMinutes()) });
}
