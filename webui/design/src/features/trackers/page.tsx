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
import { Tabs } from "../../ui/tabs";
import { body } from "../../ui/variants";
import { TorrentsTab } from "./torrents-tab";
import { RatioTab } from "./ratio-tab";
import { TrackersTab } from "./trackers-tab";
import { TrackerSelector } from "./tracker-selector";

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
      {/* THE SELECTOR IS THE LIST'S HEAD, in the filter zone every list draws above itself. */}
      {state.trackersTab === "trackers" || state.trackersTab === "rwk" ? null : <TrackerSelector />}
      {/* THE TORRENTS ARE CARDS in columns; the trackers and RWK read in a column on a desktop. */}
      <div className={body({ bounded: state.trackersTab === "trackers" || state.trackersTab === "rwk" })} data-part="trackers">
        {state.trackersTab === "trackers" ? <TrackersTab /> : state.trackersTab === "rwk" ? <RatioTab /> : <TorrentsTab />}
      </div>
    </>
  );
}
