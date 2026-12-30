// « À regarder », the first block of Système: what its badge counts, one row a thing.
//
// THE BADGE SENDS HERE AND THE PAGE IS LONG: a disk nearly full stands five screens down, behind the schedulers and
// the runs. Each row is the one its section draws, and leads to that section, to Maintenance for what a crash left, or to
// the library for the titles no id names, which it lists.
//
// DRAWN ONLY WHEN THERE IS SOMETHING, and from the reads the page and its badge already make: one derivation with the
// count (`./badge`), so the block holds as many rows as the badge says.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { FactRows, type FactRow } from "../../ui/fact-rows";
import { factList, sectionHeading } from "../../ui/variants";
import { systemAttention, useSystemBadgeReads } from "./badge";

/**
 * The block.
 *
 * @returns One row for each thing the badge counts; nothing where it counts none.
 */
export function AttentionBlock(): ReactElement | null {
  const { t } = useTranslation();
  useSystemBadgeReads();
  const rows = systemAttention().map(({ section, row, page }): FactRow => ({
    ...row(),
    target: page !== undefined ? { page } : section === null ? { page: "maint" } : { "system-section": section },
  }));
  if (rows.length === 0) return null;
  return (
    <>
      <h2 className={sectionHeading()} data-part="heading" data-section="attention">{t("screens.system.attention")}</h2>
      <ol className={factList()} data-part="flux" data-flux="attention">
        <FactRows rows={rows} />
      </ol>
    </>
  );
}
