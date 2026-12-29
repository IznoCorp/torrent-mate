// What the sheet could not read beside the medium's own facts: the follows, what is being acquired, the downloads.
//
// THE SHEET ANSWERED « NONE » FOR THEM: « inactif » over a followed show, no acquisition over a running one, and the
// button that asks for the medium again. It says they could not be read, once for all, and reads them again.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { unreadAmong, type Unread } from "../../lib/unread";
import { SurfaceUnread } from "../../ui/state-surfaces";

/** The reads, in the order they are named. */
const SUBJECTS = ["follows", "requests", "downloads"] as const;

/**
 * The one error surface of the reads beside the sheet's own.
 *
 * @param props What is unread of each, null for one that was read.
 * @returns The surface; null when all were read.
 */
export function SheetUnread(props: Record<(typeof SUBJECTS)[number], Unread | null>): ReactElement | null {
  const { t, i18n } = useTranslation();
  const unread = unreadAmong(...SUBJECTS.map((one) => props[one]));
  if (unread === null) return null;
  const named = SUBJECTS.filter((one) => props[one] !== null).map((one) => t(`screens.media.${one}Subject`));
  return <SurfaceUnread subject={new Intl.ListFormat(i18n.language).format(named)} unread={unread} />;
}
