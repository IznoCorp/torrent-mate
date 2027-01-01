// The search field: what filters a list as it is typed, with its clear cross.
//
// IT KNOWS NO DOMAIN (invariant 10): where the words are kept and what the cross carries are the caller's.
import type { ReactElement } from "react";

import { useEngineDrawing } from "../lib/engine-drawing";
import { Icon } from "./icon";
import { searchClear, searchField, searchInput } from "./variants";

/** What a search field is given. */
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
  /** Words looked up as they are typed, not a title: no capital is offered, and the browser proposes nothing. */
  asWords?: boolean;
  className?: string;
};

/**
 * The search field, with its clear cross.
 *
 * @param props See `ListSearch`.
 * @returns The field.
 */
export function SearchField({ id, value, label, placeholder, clearLabel, clear, onSearch, asWords, className }: ListSearch): ReactElement {
  const { icons } = useEngineDrawing();
  return (
    <div className={className ? `${searchField()} ${className}` : searchField()}>
      <Icon paths={icons.search} />
      <input
        className={searchInput()}
        // UNCONTROLLED, and NOT keyed by the query: the field is the one place the reader's own text lives between two
        // renders, and a node recreated on a keystroke would lose the caret.
        type="search"
        // A TITLE STARTS WITH A CAPITAL (B-694): the keyboard's first capital, `sentences`, and
        // no correction — a title is a proper noun, often foreign, that autocorrect would mangle (B-690).
        autoCapitalize={asWords ? "off" : "sentences"}
        autoCorrect="off"
        autoComplete={asWords ? "off" : undefined}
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
