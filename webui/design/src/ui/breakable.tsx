// Text that holds no space to wrap at, given the places it may wrap: a key, a path or an expression
// breaks between its parts, never inside a word or a number.
import { Fragment, type ReactElement } from "react";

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
