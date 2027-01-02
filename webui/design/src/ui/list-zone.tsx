// The zone every list draws above itself: the search field, the pills, the display switch.
//
// IT KNOWS NO DOMAIN (invariant 10): where the words typed are kept, what a pill raises and what a mode does are the
// list's own. « Médiathèque », the tabs of Acquisition and the exploration pages draw this one.
import type { ReactElement, ReactNode } from "react";

import { useEngineDrawing } from "../lib/engine-drawing";
import { Icon } from "./icon";
import { SearchField, type ListSearch } from "./search-field";
import { filterZone, pillBar, pillScroll, viewSwitch, viewSwitchButton, viewSwitchWrap } from "./variants";

/** One mode of the display switch. */
export type ListMode = { mode: string; icon: "list" | "group" | "grid"; label: string; attributes: Record<`data-${string}`, string> };

/**
 * The zone.
 *
 * @param props.search The search field; none where the list cannot be searched.
 * @param props.modes The modes of the display switch, in the order drawn.
 * @param props.mode The mode in force; null keeps the switch's place and draws none.
 * @param props.inScreen Whether it stands in a screen's own column, under what heads it.
 * @param props.children The pills.
 * @returns The zone.
 */
export function ListZone({ search, modes, mode, inScreen, children }: {
  search?: ListSearch;
  modes: readonly ListMode[];
  mode: string | null;
  inScreen?: boolean;
  children: ReactNode;
}): ReactElement {
  const { icons } = useEngineDrawing();
  return (
    <div className={filterZone({ place: inScreen ? "screen" : "page" })}>
      {search ? <SearchField {...search} /> : null}
      <div className={pillBar()}>
        <div className={pillScroll()} data-part="pill/list">{children}</div>
        {/* THE WRAPPER CARRIES THE DIVIDER (a pseudo-element), so the slot is hidden whole, not its switch alone. */}
        <div className={`${viewSwitchWrap()}${mode === null ? " invisible" : ""}`}>
          {mode === null ? (
            // THE SLOT KEPT: the switch is the tallest thing of the row, and leaving it out would lift the list. Its own
            // classes and icons, under the invisible wrapper, out of the accessibility tree.
            <div className={viewSwitch()} data-part="view/switch-slot" aria-hidden="true">
              {modes.map((one) => <span key={one.mode} className={viewSwitchButton()}><Icon paths={icons[one.icon]} /></span>)}
            </div>
          ) : (
            <div className={viewSwitch()} data-part="view/switch">
              {modes.map((one) => (
                <button key={one.mode} className={viewSwitchButton()} aria-pressed={mode === one.mode} data-active={mode === one.mode}
                  {...one.attributes} aria-label={one.label}>
                  <Icon paths={icons[one.icon]} />
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
