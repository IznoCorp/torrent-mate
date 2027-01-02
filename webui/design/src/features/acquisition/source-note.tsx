// What Découvrir says of its source when the last refresh could not fill the deck (row 916).
//
// Trakt refused the key at every call and the deck read as if there were nothing to propose. The refresh derives
// how its ask of each source ended and the server serves it (`lib/recommendation-sources`); this note words it,
// ABOVE the deck, whatever the deck still holds: an older deck stays drawn under a refusal, and the note goes at
// the first refresh that answers, never at an empty list.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import {
  askedAt,
  providerName,
  refusingSource,
  sourceName,
  sourceNames,
  sourcesFailedAlone,
  type RecommendationSource,
} from "../../lib/recommendation-sources";
import { useRights } from "../../lib/account";
import { SurfaceError } from "../../ui/state-surfaces";
import { sourceNoteBox } from "./variants";

/**
 * The note over the deck: the source refuses our key, or — over an empty deck — it did not answer.
 *
 * @param props.sources Each source's last outcome, as the server serves it.
 * @param props.deckEmpty Whether the deck holds no card: only then is an outage worth saying.
 * @param props.source The provider the server says fed the deck (`SuggestionPage.source`), null over an empty deck.
 * @returns The note, or nothing while every source answered.
 */
export function SourceNote({
  sources,
  deckEmpty,
  source,
}: {
  sources: readonly RecommendationSource[];
  deckEmpty: boolean;
  source: string | null | undefined;
}): ReactElement | null {
  const { t } = useTranslation();
  const refused = refusingSource(sources);
  const configures = useRights().holds("configuration.view");
  if (refused !== undefined) {
    // ANOTHER SOURCE FED THE DECK (row 924's TMDB beside Trakt): « alone » and « no suggestion will come » would be
    // false; the refusal is a warning that says where the deck comes from meanwhile. THE FEEDER, NEVER « ANSWERED »:
    // a source can answer with nothing the deck can show, and the deck stays the refusing source's older one, or
    // empty; over an empty deck no sentence says the suggestions come from anyone. A FEEDER THAT FAILED TOO is no
    // feeder: its deck is the older one it fed before, and « meanwhile the suggestions come from it » would promise a
    // supply that stopped. It is the feeder only when its OWN last outcome is « answered ».
    const feeds = (other: RecommendationSource): boolean =>
      other.provider === source && other !== refused && other.outcome === "answered";
    const feeder = !deckEmpty && source !== null && source !== undefined && sources.some(feeds) ? source : undefined;
    // NO OTHER SOURCE FED IT BUT THE SOURCE IS NOT ALONE: « alone » is true of one source only; with several, the
    // others that gave nothing to show (an outage, never asked, an answer with no title) are named instead.
    const silentOthers = sources.filter((other) => other !== refused);
    // THE KEY, AND WHERE IT IS REPLACED, are the configuration's: another account is told only what it loses, and
    // nothing where another source feeds the deck.
    if (!configures) {
      return feeder !== undefined ? null : (
        <div className={sourceNoteBox()} data-part="discover/source-refused">
          <SurfaceError tone="warning" part="notice">{t("discover.sourceRefusedQuiet")}</SurfaceError>
        </div>
      );
    }
    const others = feeder !== undefined ? providerName(feeder) : sourceNames(silentOthers);
    const values = { provider: sourceName(refused), time: askedAt(refused), others };
    const rest =
      feeder !== undefined
        ? "discover.sourceRefusedOthers"
        : silentOthers.length > 0
          ? "discover.sourceRefusedRestSeveral"
          : "discover.sourceRefusedRest";
    return (
      <div className={sourceNoteBox()} data-part="discover/source-refused">
        <SurfaceError tone={feeder !== undefined ? "warning" : "danger"} part="notice">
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
