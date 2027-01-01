// One episode's row in a media sheet's season: its state dot, its number, its
// title and its date — the season list's row, in a file of its own so the list
// stays under the 400-line ceiling (invariant 6).
import { useTranslation } from "react-i18next";
import { createContext, useContext, type ReactElement, type ReactNode } from "react";
import { statusDot } from "../../ui/variants";
import { episodeDate, episodeNumber, episodeRow, episodeTitle, type EpisodeState } from "./variants";
import { EPISODE_TONE } from "./episode-legend";
import { dateLabel, episodeStateLabel } from "./format";
import type { SheetEpisode } from "./sheet-fields";

/**
 * What opens a held episode's panel, laid over its whole row. The panel is the playback feature's, and two features
 * never import each other (invariant 7): the route hands it to the screen, which provides it here.
 */
export const EpisodeOpening = createContext<(season: number, episode: number) => ReactNode>(() => null);

/**
 * An episode's row. SUBTLE state colour: a 6px dot and the number in the
 * tone. The title stays neutral — it is what one reads first, so it keeps
 * maximum contrast. One colour signal per row, not a Christmas tree.
 *
 * @param props.episode The episode, as the sheet lists it.
 * @param props.state Its state, derived by the list from the owned numbers.
 * @param props.season Its season's number.
 * @returns The row.
 */
export function EpisodeRow({ episode, state, season }: {
  episode: SheetEpisode; state: EpisodeState; season?: number;
}): ReactElement {
  const { t } = useTranslation();
  const opening = useContext(EpisodeOpening);
  return (
    // Same blanks as the season summary, same reason: the row is
    // a flex container (they draw nothing) and its `textContent`
    // is read as one sentence.
    <div
      className={episodeRow({ state })}
      data-part="episode/row"
      data-state={state}
      data-announced={state === "announced" || undefined}
      data-in-library={state === "in_library" || undefined}
    >
      <span className={statusDot({ tone: EPISODE_TONE[state] })} data-part="status-dot"></span>{" "}
      <span className={episodeNumber({ state })} data-part="episode/number">
        E{String(episode.number).padStart(2, "0")}
      </span>{" "}
      {/* An episode the catalogue gives no title draws none, and the blank
          that would follow it with it: no placeholder, no dangling gap. */}
      {episode.title ? <><span className={episodeTitle()}>{episode.title}</span>{" "}</> : null}
      <span className={episodeDate({ untitled: !episode.title })}>
        {episode.airDate ? dateLabel(episode.airDate) : t("screens.media.dateUnknown")}
        {state === "in_library" ? "" : ` · ${episodeStateLabel(state).toLowerCase()}`}
      </span>
      {state === "in_library" && season !== undefined ? opening(season, episode.number) : null}
    </div>
  );
}
