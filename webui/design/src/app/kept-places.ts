// Where each page was read, handed from the document an update reloads to the one it opens.
//
// A SEAM: the places are `scroll-restoration.ts`'s, which stands on the router; what is kept over a reload is written by
// the update's own discipline, which must work with no page drawn.
import type { Seen } from "../lib/hold-still";

/** Where each page was read, by its history entry (how far scrolled, what stood on screen), and the page shown. */
export type KeptPlaces = { at: [key: string, y: number, rows?: Seen[]][]; page: string | null };

/** Reads and takes back the places, once the restoration is installed. */
export const places: { read?: () => KeptPlaces; adopt?: (kept: KeptPlaces) => void } = {};
