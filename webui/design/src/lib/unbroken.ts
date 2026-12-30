// What a line must not be cut inside.
//
// A NARROW SCREEN WRAPS AT ANY SPACE, and « à 09 / h 15 » or a closing mark alone
// on its line is what that gives: the spaces inside an hour, inside French
// quotation marks and before a double mark are the non-breaking one.
//
// FOR THE EYE ALONE: what is stored, searched, sent or compared keeps its own spaces.
const NO_BREAK = "\u00a0";

/**
 * Binds an hour's parts to each other. A row's name takes this alone: it is
 * compared to the word it names, quotation marks and their spaces included.
 *
 * @param text The line.
 * @returns The same line, the spaces inside its hours no longer breakable.
 */
export function hoursUnbroken(text: string): string {
  return text.replace(/(\d) h (?=\d)/g, `$1${NO_BREAK}h${NO_BREAK}`);
}

/**
 * Binds the marks French sets apart by a space to their words, so that no line of a title opens with a colon.
 *
 * @param text The line, or a title.
 * @returns The same line, those spaces no longer breakable.
 */
export function marksUnbroken(text: string): string {
  return text.replace(/« /g, `«${NO_BREAK}`).replace(/ (?=[»:;!?])/g, NO_BREAK);
}

/**
 * Binds an hour's parts and the marks set apart by a space to their words.
 *
 * @param text The line.
 * @returns The same line, those spaces no longer breakable.
 */
export function unbroken(text: string): string {
  return marksUnbroken(hoursUnbroken(text));
}
