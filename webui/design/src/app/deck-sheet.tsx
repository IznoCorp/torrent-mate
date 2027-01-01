// What Découvrir's deck card takes from the medium's sheet on a desktop: the synopsis, the people and the trailer,
// with the sheet's own components, in the order the ruling names them. COMPOSED HERE because two features never import
// each other (invariant 7): the card is Acquisition's, the sheet is the media's.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { deckTrailer } from "../features/acquisition/variants";
import { MediaCast } from "../features/media/media-cast";
import { MediaHero } from "../features/media/media-hero";
import { ProviderSilent } from "../features/media/provider-silent";
import type { MediaSheetFields } from "../features/media/sheet-fields";
import type { MediaSheet, Trailer } from "../features/media/types";
import { sheetHeadingPlace, synopsisText } from "../features/media/variants";
import { sectionHeading } from "../ui/variants";

/**
 * The sheet's parts below a deck card's title and facts. A part the sheet says nothing of is not drawn.
 *
 * @param props.sheet The sheet, as served.
 * @param props.retry Reads it again.
 * @returns The parts.
 */
export function DeckSheet({ sheet, retry }: { sheet: MediaSheet; retry: () => void }): ReactElement {
  const { t } = useTranslation();
  const read = sheet as MediaSheet & MediaSheetFields;
  const trailer = read.trailerVideo as Trailer | null | undefined;
  const isFilm = read.kind === "movie";
  return (
    <>
      {read.providerRefusal === undefined ? null : <ProviderSilent refusal={read.providerRefusal} onRetry={retry} />}
      {read.overview ? (
        <div data-deck-synopsis="">
          <h2 className={`${sectionHeading()} ${sheetHeadingPlace()}`} data-part="heading">{t("screens.media.synopsis")}</h2>
          <p className={synopsisText()}>{read.overview}</p>
        </div>
      ) : null}
      <MediaCast sheet={read} isFilm={isFilm} inFlight={false} failed={false} knownOnly />
      {trailer ? (
        // THE ROW IS THE HERO'S: drawn with no picture, and the rest of the hero hidden (`deckTrailer`).
        <div className={deckTrailer()}>
          <MediaHero title={String(read.title ?? "")} sheet={read} isFilm={isFilm} backdrop={null} poster={null}
            trailer={trailer} inFlight={false} failed={false} />
        </div>
      ) : null}
    </>
  );
}
