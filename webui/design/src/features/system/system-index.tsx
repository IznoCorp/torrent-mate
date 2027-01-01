// Système's index: one line a section, each with what the menu's badge counts there.
//
// ONE DERIVATION WITH THE BADGE (`./badge`): each thing it counts stands in one section, or in Maintenance, so the
// lines add up to the menu's number.
//
// A LINE OF A PAGE THE ACCOUNT MAY NOT OPEN IS NOT DRAWN (operator, 2026-12-30): Maintenance and Réglages have their
// own rights; the sections are Système's, which opened this page.
import { Reading } from "../../ui/state-surfaces";
import { useTranslation } from "react-i18next";
import type { ReactElement } from "react";
import { useRights } from "../../lib/account";
import { SYSTEM_SECTIONS, type SystemSection } from "../../lib/addresses";
import { useQueuedActs } from "../../lib/queued-acts";
import { unreadOf } from "../../lib/unread";
import { Chip } from "../../ui/chip";
import { showsAct } from "../../ui/queued-acts";
import { TopicRow } from "../../ui/topic-row";
import { emptyNote } from "../../ui/variants";
import { systemAttention, useSystemBadgeReads } from "./badge";

/** The words of each section's line: its heading, the one its own page draws. */
const TITLES: Readonly<Record<SystemSection, string>> = {
  services: "screens.system.services",
  schedulers: "screens.system.schedulers",
  pipeline: "screens.system.pipeline",
  acts: "acts.heading",
  runs: "screens.system.runs",
  disks: "screens.system.disks",
  index: "screens.system.index",
  dependencies: "screens.system.dependencies",
  errors: "screens.system.codeErrors",
};

/**
 * Whether the queue of acts has anything to say here: one waiting or ended today, or a queue that could not be read.
 *
 * @returns True when its section is drawn.
 */
function useSaysActs(): boolean {
  const queue = useQueuedActs();
  return unreadOf(queue) !== null || (queue.data?.acts ?? []).some((act) => showsAct(act, { ended: "day" }));
}

/**
 * What the acts' page says when nothing waits any more — reached by its address, or emptied while it is read.
 *
 * @returns The sentence, or nothing.
 */
export function NothingQueued(): ReactElement | null {
  const { t } = useTranslation();
  const queue = useQueuedActs();
  if (useSaysActs()) return null;
  // « NONE » IS AN ANSWER: never said while the queue is on its way.
  return queue.data === undefined ? <Reading />
    : <p className={emptyNote()} data-part="empty-state">{t("screens.system.noActs")}</p>;
}

/**
 * What sits at a line's end: the things counted there, where there are any, and the arrow.
 *
 * @param props.count How many the badge counts there.
 * @returns The line's end.
 */
function LineEnd({ count }: { count: number }): ReactElement {
  const { t } = useTranslation();
  return (
    <span className="flex items-center gap-4">
      {count > 0 ? <span data-part="topic/badge"><Chip tone="danger" label={String(count)} /></span> : null}
      {t("screens.system.arrow")}
    </span>
  );
}

/**
 * The lines of the index.
 *
 * @param props.beside Whether the section shown stands beside the index.
 * @param props.opened The section shown there.
 * @returns One line a section, then Maintenance's and Réglages'.
 */
export function SystemIndex({ beside, opened }: { beside?: boolean; opened?: string }): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  useSystemBadgeReads();
  const saysActs = useSaysActs();
  const attention = systemAttention();
  // WHAT NO SECTION HOLDS IS MAINTENANCE'S: what a crash left, a lock whose process is gone.
  const countIn = (section: string | null): number => attention.filter((one) => one.section === section).length;
  return (
    <div className={beside ? undefined : "mt-7"} data-part="system/index">
      {SYSTEM_SECTIONS.filter((section) => section !== "acts" || saysActs).map((section) => (
        <TopicRow key={section} title={t(TITLES[section])} value={<LineEnd count={countIn(section)} />}
          pane={beside} current={section === opened}
          target={{ "data-system-section": section }} />
      ))}
      {rights.holds("system.view") ? (
        <TopicRow pane={beside} title={t("navigation.pages.maint")} value={<LineEnd count={countIn(null)} />} target={{ "data-page": "maint" }} />
      ) : null}
      {rights.holds("configuration.view") ? (
        <TopicRow pane={beside} title={t("screens.system.settings")} subtitle={t("screens.system.settingsSubtitle")}
          value={<LineEnd count={0} />} target={{ "data-page": "cfg" }} />
      ) : null}
    </div>
  );
}
