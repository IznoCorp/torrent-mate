// « hors catalogue (n) » under a season's row — ONE drawing, for the media
// sheet's season list and the follow panel's seasons (maquette-blocked § 1.10:
// « by the one season-row markup »), so the two surfaces cannot drift apart.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { offCatalogueMark } from "./variants";

/**
 * The line saying how many held episode numbers the catalogue does not list,
 * in the muted tone, without judgement (B-475 = B). The season's fraction is
 * not touched: it counts what aired (B-380).
 *
 * @param props.count How many held numbers the catalogue does not list — none,
 *     or undefined, draws nothing.
 * @returns The line, or null.
 */
export function SeasonOffCatalogue({ count }: { count: number | undefined }): ReactElement | null {
  const { t } = useTranslation();
  if (!count) return null;
  return (
    <span className={offCatalogueMark()} data-part="season/off-catalogue">
      {t("surfaces.season.offCatalogue", { count })}
    </span>
  );
}

/**
 * The line saying how many held episodes of a season carry no air date, under its row and outside its fraction — the
 * same markup and tone as « hors catalogue (n) », because it is the same kind of fact: held, and not counted among
 * what aired (row 754, § 13).
 *
 * @param props.count How many held episodes the season's figure does not count and the catalogue does list — none, or
 *     undefined, draws nothing.
 * @returns The line, or null.
 */
export function SeasonUndated({ count }: { count: number | undefined }): ReactElement | null {
  const { t } = useTranslation();
  if (!count) return null;
  return (
    <span className={offCatalogueMark()} data-part="season/undated">
      {t("surfaces.season.undated", { count })}
    </span>
  );
}

/**
 * The line saying how many held episodes of a season whose aired count is known lie beyond it and are not past the
 * catalogue — said neutrally, because the server serves a count of the aired episodes and not which ones: the cause
 * (undated, announced, or aired and not among the first) is not known (row 754; served-state P10 removes this case).
 *
 * @param props.count How many such held episodes — none, or undefined, draws nothing.
 * @returns The line, or null.
 */
export function SeasonUncounted({ count }: { count: number | undefined }): ReactElement | null {
  const { t } = useTranslation();
  if (!count) return null;
  return (
    <span className={offCatalogueMark()} data-part="season/uncounted">
      {t("surfaces.season.uncounted", { count })}
    </span>
  );
}
