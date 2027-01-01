// A LIST AND ITS DETAIL (choice 5A of 2027-01-01, and 2B after it): side by side where the container holds both, one
// at a time otherwise — the detail once something is chosen, the list while nothing is.
//
// IT KNOWS NO DOMAIN: what is chosen, and where that is written, are the page's.
import { useLayoutEffect, useRef, type ReactElement, type ReactNode } from "react";
import { useBeside } from "../lib/beside";
import { splitDetail, splitList, splitView } from "./variants/split";

/**
 * The two, arranged by their container.
 *
 * @param props.list The list, told whether the detail stands beside it.
 * @param props.detail The detail, told the same; null while nothing is chosen.
 * @param props.chooseDefault Chooses what is shown by default, asked when the two stand side by side and nothing is
 *     chosen. It does nothing while there is nothing to choose yet.
 * @returns The two.
 */
export function SplitView({ list, detail, chooseDefault }: {
  list: (beside: boolean) => ReactNode;
  detail: (beside: boolean) => ReactNode;
  chooseDefault?: () => void;
}): ReactElement {
  const box = useRef<HTMLDivElement>(null);
  const beside = useBeside(box);
  const chosen = detail(beside);
  useLayoutEffect(() => {
    if (beside && chosen === null) chooseDefault?.();
  });
  return (
    <div ref={box} className={splitView({ beside })} data-split={beside ? "beside" : undefined}>
      {beside || chosen === null
        ? <div className={splitList({ beside })} data-part="split/list">{list(beside)}</div>
        : null}
      {chosen === null ? null : <div className={splitDetail({ beside })} data-part="split/detail">{chosen}</div>}
    </div>
  );
}
