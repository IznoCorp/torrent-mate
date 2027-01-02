// A next page that did not arrive: said at the foot of the list, under the rows held, with the way to ask again.
import type { ReactElement, ReactNode } from "react";

import { loadError, loadErrorAction } from "./variants";

/**
 * The foot of a list whose next page failed.
 *
 * @param props What is said, the button's words, and what asks again.
 * @returns The foot.
 */
export function PageMissed({ children, retry, onRetry }: { children: ReactNode; retry: string; onRetry: () => void }): ReactElement {
  return (
    <div className={loadError()} data-part="load-error">
      {children}
      {/* IT ONLY READS: the tap guard takes it for no act, or it drops the first tap on it, risen where « show more » was. */}
      <button type="button" className={loadErrorAction()} data-read-on="" onClick={onRetry}>{retry}</button>
    </div>
  );
}
