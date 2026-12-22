// How the « Trackers » page and a tracker's panel write their dates and their
// account volumes (every other figure and size is `lib/byte-size.ts`'s, shared
// with the acquisition card).
//
// THE DAY IS THE FRAME'S (`lib/clock.ts`): Suivis says a follow's date the same way, and the
// two features may not import each other.
import i18next from "i18next";
import { written } from "../../lib/byte-size";

export { dayOf } from "../../lib/clock";

// THE TRACKERS COUNT IN 1024s: an account's volumes read here as on the tracker's own site, and
// the unit says so — « Gio » and « Tio », not the decimal « Go » and « To » every other screen
// writes (product-intent § 18: the figure the tracker itself recognises).
const STEP = 1024;
const GIGABYTE = STEP ** 3;

/**
 * An account volume, as the tracker's site writes it: « 512 Gio », « 1,500 Tio ».
 *
 * @param bytes The volume in bytes.
 * @returns In « Go » with at most one decimal; from 1024 Go on, in « To » with three.
 */
export function volumeOf(bytes: number): string {
  // ROUNDED BEFORE THE UNIT IS CHOSEN, so « 1 024 Go » is never written.
  const gigabytes = Math.round((bytes / GIGABYTE) * 10) / 10;
  const inTerabytes = gigabytes >= STEP;
  return i18next.t("screens.torrents.size", {
    value: inTerabytes
      ? written(bytes / GIGABYTE / STEP, 3)
      : written(gigabytes, Number.isInteger(gigabytes) ? 0 : 1),
    unit: i18next.t(`screens.torrents.units.${inTerabytes ? "tib" : "gib"}`),
  });
}
