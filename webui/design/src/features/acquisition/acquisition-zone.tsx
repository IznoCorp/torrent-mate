// The filter and sort zone every tab of Acquisition draws, in ONE place.
//
// THE OPERATOR (B-706): « toute la zone de trie et de filtre devrait être
// présente sur tout les onglets (à l'exception du switch d'affichage […]) » and
// « une impression de stabilité quand on passe d'un onglet à l'autre ». So the
// three tabs draw the same component, at the same place — a sibling of the
// body, right under the tab bar — and what differs is only what is fed to it:
// the tab's own search state, its two pills, and whether it can show the
// display switch.
//
// A TAB THAT CANNOT SHOW THE SWITCH KEEPS ITS SLOT: the switch is the tallest
// thing of the row, so leaving it out would shorten the zone and lift the list.
// The slot is drawn invisible, divider included, with the switch's own classes, so the row keeps
// its height and the pills their places.
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { redraw } from "../../lib/shell-doors";
import { useUiState, writeUiState } from "../../lib/store-access";
import { ListZone } from "../../ui/list-zone";
import { PillSelect, type PillSelectProps } from "../../ui/pill-select";

/** What a tab feeds the zone. */
export type AcquisitionZoneProps = {
  /** The store key the search typed is kept under, one per tab. */
  searchKey: string;
  /** The search field's id. */
  searchId: string;
  /** The search field's accessible name. */
  searchLabel: string;
  /** The filter pill: the choice in force, the cards it keeps, its tap's verb. */
  filter: PillSelectProps;
  /** The sort pill. */
  sort: PillSelectProps;
  /** Whether the tab can show its list in several modes — the display switch. */
  modes: boolean;
};

// The three modes of the display switch, in the order it draws them.
const MODES = [
  { mode: "list", label: "modeList" },
  { mode: "group", label: "modeGroup" },
  { mode: "grid", label: "modeGrid" },
] as const;

/**
 * The zone: the search field, the filter pill, the sort pill, and the display
 * switch where the tab can show it.
 *
 * @param props What the tab feeds it.
 * @returns The zone.
 */
export function AcquisitionZone({ searchKey, searchId, searchLabel, filter, sort, modes }: AcquisitionZoneProps): ReactElement {
  const state = useUiState();
  const { t } = useTranslation();
  return (
    <ListZone
      search={{
        id: searchId, value: String(state[searchKey] ?? ""), label: searchLabel,
        placeholder: t("screens.acquisition.filterPlaceholder"), clearLabel: t("screens.acquisition.clearLabel"),
        // « Suivis »' key is the verb's default, so its attribute stays empty.
        clear: { "data-clear-filter": searchKey === "filter" ? "" : searchKey },
        onSearch: (value) => {
          writeUiState({ [searchKey]: value });
          redraw();
        },
      }}
      modes={MODES.map(({ mode, label }) => ({
        mode, icon: mode, label: t(`screens.acquisition.${label}`), attributes: { "data-fmode": mode },
      }))}
      mode={modes ? String(state.followMode) : null}
    >
      <PillSelect {...filter} />
      <PillSelect {...sort} />
    </ListZone>
  );
}
