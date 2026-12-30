// The two selectors atop the « Torrents » list, in the filter zone every list draws
// above itself: the tracker, then the obligation (`./torrents-in-view`).
//
// EACH PILL SAYS ITS FILTER: « Tous les trackers » when the list is whole, the
// tracker's name — pressed — when it is not, and the number of entries it holds.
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
import { torrentFilters, torrentsInView, weightOf } from "./torrents-in-view";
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
  const entries = useDownloads().data?.downloads;
  const count = entries?.filter((entry) => tracker === "" || entry.tracker === tracker).length;
  // FILTERING, THE SECOND PILL SAYS HOW MANY AND HOW MUCH: what clearing the room they take would give back.
  const kept = entries && obligation !== "" ? torrentsInView(entries, filters) : undefined;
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
            count={kept && [kept.length, ...(kept.length === 0 ? [] : [sizeOf(weightOf(kept))])].join(" · ")}
            attributes={{ "data-obligation-selector": "" }}
          />
        </div>
      </div>
    </div>
  );
}
