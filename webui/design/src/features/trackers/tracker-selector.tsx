// The two selectors atop the « Torrents » list, in the filter zone every list draws
// above itself: the tracker, then the obligation (`./torrents-in-view`).
//
// EACH PILL SAYS ITS FILTER: « Tous les trackers » when the list is whole, the
// tracker's name — pressed — when it is not, and the number of entries the list shows, both filters applied.
// A tap opens the bottom panel with the choices, because the list of trackers
// is long (the operator: « la liste de tracker peut être longue ») and pills
// scrolling sideways hide what is off-screen.
//
// THEIR PILL IS THE ONE PILL OF EVERY LIST (`ui/pill-select.tsx`, maquette-blocked
// DECIDED 1): this file feeds it the choice in force and its count.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useUiState } from "../../lib/store-access";
import { trackerName } from "../../lib/tracker-name";
import { useDownloads } from "./queries";
import { sizeOf } from "../../lib/byte-size";
import { roomOf, torrentFilters, torrentsInView, weightOf } from "./torrents-in-view";
import { listedEntries } from "../../lib/client-answer";
import { filterZone, pillBar, pillScroll } from "../../ui/variants";
import { PillSelect } from "../../ui/pill-select";

/**
 * The selectors.
 *
 * @returns The filter zone holding the pills; their count once the entries are read.
 */
export function TrackerSelector(): ReactElement {
  const { t } = useTranslation();
  const state = useUiState();
  const filters = torrentFilters(state);
  const { tracker, obligation } = filters;
  const entries = listedEntries(useDownloads().data);
  // THE FIGURE IS OF WHAT THE LIST SHOWS, both filters applied.
  const count = entries && torrentsInView(entries, filters).length;
  // FILTERING, THE SECOND PILL SAYS HOW MANY AND HOW MUCH: over, the room they give back; owed, the room they take.
  const kept = entries && obligation !== "" ? torrentsInView(entries, filters) : undefined;
  const bytes = !kept || !entries ? 0 : obligation === "done" ? roomOf(kept, entries).bytes : weightOf(kept);
  return (
    <div className={filterZone()} data-part="torrents/filters">
      <div className={pillBar()}>
        <div className={pillScroll()} data-part="pill/list">
          <PillSelect
            label={tracker === "" ? t("screens.torrents.selectorAll") : trackerName(tracker)}
            count={count}
            pressed={tracker !== ""}
            attributes={{ "data-trackers-selector": "" }}
          />
          <PillSelect
            label={t(`screens.torrents.obligationFilter.${obligation || "all"}`)}
            pressed={obligation !== ""}
            count={kept && [kept.length, ...(bytes === 0 ? [] : [sizeOf(bytes)])].join(" · ")}
            attributes={{ "data-obligation-selector": "" }}
          />
        </div>
      </div>
    </div>
  );
}
