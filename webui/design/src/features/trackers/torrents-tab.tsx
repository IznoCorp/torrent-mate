// The « Torrents » tab: every entry the download client runs, once per tracker.
//
// ONE CARD PER ENTRY, never folded: a torrent cross-seeded onto two trackers is
// two cards, each with ITS OWN ratio on ITS tracker — the ratio the answer
// carries, computed on the torrent's own size, never on the tracker's download
// volume (§ 18, NE-DOIT-PAS-1). The obligation an entry owes is a MARK on its
// own card, never a second list.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { Markup, emptyNoteMarkup } from "../../ui/markup";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { useUiState } from "../../lib/store-access";
import { emptyNote, section } from "../../ui/variants";
import { alertOf, bindsEntry, useDownloads, useObligations, useTrackers } from "./queries";
import { codesOf, legendOf, owedBy, torrentItemMarkup } from "./torrent-card";
import { torrentFilters, torrentsInView } from "./torrents-in-view";
import { Legend } from "../../ui/legend";

/**
 * The « Torrents » tab.
 *
 * THE FILTER IS READ HERE, on the list both reads answered: filtered or not,
 * the page asks the server the same thing. The selector above the page's body
 * SAYS it; the list only obeys it.
 *
 * @returns Every entry's row — the filtered tracker's alone when the dial names
 *     one — or the sentence saying there is none; while the reads are in flight,
 *     their skeletons; when one failed, the failure; and when the download
 *     client does not answer, the sentence saying so.
 */
export function TorrentsTab(): ReactElement {
  const { t } = useTranslation();
  const state = useUiState();
  const downloadsRead = useDownloads();
  const obligationsRead = useObligations();
  const downloads = downloadsRead.data;
  const obligations = obligationsRead.data;
  const { data: trackers } = useTrackers();
  // THE READS IN FLIGHT, OR FAILED, ARE SAID — never an empty tab standing for either.
  if (downloadsRead.isError || obligationsRead.isError) {
    const retry = () => {
      void downloadsRead.refetch();
      void obligationsRead.refetch();
    };
    return <SurfaceError
        subject={t("screens.torrents.errorSubject")}
        failure={downloadsRead.error ?? obligationsRead.error ?? undefined}
        onRetry={retry}
      />;
  }
  if (!downloads || !obligations) return <Skeletons count={3} shape="card" />;
  // A CLIENT THAT DOES NOT ANSWER IS SAID (NE-DOIT-PAS-5): its empty list is not
  // « nothing in progress », and no breach can be placed on an entry nobody read.
  if (!downloads.clientAvailable) {
    // A CLIENT SWITCHED OFF IS NOT AN OUTAGE: nobody asked it to answer, so it is not said to fail.
    const [title, body] = downloads.clientOff
      ? [t("screens.torrents.clientOff"), t("screens.torrents.clientOffBody")]
      : [t("screens.torrents.clientUnavailable"), t("screens.torrents.clientUnavailableBody")];
    return <Markup className={emptyNote()} data-part="client-unavailable" html={emptyNoteMarkup(title, body)} />;
  }
  const alert = alertOf(trackers ?? [], downloads.downloads, obligations.items);
  const filters = torrentFilters(state);
  const entries = torrentsInView(downloads.downloads, filters);
  if (entries.length === 0) {
    // A SENTENCE EACH, never one: nothing anywhere is not nothing on this tracker, nor none whose obligation is over.
    const [title, body] = filters.obligation !== "" && downloads.downloads.length > 0
      ? [t("screens.torrents.obligationFilter.empty"), t("screens.torrents.obligationFilter.emptyBody")]
      : filters.tracker === ""
      ? [t("screens.torrents.empty"), t("screens.torrents.emptyBody")]
      : [t("screens.torrents.emptyFiltered"), t("screens.torrents.emptyFilteredBody")];
    return (
      <Markup className={emptyNote()} data-part="empty-state" html={emptyNoteMarkup(title, body)} />
    );
  }
  const breachedOf = (entry: (typeof entries)[number]) => obligations.items.some(
    (obligation) => bindsEntry(obligation, entry) && alert.breached.has(`${obligation.infoHash}:${obligation.sourceTracker}`),
  );
  // THE PAIR'S OWN TRACKER, ITS STATE AND ITS SWITCH (§ 17 point 1): the summary this tab already reads.
  const trackerOf = (name: string) => (trackers ?? []).find((one) => one.name === name);
  // THE LEGEND READS THE CODES THE CARDS DRAW, only those present on the list shown.
  const codes = entries.flatMap((entry) => codesOf(entry, owedBy(entry, obligations.items), breachedOf(entry)));
  return (
    <>
      <Legend entries={legendOf(codes)} />
      {/* ONE CARD PER ENTRY, each in its swipe row: the media card's anatomy and taps. */}
      <Markup
        className={section()} data-part="torrents"
        html={entries.map((entry) => torrentItemMarkup(
          entry, owedBy(entry, obligations.items), breachedOf(entry), trackerOf,
        )).join("")}
      />
    </>
  );
}
