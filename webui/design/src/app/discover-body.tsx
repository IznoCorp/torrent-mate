// « Découvrir »'s body, composed: the page is Acquisition's, and what its desktop card says of a medium is the media
// sheet's (`./deck-sheet.tsx`).
import { createElement, type ReactElement } from "react";
import { DiscoverPage } from "../features/acquisition/discover-page";
import type { MediaSheet } from "../features/media/types";
import { DeckSheet } from "./deck-sheet";

/**
 * The sheet's parts, as a deck card asks for them.
 *
 * @param sheet The sheet.
 * @param retry Reads it again.
 * @returns The parts.
 */
const about = (sheet: MediaSheet, retry: () => void): ReactElement => createElement(DeckSheet, { sheet, retry });

/**
 * The « Découvrir » page.
 *
 * @returns The page's body.
 */
export function DiscoverBody(): ReactElement {
  return createElement(DiscoverPage, { about });
}
