// THE LIBRARY'S LIST ON A DESKTOP IS A TABLE (choice 4B of 2027-01-01): its columns order the library, its rows are
// ticked. The phone keeps its cards, and the gallery stays the other view.
//
// A COLUMN ORDERS ONLY IF THE SERVER DOES: the page holds the rows it has loaded, so a sort made here would order
// those alone. The synopsis orders nothing, and says so by being no button.
//
// A ROW OPENS ITS SHEET, and is a link to it: the whole row answers, its tick apart. What its panel offers stays one
// right click or one long press away, as from a tile.
import i18next from "i18next";
import type { ReactElement, ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { folderSubject, mediumAddress } from "../../lib/medium-address";
import { identityAttributes, sheetHref } from "../../lib/held-identity";
import { posterArtwork, useEngineDrawing, type EngineDrawing } from "../../lib/engine-drawing";
import { store, useUiState } from "../../lib/store-access";
import { heldRights, useRights } from "../../lib/account";
import { breakableMarkup } from "../../ui/breakable";
import { Icon } from "../../ui/icon";
import { escapeMarkup } from "../../ui/markup";
import { posterArtworkMarkup } from "../../ui/poster";
import { attributesMarkup } from "../../ui/tile";
import {
  optionMark, posterFrame, tableAwaited, tableHead, tableOpen, tableOverview, tablePoster, tableRow, tableSort,
  tableTick, tableTitle,
} from "../../ui/variants";
import { keyOf, type Row } from "./library-rows";

/** What the table says of a medium, in the order of its columns, and whether the server orders by it going up. */
const COLUMNS = [
  { name: "title", sort: "az", up: true },
  { name: "year", sort: "year", up: false },
  { name: "kind", sort: "kind", up: true },
  { name: "overview" },
] as const;

/** A row's height on one line of title, its rule included, for the window's first frame. */
export const TABLE_WINDOW = { rowHeight: 57, gap: 0, lanes: 1 } as const;

/**
 * One row of the table.
 *
 * @param reference What the engine publishes for drawing.
 * @param row The row.
 * @param index Its rank in the listing on screen.
 * @returns The row's markup.
 */
export function libraryTableRowMarkup(reference: EngineDrawing, row: Row, index: number): string {
  const selected = store.read().state.selected as Map<string, unknown>;
  const ticks = heldRights().holds("library.delete");
  const key = keyOf(row);
  const href = sheetHref(row.ids, row.kind);
  // A ROW THE LIBRARY SERVES NO IDENTITY FOR has no tick, never a dead one: its deletion would send nothing.
  const tick = key === undefined ? "<span></span>"
    : `<button class="${tableTick()}" data-part="table/tick" role="checkbox"${attributesMarkup({
      "aria-checked": selected.has(key),
      "aria-label": i18next.t("screens.library.table.tick", { title: row.title }),
      "data-tick": row.title, "data-selected-ref": key, "data-kind": row.kind,
    })}><span class="${optionMark({ kind: "check" })}"></span></button>`;
  // WHAT A TAP MEANS IS WRITTEN FIRST, the sheet before the panel the long press reaches (`library-rows.ts`).
  // french-ok: a panel ADDRESS, a contract value the delegation reads
  const opens = href === null ? { "data-panel": `dossier:${folderSubject(row)}` } : {
    href, draggable: false, "data-mediasheet": row.title, ...identityAttributes(row.ids, row.kind),
    "data-panel": mediumAddress(row.title, row),
  };
  const tag = href === null ? "button" : "a";
  return `<div class="${tableRow({ ticks })}" data-part="table/row" role="row" aria-rowindex="${index + 2}">
    ${ticks ? `<div role="cell" class="self-stretch grid">${tick}</div>` : ""}
    <div role="cell"><${tag} class="${tableOpen()}" data-part="table/open"${attributesMarkup(opens)}>
      <span class="poster ${posterFrame()} ${tablePoster()}">${posterArtworkMarkup(posterArtwork(reference.icons, row.poster, row.title, row.kind))}</span>
      <span class="${tableTitle()}" data-part="table/title">${breakableMarkup(row.title)}</span>
    </${tag}></div>
    <div role="cell" class="tabular-nums">${row.year ?? ""}</div>
    <div role="cell">${escapeMarkup(i18next.t(row.kind === "movie" ? "common.film" : "common.series"))}</div>
    <div role="cell"><span class="${tableOverview()}">${escapeMarkup(row.overview ?? "")}</span></div>
  </div>`;
}

/**
 * The place of a row still being read.
 *
 * @returns Its markup.
 */
export function tableRowPlaceholder(): string {
  return `<div class="${tableAwaited()}" data-skeleton="" aria-hidden="true"></div>`;
}

/**
 * The table around its rows: its name, its size, and the header its columns are ordered from.
 *
 * @param props.total How many rows the listing has, those not read yet included.
 * @param props.ordered Whether this listing may be ordered: « Récents » is always the last added first.
 * @param props.children The rows.
 * @returns The table.
 */
export function LibraryTable({ total, ordered, children }: { total: number; ordered: boolean; children: ReactNode }): ReactElement {
  const { t } = useTranslation();
  const state = useUiState();
  const { icons } = useEngineDrawing();
  const ticks = useRights().holds("library.delete");
  return (
    <div role="table" aria-label={t("screens.library.table.label")} aria-rowcount={total + 1} data-part="table">
      <div role="rowgroup" className="contents">
        <div role="row" aria-rowindex={1} className={tableHead({ ticks })} data-part="table/head">
          {ticks ? <span role="columnheader"><span className="sr-only">{t("screens.library.table.tickColumn")}</span></span> : null}
          {COLUMNS.map((column) => {
            const label = t(`screens.library.table.${column.name}`);
            if (!("sort" in column) || !ordered) return <span key={column.name} role="columnheader">{label}</span>;
            const inForce = state.sortKey === column.sort;
            const up = column.up !== Boolean(state.sortReversed);
            return (
              <span key={column.name} role="columnheader" aria-sort={inForce ? (up ? "ascending" : "descending") : "none"}>
                <button
                  type="button"
                  className={tableSort()}
                  data-sort-column={column.sort}
                  aria-pressed={inForce}
                >
                  {label}
                  <Icon paths={icons.down} />
                </button>
              </span>
            );
          })}
        </div>
      </div>
      {children}
    </div>
  );
}
