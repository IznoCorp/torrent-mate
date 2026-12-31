// The line that names the source Découvrir's deck came from (row 924).
//
// The deck is fed by the FIRST recommendation source that answers, in the configured order: TMDB fills it while
// Trakt refuses our key. The server says which one fed it (`SuggestionPage.source`); this line words it over the
// deck, and says nothing over a deck that holds no card (the server serves no source then).
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { deckSourceLine } from "./variants";

/**
 * The deck's source, in words.
 *
 * @param props.source The provider the server says fed the deck, null when the deck holds no card, undefined until it
 *   is read: the line keeps its room meanwhile, and the deck below does not move when it comes.
 * @returns The line, or nothing where no source fed the deck.
 */
export function DeckSource({ source }: { source: string | null | undefined }): ReactElement | null {
  const { t } = useTranslation();
  if (source === null) return null;
  if (source === undefined) return <p className={deckSourceLine()} aria-hidden="true">{"\u00a0"}</p>;
  const provider = t(`settings.labels.${source}`, { defaultValue: source });
  return (
    <p className={deckSourceLine()} data-part="discover/deck-source">
      {t("discover.deckSource", { provider })}
    </p>
  );
}
