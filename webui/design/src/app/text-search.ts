// WHAT AN ADDRESS CARRIES IS TEXT, written as it was typed and read as it was written.
//
// THE ROUTER'S OWN WRITING IS JSON: a text that reads as a number, `true` or `null` goes out between quotes. « 1917 »
// left as `q=%221917%22`; the router read it back, and whoever reads the address with `URLSearchParams`, as a tap on a
// result does, looked for a title with quotes in it: no result of « 121212 » opened its panel (operator's household,
// 2026-12-30). And `q=1917`, typed or shared, was read as a number, which no screen takes for a title.
//
// No parameter of this interface is anything but text: a screen that wants a number reads one out of it.

/**
 * Reads an address's parameters.
 *
 * @param written The query string, with or without its « ? ».
 * @returns Each parameter's text, the first where it is written twice.
 */
export function parseTextSearch(written: string): Record<string, string> {
  const read: Record<string, string> = {};
  for (const [name, value] of new URLSearchParams(written)) read[name] ??= value;
  return read;
}

/**
 * Writes an address's parameters.
 *
 * @param search The parameters; one that is absent is not written.
 * @returns The query string with its « ? », or nothing.
 */
export function writeTextSearch(search: Record<string, unknown>): string {
  const written = new URLSearchParams();
  for (const [name, value] of Object.entries(search))
    if (value !== undefined && value !== null) written.set(name, String(value));
  const text = written.toString();
  return text ? `?${text}` : "";
}
