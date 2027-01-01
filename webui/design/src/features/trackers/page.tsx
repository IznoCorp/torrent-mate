// « Trackers » — a page of the bottom bar: the ratio, tracker by tracker.
//
// Three tabs, « Torrents », « Trackers » and « RWK », are DIALS of the page — the address
// carries the one open — and each draws its own list below the strip. THE BAR IS
// THE PAGE'S HEAD, as on every page that draws one: it sits above the page
// column (`body`), never inside it, where the
// column's padding would stack on the bar's own.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useUiState } from "../../lib/store-access";
import { SplitView } from "../../ui/split-view";
import { useDownloads, useObligations } from "./queries";
import { Tabs } from "../../ui/tabs";
import { body } from "../../ui/variants";
import { TorrentsTab } from "./torrents-tab";
import { RatioTab } from "./ratio-tab";
import { TrackersTab } from "./trackers-tab";
import { TrackerSelector } from "./tracker-selector";

/**
 * The « Torrents » tab under its selector, the torrent's panel beside it (choice 2B of 2027-01-01).
 *
 * THE SELECTOR IS THE LIST'S HEAD, in the filter zone every list draws above itself.
 *
 * @returns The tab.
 */
function Torrents(): ReactElement {
  const downloads = useDownloads();
  const obligations = useObligations();
  const read = downloads.data;
  const stands = !downloads.isError && !obligations.isError
    && (read === undefined || (read.clientAvailable && read.downloads.length > 0));
  return (
    <SplitView use="panel" stands={stands} list={() => <>
      <TrackerSelector />
      <div className={body({ bounded: false })} data-part="trackers"><TorrentsTab /></div>
    </>} />
  );
}

/**
 * The « Trackers » page.
 *
 * @returns The page's body.
 */
export function TrackersPage(): ReactElement {
  const state = useUiState();
  const { t } = useTranslation();
  // THE ORDER IS THE OPERATOR'S: « Torrents » then « Trackers »; RWK, his ratio module, comes after them.
  const tabs = [
    { id: "torrents", label: t("screens.trackers.tabTorrents") },
    { id: "trackers", label: t("screens.trackers.tabTrackers") },
    { id: "rwk", label: t("screens.trackers.tabRwk") },
  ];
  return (
    <>
      <Tabs tabs={tabs} selected={String(state.trackersTab)} attribute="data-trackers-tab" />
      {/* THE TRACKERS READ IN TWO COLUMNS on a desktop, RWK in one; the torrents beside the one chosen. */}
      {state.trackersTab === "trackers" || state.trackersTab === "rwk" ? (
        <div className={body({ bounded: state.trackersTab === "rwk" })} data-part="trackers">
          {state.trackersTab === "trackers" ? <TrackersTab /> : <RatioTab />}
        </div>
      ) : <Torrents />}
    </>
  );
}
