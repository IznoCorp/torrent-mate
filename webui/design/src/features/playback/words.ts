// What « Lecture » says of a playback, a viewing and a medium, in words a person who never met Plex's would read.
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { dayAndMonth, localDay, today } from "../../lib/clock";

type Played = Schemas["MediumPlayed"];

const say = (key: string, values: Record<string, string | number> = {}): string =>
  i18next.t(`screens.playback.${key}`, values);

const two = (value: number) => String(value).padStart(2, "0");

/**
 * A place in a medium, as a player writes it.
 *
 * @param milliseconds From the start.
 * @returns `mm:ss`, or `h:mm:ss` from an hour.
 */
export function placeOf(milliseconds: number): string {
  const all = Math.floor(milliseconds / 1000);
  const hours = Math.floor(all / 3600);
  const minutes = Math.floor((all % 3600) / 60);
  return hours ? `${hours}:${two(minutes)}:${two(all % 60)}` : `${two(minutes)}:${two(all % 60)}`;
}

/**
 * A length of time watched.
 *
 * @param seconds The length.
 * @returns « 49 min », « 1 h 12 ».
 */
export function lengthOf(seconds: number): string {
  const minutes = Math.round(seconds / 60);
  return minutes < 60
    ? say("duration.m", { m: minutes })
    : say("duration.h", { h: Math.floor(minutes / 60), mm: two(minutes % 60) });
}

/** The code of an episode, « S02E05 »; empty for what has none. */
export function codeOf(season: number | null | undefined, episode: number | null | undefined): string {
  return season == null || episode == null ? "" : `S${two(season)}E${two(episode)}`;
}

/** What a medium is called: the film's title, or the show's. */
export function titleOf(played: Played): string {
  return (played.kind === "episode" ? played.showTitle : played.title) || say("unknownTitle");
}

/** The line under the title: the episode and its name, or the film's year. */
export function subOf(played: Played): string {
  if (played.kind === "movie") return played.year ? say("filmYear", { year: played.year }) : say("film");
  return [codeOf(played.season, played.episode), played.title || say("unknownEpisode")].filter(Boolean).join(" · ");
}

/** A person's name, « Vous » for the reader. */
export const nameOf = (person: Schemas["Person"]): string => (person.me ? say("you") : person.name);

/**
 * What a playback or a viewing was on.
 *
 * @param device The device, when Plex still names it.
 * @param atHome True when it was on the server's own network: said alone, since anywhere else is where most people are.
 * @returns The words.
 */
export function deviceOf(device: Schemas["PlaybackDevice"] | undefined, atHome?: boolean | null): string {
  const name = device?.name || say("unknownDevice");
  return atHome === true ? say("onDevice", { device: name }) : name;
}

/** A bit rate in megabits a second, as the reader's language writes a figure. */
export function rateOf(kbps: number): string {
  const value = (kbps / 1000).toLocaleString(i18next.language, { maximumFractionDigits: 1 });
  return say("rate", { value });
}

/** Whether the server transforms what it sends. */
export const isConverted = (delivery: string | null | undefined): boolean => delivery === "converted";

/** How the server sends it, with the change of quality when it converts. */
export function sendingOf(delivery: string, from: string | null | undefined, to: string | null | undefined): string {
  if (!isConverted(delivery)) return say("asItIs");
  return from && to ? say("convertedFromTo", { from, to }) : say("converted");
}

/** The heading of a day of the history. */
export function dayHeadingOf(epoch: number): string {
  const instant = new Date(epoch * 1000);
  const day = localDay(instant);
  const current = today();
  if (day === current) return say("today");
  const [year, month, date] = current.split("-").map(Number);
  if (day === localDay(new Date(year, month - 1, date - 1))) return say("yesterday");
  const weekday = instant.toLocaleDateString(i18next.language, { weekday: "long" });
  const words = `${weekday} ${dayAndMonth(instant)}${instant.getFullYear() === year ? "" : ` ${instant.getFullYear()}`}`;
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** A date with no hour, « 14 novembre », with its year when it is not this one. */
export function dateOf(epoch: number): string {
  const instant = new Date(epoch * 1000);
  const year = Number(today().slice(0, 4));
  return instant.getFullYear() === year ? dayAndMonth(instant) : `${dayAndMonth(instant)} ${instant.getFullYear()}`;
}
