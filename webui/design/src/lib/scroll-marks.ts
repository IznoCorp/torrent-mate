// WHERE EACH LETTER, OR EACH MONTH, STARTS IN A LIST THE INTERFACE HOLDS WHOLE.
//
// The library is paged by the server, which says its own marks
// (`readLibraryIndex`); a list read whole derives them here, in the same shape,
// so one drawing serves both (`ui/scroll-index.tsx`).
import { titleLetter } from "./title-order";

/** One landmark: a letter, `#`, a month `YYYY-MM`, or `""` for the rows carrying no date. */
export type ScrollMark = {
  readonly value: string;
  /** The rank of its first row, zero based. */
  readonly position: number;
};

/** What a list's marks are: nothing where no landmark serves its order. */
export type ScrollMarks = { readonly by: "letter" | "month" | null; readonly marks: readonly ScrollMark[] };

/** The marks of a list no landmark serves. */
export const NO_MARKS: ScrollMarks = { by: null, marks: [] };

/**
 * One mark at each row whose value is not the row's before.
 *
 * @param values The value of each row, in the list's order.
 * @returns The marks.
 */
function startsOf(values: readonly string[]): ScrollMark[] {
  return values.flatMap((value, position) => (position > 0 && values[position - 1] === value ? [] : [{ value, position }]));
}

/**
 * The marks of a list sorted by title, either way.
 *
 * @param titles The titles, in the list's order.
 * @returns The letters.
 */
export function letterMarks(titles: readonly string[]): ScrollMarks {
  return { by: "letter", marks: startsOf(titles.map(titleLetter)) };
}

/**
 * The marks of a list sorted by date, either way.
 *
 * @param dates Each row's date — epoch seconds, or `YYYY-MM-DD` — in the list's order; null for a row with none.
 * @returns The months, by the device's own calendar.
 */
export function monthMarks(dates: readonly (number | string | null | undefined)[]): ScrollMarks {
  return {
    by: "month",
    marks: startsOf(dates.map((date) => {
      if (date === null || date === undefined || date === "") return "";
      if (typeof date === "string") return date.slice(0, 7);
      const day = new Date(date * 1000);
      return `${day.getFullYear()}-${String(day.getMonth() + 1).padStart(2, "0")}`;
    })),
  };
}
