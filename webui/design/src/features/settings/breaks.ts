// Where a setting's key and its value may break on a narrow row.
//
// A KEY AND AN ADDRESS HOLD NO SPACE: left to the browser, one that does not fit is cut anywhere — in the
// middle of a word (the rehearsal's screen reading, finding 14). Each names the places a reader expects a cut.

/** Where a key may break: after a segment or a word of it. */
export const KEY_BREAKS = /(?<=[._])/;

/**
 * Where a value with no space may break: between the parts of a path or an expression, after a dot of a host
 * name, and before the port of an address.
 */
export const VALUE_BREAKS = /(?<=[+/_=.])|(?=\[)|(?=:\d)/;
