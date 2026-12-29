// What the sheet could not read beside the medium's own facts: the follows, and what is being acquired.
//
// THE SHEET ANSWERED « NONE » FOR THEM: « inactif » over a followed show, no acquisition over a running one, and the
// button that asks for the medium again. It says they could not be read, once for both, and reads them again.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import type { Unread } from "../../lib/unread";
import { SurfaceError } from "../../ui/state-surfaces";

/**
 * The one error surface of the reads beside the sheet's own.
 *
 * @param props.follows The follows' failure, or null.
 * @param props.requests The queue's failure, or null.
 * @returns The surface; null when both were read.
 */
export function SheetUnread({ follows, requests }: { follows: Unread | null; requests: Unread | null }): ReactElement | null {
  const { t } = useTranslation();
  const first = follows ?? requests;
  if (first === null) return null;
  const subject = follows === null ? "requestsSubject" : requests === null ? "followsSubject" : "followsAndRequestsSubject";
  return (
    <SurfaceError subject={t(`screens.media.${subject}`)} failure={first.failure}
      onRetry={() => { follows?.retry(); requests?.retry(); }} />
  );
}
