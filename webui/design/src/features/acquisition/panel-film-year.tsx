// The YEAR of a film no source dates, as its journey's panel asks it.
//
// DECLARED TO THE PANEL'S CONTRACT beside what draws it, as a role's name is: the panel knows no film, this file adds
// the kind and registers its drawing. The act that sends it is an ordinary panel action (`journey-year`), which reads
// what was typed here.
import { useTranslation } from "react-i18next";
import { registerBlock, type PanelBlockMap } from "../../ui/panel/contract";
import { FIRST_FILM_YEAR, lastFilmYear } from "../../lib/film-year";
import { filmYearField, filmYearForm } from "./variants";

declare module "../../ui/panel/contract" {
  interface PanelBlockMap {
    filmYear: { journeyId: string; typed?: number };
  }
}

/** The panel's act that sends the year. */
const YEAR_ACT = "[data-journey-year]";

/** The digits of a year. */
const YEAR_DIGITS = 4;

/**
 * The field the year is typed in.
 *
 * @param props The block: the journey the year is for, and the year typed before when it is being corrected.
 * @returns The labelled field.
 */
function FilmYearBlock({ block }: { block: { type: "filmYear" } & PanelBlockMap["filmYear"] }) {
  const { t } = useTranslation();
  return (
    <label className={filmYearForm()}>
      {t("panels.journey.yearLabel")}
      <input
        // KEYED BY THE JOURNEY: the panel reuses its nodes from one journey to the next, and a typed year must never
        // follow the reader to another film.
        key={block.journeyId}
        className={filmYearField()}
        data-part="journey/film-year"
        data-film-year={block.journeyId}
        inputMode="numeric"
        maxLength={YEAR_DIGITS}
        defaultValue={block.typed}
        placeholder={`${FIRST_FILM_YEAR} – ${lastFilmYear()}`}
        autoComplete="off"
        enterKeyHint="send"
        onKeyDown={(event) => {
          if (event.key === "Enter") pressYearSend(block.journeyId);
        }}
      />
    </label>
  );
}

registerBlock("filmYear", (block) => <FilmYearBlock block={block} />);

/**
 * Sends the year as a tap on the panel's own act does: held while it is out, so a second Enter sends nothing.
 *
 * @param journeyId The film's journey.
 */
export function pressYearSend(journeyId: string): void {
  document.querySelector<HTMLElement>(`#sheetin ${YEAR_ACT}[data-journey-id="${CSS.escape(journeyId)}"]`)?.click();
}

/**
 * What the reader has typed as a film's year.
 *
 * @param journeyId The film's journey.
 * @returns The text typed, or the empty string.
 */
export function typedFilmYear(journeyId: string): string {
  const field = document.querySelector<HTMLInputElement>(
    `#sheetin [data-part="journey/film-year"][data-film-year="${CSS.escape(journeyId)}"]`);
  return field?.value ?? "";
}
