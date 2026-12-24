// What Découvrir says of its source when the last refresh could not fill the deck (row 916).
//
// Trakt refused the key at every call and the deck read as if there were nothing to propose. The refresh derives
// how its ask of each source ended and the server serves it (`lib/recommendation-sources`); this note words it,
// ABOVE the deck, whatever the deck still holds: an older deck stays drawn under a refusal, and the note goes at
// the first refresh that answers, never at an empty list.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import {
  answeringOthers,
  askedAt,
  refusingSource,
  sourceName,
  sourceNames,
  sourcesFailedAlone,
  type RecommendationSource,
} from "../../lib/recommendation-sources";
import { SurfaceError } from "../../ui/state-surfaces";
import { sourceNoteBox } from "./variants";

/**
 * The note over the deck: the source refuses our key, or — over an empty deck — it did not answer.
 *
 * @param props.sources Each source's last outcome, as the server serves it.
 * @param props.deckEmpty Whether the deck holds no card: only then is an outage worth saying.
 * @returns The note, or nothing while every source answered.
 */
export function SourceNote({
  sources,
  deckEmpty,
}: {
  sources: readonly RecommendationSource[];
  deckEmpty: boolean;
}): ReactElement | null {
  const { t } = useTranslation();
  const refused = refusingSource(sources);
  if (refused !== undefined) {
    // ANOTHER SOURCE ANSWERED (row 924's TMDB beside Trakt): the deck still fills, so « alone » and « no
    // suggestion will come » would be false; the refusal is a warning that says where the deck comes from meanwhile.
    const others = answeringOthers(sources, refused);
    // NONE ANSWERED BUT THE SOURCE IS NOT ALONE: « alone » is true of one source only; with several, the others
    // that gave nothing (an outage, never asked) are named instead.
    const silentOthers = sources.filter((source) => source !== refused);
    const named = others.length > 0 ? others : silentOthers;
    const values = { provider: sourceName(refused), time: askedAt(refused), others: sourceNames(named) };
    const rest =
      others.length > 0
        ? "discover.sourceRefusedOthers"
        : silentOthers.length > 0
          ? "discover.sourceRefusedRestSeveral"
          : "discover.sourceRefusedRest";
    return (
      <div className={sourceNoteBox()} data-part="discover/source-refused">
        <SurfaceError tone={others.length > 0 ? "warning" : "danger"} part="notice">
          <b>{t("discover.sourceRefusedLead", values)}</b>{" "}
          {t(rest, values)}
        </SurfaceError>
      </div>
    );
  }
  const silent = sources.find((source) => source.outcome === "unreachable");
  // An outage is said over an empty deck only, and only when no other source answered: then the deck is empty
  // because the other source has nothing, and the deck's own empty sentence says so.
  if (silent === undefined || !deckEmpty || !sourcesFailedAlone(sources)) return null;
  return (
    <div className={sourceNoteBox()} data-part="discover/source-unreachable">
      <SurfaceError tone="warning" part="notice">
        {t("discover.sourceUnreachable", { provider: sourceName(silent), time: askedAt(silent) })}
      </SurfaceError>
    </div>
  );
}
