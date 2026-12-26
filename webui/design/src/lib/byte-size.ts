// How the interface writes a figure, a size and a rate.
//
// ONE WRITER FOR EVERY SURFACE: a ratio written « 1,42 » on one page and « 1.42 »
// on another would be two readings of the same figure, and a size said on a
// tracker's torrent and on a blocked acquisition card is the same size. It
// lives in `lib/` because two features read it (invariant 7: they never import
// each other).
import i18next from "i18next";

// ONE FORMATTER PER LANGUAGE AND NUMBER OF DECIMALS: building one costs far more than using it.
const formats = new Map<string, Intl.NumberFormat>();

/**
 * A number as the interface writes it, with fixed decimals.
 *
 * @param value The number.
 * @param decimals How many decimals it carries.
 * @returns The number, written in the interface's language.
 */
export function written(value: number, decimals: number): string {
  const kept = `${i18next.language}:${decimals}`;
  let format = formats.get(kept);
  if (format === undefined) {
    format = new Intl.NumberFormat(i18next.language, {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals,
    });
    formats.set(kept, format);
  }
  return format.format(value);
}

/**
 * A provider's rating as the interface writes it: one decimal, in the interface's language.
 *
 * THE PROVIDER SERVES A RAW AVERAGE (« 7.788 »): written as it came, it read as a precision nobody has. The media
 * sheet, the Découvrir cards and the suggestion's panel all write it here, so one title reads one figure.
 *
 * @param value The provider's average.
 * @returns The rating, as « 7,8 ».
 */
export function ratingOf(value: number): string {
  return written(value, 1);
}

// THE UNITS A BYTE COUNT IS WRITTEN IN, each a thousand of the one before —
// the decimal units the client and the disks both count in.
const BYTE_UNITS = ["b", "kb", "mb", "gb", "tb"] as const;
const THOUSAND = 1000;

/**
 * A byte count in the largest unit that keeps it at one or more, and its unit's word.
 *
 * @param bytes The count.
 * @returns The figure written in the interface's language, and the unit's key.
 */
function scaled(bytes: number): { value: string; unit: string } {
  let unit = 0;
  let value = bytes;
  while (value >= THOUSAND && unit < BYTE_UNITS.length - 1) {
    value /= THOUSAND;
    unit += 1;
  }
  // A WHOLE NUMBER OF BYTES HAS NO DECIMAL; a figure under ten keeps one.
  const decimals = unit === 0 || value >= 10 ? 0 : 1;
  return { value: written(value, decimals), unit: i18next.t(`screens.torrents.units.${BYTE_UNITS[unit]}`) };
}

/**
 * A size, as the interface writes it: « 766 Mo ».
 *
 * @param bytes The size in bytes.
 * @returns The size in words.
 */
export function sizeOf(bytes: number): string {
  return i18next.t("screens.torrents.size", scaled(bytes));
}

/**
 * A rate, as the interface writes it: « 2,4 Mo/s ».
 *
 * @param bytesPerSecond The rate.
 * @returns The rate in words.
 */
export function rateOf(bytesPerSecond: number): string {
  return i18next.t("screens.torrents.rate", scaled(bytesPerSecond));
}
