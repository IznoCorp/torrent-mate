// Text that holds no space to wrap at, given the places it may wrap: a key, a path or an expression
// breaks between its parts, never inside a word or a number.
import { Fragment, type ReactElement } from "react";
import { marksUnbroken } from "../lib/unbroken";
import { escapeMarkup } from "./markup";

// Where a release name may break: after each separator, never inside a word. A release's words are
// joined by dots, underscores or hyphens and no space, so a title that breaks nowhere else overflows.
export const RELEASE_SEPARATORS = /(?<=[._-])/;

/**
 * A title as markup, its marks bound to their words, with a break opportunity at every place `at` cuts it.
 *
 * The text is escaped first, so the separators it is cut at are the ones the page shows.
 *
 * @param text The text.
 * @param at Where it may break, as a pattern of zero width to split on.
 * @returns The escaped text, its parts separated by `<wbr>`.
 */
export function breakableMarkup(text: unknown, at: RegExp = RELEASE_SEPARATORS): string {
  return escapeMarkup(marksUnbroken(String(text))).split(at).join("<wbr>");
}

/**
 * Where a release name may wrap: after each of its dots, never inside one of its words and never between two
 * digits — the « 5.1 » of an audio layout stays whole on its line (preprod reading, 2026-12-26).
 */
export const AFTER_A_DOT = /(?<=\D\.)|(?<=\.)(?=\D)/;

/**
 * A text with a break opportunity at every place a pattern cuts it.
 *
 * `<wbr>` and not a zero-width space: the text read off the page stays the text.
 *
 * @param properties.text The text.
 * @param properties.at Where it may break, as a pattern of zero width to split on.
 * @returns The text, its parts separated by break opportunities.
 */
export function Breakable({ text, at }: { text: string; at: RegExp }): ReactElement {
  return (
    <>
      {text.split(at).map((part, index) => (
        <Fragment key={index}>
          {index > 0 ? <wbr /> : null}
          {part}
        </Fragment>
      ))}
    </>
  );
}
