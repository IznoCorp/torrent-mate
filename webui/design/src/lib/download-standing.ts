// Where a download under way stands: the words, said once.
//
// THE SERVER SERVES FACTS (`DownloadStanding` in the contract), read at each cycle of the watcher; the card in « En
// cours » and the journey sheet read their words from here.
//
// WHAT IS SAID IS WHAT WAS READ: « retiré » only once the server says so, and while the torrent client is silent, the
// last state it gave with the time it gave it.
import i18next from "i18next";
import { written } from "./byte-size";
import { momentOf } from "./clock";
import type { Schemas } from "./contract-schemas";
import type { FilingShare } from "./filing-progress";

/** What the server serves of a download under way. */
export type DownloadStanding = Schemas["DownloadStanding"];

/** The states a card names in its chip, in place of the step. */
const NAMED: ReadonlySet<DownloadStanding["state"]> = new Set(["paused", "removed"]);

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
  const percent = written(Math.floor(download.progress * 100), 0);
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
  if (!withheld && i18next.exists(`surfaces.download.next.${state}`)) said.push(i18next.t(`surfaces.download.next.${state}`));
  if (knownAt != null) said.push(i18next.t("surfaces.download.knownAt", { moment: moment(knownAt) }));
  return said;
}
