// The zone over an exploration list: the search, the filter pill with what it keeps, the sort pill, the display switch.
import { useEffect, type ReactElement } from "react";
import i18next from "i18next";
import { useTranslation } from "react-i18next";

import { ListZone } from "../../ui/list-zone";
import { PillSelect } from "../../ui/pill-select";
import { publishList, type ListPage } from "./list-page";
import { sortWord } from "./order";
import { changed, type ExploreView } from "./view";

/**
 * What the filter pill says: every filter in force, the first and how many more once there are over two.
 *
 * @param view The view.
 * @returns Its words.
 */
export function filterWords(view: ExploreView): string {
  const word = (key: string, values: Record<string, unknown> = {}) => i18next.t(`screens.explore.${key}`, values);
  const said = [
    ...(view.kind ? [word(`kind.${view.kind}`)] : []),
    ...(view.only && view.only !== "all" ? [word(`only.${view.only}`)] : []),
    ...(view.job ? [word(`job.${view.job}`)] : []),
    ...(view.year ? [String(view.year)] : []),
    ...(view.all ? [word("width.all")] : []),
  ];
  if (said.length === 0) return word("kind.all");
  return said.length <= 2 ? said.join(" · ") : `${said[0]} + ${said.length - 1}`;
}

/**
 * The zone.
 *
 * @param props.page What the list may be asked.
 * @param props.count How many titles it shows, where that is known.
 * @returns The zone.
 */
export function ExploreZone({ page, count }: { page: ListPage; count: number | undefined }): ReactElement {
  const { t } = useTranslation();
  const { view, onView } = page;
  // A LIST SET ASIDE IS OF ITS JOB: nothing there asks another.
  const label = filterWords(page.jobs ? view : { ...view, job: undefined });
  // AFTER EVERY DRAWING: the panel a pill raises reads the list as it is now.
  useEffect(() => publishList(page));
  return (
    <ListZone
      inScreen
      search={page.whole ? {
        id: "exploreq", value: view.q ?? "", label: t("screens.explore.search"), placeholder: t("screens.explore.search"),
        clearLabel: t("screens.explore.clear"), clear: { "data-explore-clear": "" },
        onSearch: (q) => onView(changed(view, { q })),
      } : undefined}
      modes={[
        { mode: "list", icon: "list", label: t("screens.explore.list"), attributes: { "data-explore-mode": "list" } },
        { mode: "grid", icon: "grid", label: t("screens.explore.grid"), attributes: { "data-explore-mode": "grid" } },
      ]}
      mode={view.mode ?? "grid"}
    >
      <PillSelect label={label} count={count} pressed={label !== t("screens.explore.kind.all")}
        attributes={{ "data-explore-filter-pill": "" }} />
      {/* A CATALOGUE READ PAGE BY PAGE HAS THE ORDER IT IS SERVED IN: another would need the whole of it. */}
      {page.whole ? (
        <PillSelect label={t(`screens.explore.${sortWord(view.sort, page.ahead)}`)} pressed={view.sort !== undefined}
          attributes={{ "data-explore-sort-pill": "" }} />
      ) : null}
    </ListZone>
  );
}
