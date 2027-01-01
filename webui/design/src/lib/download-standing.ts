// Where a download under way stands: the words, said once.
//
// THE SERVER SERVES FACTS (`DownloadStanding` in the contract), read every ten seconds while one is under way; the card in « En
// cours » and the journey sheet read their words from here.
//
// WHAT IS SAID IS WHAT WAS READ: « retiré » only once the server says so, and while the torrent client is silent, the
// last state it gave with the time it gave it.
import i18next from "i18next";
import { written } from "./byte-size";
import { dayAndMonth, momentOf } from "./clock";
import type { Schemas } from "./contract-schemas";
import { rungName } from "./current-rung";
import type { FilingShare } from "./filing-progress";

/** What the server serves of a download under way. */
export type DownloadStanding = Schemas["DownloadStanding"];

/** The states a card names in its chip, in place of the step. */
const NAMED: ReadonlySet<DownloadStanding["state"]> = new Set(["paused", "still", "broken", "removed"]);

/** The states whose line on a card is their beginning. */
const DATED: ReadonlySet<DownloadStanding["state"]> = new Set(["still", "broken"]);

/** How long a download that receives nothing is left before another release may replace it, in seconds. */
const REPLACED_AFTER_S = 2 * 60 * 60;

/** What a float loses: 0.57 times 100 is 56.99…, and « 56 % » would contradict the client by one. */
const ROUNDING = 1e-6;

/**
 * The share downloaded, for its bar.
 *
 * ROUNDED DOWN: « 100 % » is only ever a download whose every byte is there.
 *
 * @param download The download.
 * @returns The share with its words; undefined for one the client holds no more.
 */
export function downloadShare(download: DownloadStanding): FilingShare | undefined {
  if (download.state === "removed") return undefined;
  const percent = written(Math.floor(download.progress * 100 + ROUNDING), 0);
  return { value: download.progress, label: i18next.t("surfaces.filing.share", { percent }) };
}

/**
 * The state a card or a journey's line says in place of the step's own words.
 *
 * @param download The download, if the rung carries one.
 * @returns The words; undefined for one whose step says enough.
 */
export function downloadChip(download: DownloadStanding | null | undefined): string | undefined {
  return download != null && NAMED.has(download.state) ? i18next.t(`surfaces.download.chip.${download.state}`) : undefined;
}

/**
 * What a card's chip says of a download: its state or its step, then how far it is.
 *
 * @param download The download.
 * @param step The step's own name.
 * @returns The words.
 */
export function downloadStep(download: DownloadStanding, step: string): string {
  const name = downloadChip(download) ?? step;
  const share = downloadShare(download);
  return share === undefined ? name : [name, share.label].join(" · ");
}

/**
 * Where a rung stands, in the words its card's chip takes: the sheet's season and the follow's panel say the same.
 *
 * @param rung The rung, its download with it where it carries one.
 * @returns The words.
 */
export function rungStanding(rung: { rung: string; state: string; download?: DownloadStanding | null }): string {
  const name = rungName(rung.rung, rung.state);
  return rung.download == null ? name : downloadStep(rung.download, name);
}

/**
 * What a download says of itself beside its figure: why it does not move, since when, and what will happen.
 *
 * @param download The download.
 * @param withheld Whether its replacement is held back: that sentence then says what will happen.
 * @param now The instant it is read at, in milliseconds.
 * @returns The sentences; none for one that runs and that the client says now.
 */
export function downloadSentences(download: DownloadStanding, withheld = false, now: number = Date.now()): string[] {
  const { knownAt, since, state } = download;
  const moment = (at: number) => momentOf(at, new Date(now));
  const said: string[] = [];
  if (state !== "running") {
    const dated = since != null && i18next.exists(`surfaces.download.since.${state}`);
    said.push(dated ? i18next.t(`surfaces.download.since.${state}`, { moment: moment(since) })
      : i18next.t(`surfaces.download.said.${state}`));
  }
  // NOTHING RECEIVED says from when: the engine replaces such a download once its deadline has passed.
  const from = state === "still" && download.progress === 0 && since != null ? since + REPLACED_AFTER_S : null;
  if (!withheld && from != null && from * 1000 > now) {
    said.push(i18next.t("surfaces.download.next.stillEmpty", { moment: moment(from) }));
  } else if (!withheld && i18next.exists(`surfaces.download.next.${state}`)) {
    said.push(i18next.t(`surfaces.download.next.${state}`));
  }
  if (knownAt != null) said.push(i18next.t("surfaces.download.knownAt", { moment: moment(knownAt) }));
  return said;
}

/**
 * The same on one line of a card, at a phone's width: the whole sentences are its journey's.
 *
 * A CLIENT THAT DOES NOT ANSWER IS SAID FIRST: what it last gave may be true no more.
 *
 * @param download The download.
 * @param now The instant it is read at, in milliseconds.
 * @returns The line; undefined for one that runs, or whose beginning nobody read.
 */
export function downloadCardLine(download: DownloadStanding, now: number = Date.now()): string | undefined {
  const { knownAt, since, state } = download;
  const moment = (at: number) => momentOf(at, new Date(now));
  if (knownAt != null) {
    // OF ANOTHER DAY, the day alone holds on the line: its hour is the journey's.
    const heard = new Date(knownAt * 1000);
    return heard.toDateString() === new Date(now).toDateString()
      ? i18next.t("surfaces.downloadCard.silent", { moment: moment(knownAt) })
      : i18next.t("surfaces.downloadCard.silentDay", { day: dayAndMonth(heard) });
  }
  if (state === "running" || (since == null && DATED.has(state))) return undefined;
  return i18next.t(`surfaces.downloadCard.${state}`, since == null ? {} : { moment: moment(since) });
}
