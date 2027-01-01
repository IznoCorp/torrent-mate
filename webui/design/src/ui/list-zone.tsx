// The zone every list draws above itself: the search field, the pills, the display switch.
//
// IT KNOWS NO DOMAIN (invariant 10): where the words typed are kept, what a pill raises and what a mode does are the
// list's own. « Médiathèque », the tabs of Acquisition and the exploration pages draw this one.
import type { ReactElement, ReactNode } from "react";

import { useEngineDrawing } from "../lib/engine-drawing";
import { Icon } from "./icon";
import { filterZone, pillBar, pillScroll, searchClear, searchField, searchInput, viewSwitch, viewSwitchButton, viewSwitchWrap } from "./variants";

/** The search field of a list. */
export type ListSearch = {
  id: string;
  /** What is typed. */
  value: string;
  label: string;
  placeholder: string;
  clearLabel: string;
  /** What the clear cross carries for the delegation. */
  clear: Record<`data-${string}`, string>;
  /** Keeps what is typed. */
  onSearch: (value: string) => void;
};

/** One mode of the display switch. */
export type ListMode = { mode: string; icon: "list" | "group" | "grid"; label: string; attributes: Record<`data-${string}`, string> };

/**
 * The search field, with its clear cross.
 *
 * @param props See `ListSearch`.
 * @returns The field.
 */
function SearchField({ id, value, label, placeholder, clearLabel, clear, onSearch }: ListSearch): ReactElement {
  const { icons } = useEngineDrawing();
  return (
    <div className={searchField()}>
      <Icon paths={icons.search} />
      <input
        className={searchInput()}
        // UNCONTROLLED, and NOT keyed by the query: the field is the one place the reader's own text lives between two
        // renders, and a node recreated on a keystroke would lose the caret.
        type="search"
        // A TITLE STARTS WITH A CAPITAL (B-694): the keyboard's first capital, `sentences`, and
        // no correction — a title is a proper noun, often foreign, that autocorrect would mangle (B-690).
        autoCapitalize="sentences"
        autoCorrect="off"
        id={id}
        defaultValue={value}
        placeholder={placeholder}
        aria-label={label}
        // A NATIVE `input` LISTENER, not React's synthetic `onChange`: it is the event a probe dispatches too.
        ref={(element) => {
          if (!element) return;
          // WHAT CHANGES THE SEARCH FROM OUTSIDE — the clear cross, a driven state — has to reach the field, and only
          // when the two DIFFER, so nothing touches the node mid-word. The ATTRIBUTE follows too: `defaultValue`
          // writes it at mount only.
          if (element.value !== value) element.value = value;
          if (element.getAttribute("value") !== value) element.setAttribute("value", value);
          const commit = () => onSearch(element.value);
          element.addEventListener("input", commit);
          return () => element.removeEventListener("input", commit);
        }}
      />
      {value ? (
        <button className={searchClear()} {...clear} aria-label={clearLabel}>
          <Icon paths={icons.x} />
        </button>
      ) : null}
    </div>
  );
}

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
    <div className={filterZone({ inScreen })}>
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
