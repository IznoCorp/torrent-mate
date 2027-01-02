// « Vérifications » — each rule the library is verified by, one by one, with its last result.
//
// THE SHAPE OF THE COMMANDS' RUBRICS (`page.tsx`): a row is the control, and what it does stands in the bottom panel
// (`checks-panel.tsx`), where the check is launched and its findings are listed.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import type { FactRow } from "../../ui/fact-rows";
import { FactRows } from "../../ui/fact-rows";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { TopicRow } from "../../ui/topic-row";
import { factList } from "../../ui/variants";
import { useChecks } from "./checks-queries";
import { checkWords, resultWords, say } from "./checks-words";

/** The rubric that is no group of commands: the library's checks. */
export const CHECKS = "checks";

/**
 * The rubric's row among Maintenance's, with how many checks found something.
 *
 * @param props.pane Whether the rubrics stand beside the one shown.
 * @param props.current Whether this is the one shown.
 * @returns The row.
 */
export function ChecksRow({ pane, current }: { pane?: boolean; current?: boolean }): ReactElement {
  const { t } = useTranslation();
  const checks = useChecks().data;
  const flagged = checks?.filter((one) => one.findings > 0).length ?? 0;
  const value = flagged === 0 ? "" : say("flagged", { count: flagged });
  return (
    <TopicRow pane={pane} current={current} title={say("title")} subtitle={say("explanation")}
      value={`${value}${t("screens.maintenance.arrow")}`} target={{ "data-maintopic": CHECKS }} />
  );
}

/**
 * Every check, under its rubric.
 *
 * @returns The rows; the reason when they could not be read.
 */
export function Checks(): ReactElement {
  const checks = useChecks();
  if (checks.data === undefined) {
    return checks.isError
      ? <SurfaceError subject={say("errorSubject")} failure={checks.error ?? undefined} />
      : <Skeletons count={3} shape="card" />;
  }
  const rows: FactRow[] = checks.data.map((state) => ({
    label: checkWords(state.check).title,
    fact: state.check,
    value: resultWords(state),
    secondaryLine: checkWords(state.check).explanation,
    // NEUTRAL until something was found: red is for what is broken, and a finding is what waits for a look.
    tone: state.findings > 0 && !state.running ? "warning" : undefined,
    valueWraps: true,
    target: { checkopen: state.check },
  }));
  return (
    <ol className={factList()} data-part="maintenance/checks">
      <FactRows rows={rows} />
    </ol>
  );
}
