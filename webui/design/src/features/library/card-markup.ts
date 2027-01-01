// A medium's card in the library — the list mode of the listing and of
// « Incomplets » — composed from the card's markup spelling.
//
// ONE CARD, ONE BEHAVIOUR (R41–R46): the poster opens the media sheet, the body
// opens the panel, and a title no sheet stands behind wears a folder instead.
// No handler is attached here; the document-level delegation reads the
// attributes.
import { folderSubject } from "../../lib/medium-address";
import { icons } from "../../lib/shell-doors";
import i18next from "i18next";
import { posterArtwork } from "../../lib/engine-drawing";
import { sheetLinkAttributes, providerAddress } from "../../lib/held-identity";
import { mediumAddress } from "../../lib/medium-address";
import { cardMarkup } from "../../ui/card-markup";
import { posterArtworkMarkup } from "../../ui/poster";

/** A medium as a library list holds one, in the engine's field names. */
export type LibraryCard = {
  title: string;
  secondaryLine?: string;
  overview?: string | null;
  f?: string;
  chip?: { tone: string; text: string } | null;
  poster?: string | null;
  /** The provider identifiers — null for a title no sheet stands behind. */
  ids?: Record<string, number | string> | null;
  /** What the medium is, which its address names beside its provider's number. */
  kind?: string | null;
  /** The medium's year, which tells apart two folders nothing numbers. */
  year?: number | null;
};

/**
 * One medium's card.
 *
 * @param medium The medium, as the list holds it.
 * @returns The card's markup.
 */
export function libraryCardMarkup(medium: LibraryCard): string {
  const title = medium.title;
  const hasSheet = providerAddress(medium.ids, medium.kind) !== null;
  // A LIBRARY FOLDER SERVES NO STAGED FOLDER'S ID (`mediaId`, served-state P2): its `dossier:` panel is named
  // by its kind and the identifier its row serves, else by its kind, year and title together.
  // french-ok: a panel ADDRESS and the non-medium marker, contract values the delegation and R46 read
  const folderAddress = `dossier:${folderSubject(medium)}`;
  return cardMarkup({
    title,
    // french-ok: the non-medium marker R46 reads, a contract value
    attributes: hasSheet ? {} : { "data-nonmedia": "dossier" },
    side: hasSheet
      ? {
          poster: posterArtworkMarkup(posterArtwork(icons, medium.poster, title)),
          attributes: { "aria-label": i18next.t("surfaces.card.sheetOf", { title }), "data-mediasheet": title, ...sheetLinkAttributes(medium.ids, medium.kind) },
        }
      : {
          folderIcon: icons.folder,
          folderLabel: i18next.t("surfaces.card.folder"),
          attributes: { "aria-label": i18next.t("surfaces.card.folderActions", { title }), "data-panel": folderAddress },
        },
    body: { "data-panel": hasSheet ? mediumAddress(title, medium) : folderAddress },
    subtitle: medium.secondaryLine,
    overview: medium.overview ?? undefined,
    fraction: medium.f,
    chip: medium.chip ? { tone: medium.chip.tone, label: medium.chip.text } : null,
  });
}

/**
 * The line under a library row's title, composed from its facts in the
 * interface's words (X4/X5): « 2014 · Film », or the kind alone when no year is known.
 *
 * @param row The row's year and kind.
 * @returns The line.
 */
export function libraryLine(row: { year: number | null; kind: string }): string {
  const kind = i18next.t(row.kind === "movie" ? "common.film" : "common.series");
  return row.year === null ? kind : i18next.t("screens.library.rowLine", { year: row.year, kind });
}
