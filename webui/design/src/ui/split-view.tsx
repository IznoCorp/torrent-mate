// A LIST AND ITS DETAIL (choice 5A of 2027-01-01, and 2B after it): side by side where the container holds both, one
// at a time otherwise — the detail once something is chosen, the list while nothing is.
//
// IT KNOWS NO DOMAIN: what is chosen, and where that is written, are the page's.
//
// TWO USES. A `section` stands in the page, and the page draws it. The `panel` is the shell's own (`ui/sheet.tsx`), at
// the frame's edge: the page draws its list alone, and the shell shows the detail of the row chosen in it.
import { useLayoutEffect, useRef, type ReactElement, type ReactNode } from "react";
import { useBeside } from "../lib/beside";
import { standBesidePanel } from "../lib/docked-list";
import { splitDetail, splitList, splitView } from "./variants/split";

/** A list and a section of the page. */
type SectionSplit = {
  use?: "section";
  /** The list, told whether the detail stands beside it. */
  list: (beside: boolean) => ReactNode;
  /** The detail, told the same; null while nothing is chosen. */
  detail: (beside: boolean) => ReactNode;
  /**
   * Chooses what is shown by default, asked when the two stand side by side and nothing is chosen. It does nothing
   * while there is nothing to choose yet.
   */
  chooseDefault?: () => void;
};

/** A list and the panel. */
type PanelSplit = {
  use: "panel";
  /** Whether the list holds, or is about to hold, something to open: an empty one keeps its whole width. */
  stands: boolean;
  /** The list, told whether the panel stands beside it. */
  list: (beside: boolean) => ReactNode;
};

/**
 * The two, arranged by their container, or by the window where the detail is the panel.
 *
 * @param props What is listed, and what stands beside it.
 * @returns The two.
 */
export function SplitView(props: SectionSplit | PanelSplit): ReactElement {
  const box = useRef<HTMLDivElement>(null);
  const ofPanel = props.use === "panel";
  const fits = useBeside(box, props.use);
  const beside = fits && (!ofPanel || props.stands);
  const chosen = ofPanel ? null : props.detail(beside);
  const chooseDefault = ofPanel ? undefined : props.chooseDefault;
  useLayoutEffect(() => {
    if (beside && chosen === null) chooseDefault?.();
  });
  useLayoutEffect(
    () => (ofPanel && beside && box.current !== null ? standBesidePanel(box.current) : undefined),
    [ofPanel, beside],
  );
  if (ofPanel) {
    return (
      <div ref={box} className={splitView({ beside: beside ? "panel" : false })} data-split={beside ? "panel" : undefined}>
        {props.list(beside)}
      </div>
    );
  }
  return (
    <div ref={box} className={splitView({ beside })} data-split={beside ? "beside" : undefined}>
      {beside || chosen === null
        ? <div className={splitList({ beside })} data-part="split/list">{props.list(beside)}</div>
        : null}
      {chosen === null ? null : <div className={splitDetail({ beside })} data-part="split/detail">{chosen}</div>}
    </div>
  );
}
