// What holds the pipeline, and what a crash left behind.
//
// FIVE FACTS, AND EACH CARRIES WHAT MAKES IT DECIDABLE. « Pris » is not a fact
// anybody can act on; « Pris — il y a 4 jours » is. So every row that has an
// age says it, and the two sentinels say « Inactive » rather than nothing when
// they are off — a blank reads as « not asked », which is what §8 refuses.
//
// NO PROCESS IDENTIFIER IS PRINTED. The answer carries one and this block draws
// it nowhere: a pid is jargon to the person this interface is for, and the
// width is the rare resource. What is printed is the AGE, which is what the
// operator decides on.
//
// AND THE REPAIR IS NOT HERE. A stale writer is settled by the supervisor at
// its next pass, and a list of leftovers by a Maintenance command, so this
// block offers the way there and no verb of its own — the block that REPORTS
// is not the block that ACTS.
import { useTranslation } from "react-i18next";
import { FactRows, type FactRow } from "../../ui/fact-rows";
import { Reading } from "../../ui/state-surfaces";
import { crossReference, crossReferenceLink, factList, section } from "../../ui/variants";
import { useLocks } from "./locks-queries";
import { ageInWords, deletionsRow, diskName, leftoversRow, lockHolderLine, orphanKind, staleLockRow, unavailableRow } from "./compose";
import type { ReactElement } from "react";

/**
 * The locks block: what holds the pipeline, and what a crash left behind.
 *
 * @returns The five fact rows, the entries the sweep found, and the way to the
 *   command that repairs them.
 */
export function LocksBlock(): ReactElement {
  const { t } = useTranslation();
  const { data: locks, isError } = useLocks();

  if (locks === undefined && isError) {
    return (
      <div className={section()} data-part="locks">
        <ol className={factList()} data-part="flux"><FactRows rows={[unavailableRow("locks")]} /></ol>
      </div>
    );
  }
  // THE READ HAS NOT ANSWERED YET: the whole block is a skeleton, because none
  // of the five facts is known. That is the one case where a skeleton over the
  // block is right — §13's « what is unknown is not printed as an answer ».
  if (locks === undefined) {
    return (
      <div className={section()} data-part="locks">
        <Reading count={5} />
      </div>
    );
  }

  const lock = locks.pipelineLock;
  const sentinels = locks.sentinels;
  const lockValue = lock.held
    ? t("screens.system.lockHeld", { age: ageInWords(lock.ageS, t) })
    : t("screens.system.lockFree");

  const rows: FactRow[] = [
    lock.stale ? staleLockRow() : {
      label: t("screens.system.pipelineLock"),
      value: lockValue,
      tone: lock.held ? "info" : "success",
      secondaryLine: lockHolderLine(lock),
    },
    {
      // THE PAUSE, ENGAGED, IS SAID « en pause » — the state it puts the
      // pipeline in, not the pair's « actif » — and since when stands under it.
      label: t("screens.system.pauseSentinel"),
      value: sentinels.pause ? t("states.paused") : t("states.inactive_feminine"),
      tone: sentinels.pause ? "warning" : "success",
      secondaryLine: sentinels.pause ? ageInWords(sentinels.pauseAgeS, t) : undefined,
    },
  ];

  rows.push(deletionsRow(locks.deletionsHeld));

  // THE PARTS ARE NAMED ONE BY ONE, in the order the rows are built: the rule
  // reads each fact by its own name, so a block that drew four of five says
  // WHICH one is missing rather than « the block is wrong ».
  const PARTS = ["locks/pipeline", "locks/pause-sentinel", "locks/deletions"];

  return (
    <div className={section()} data-part="locks">
      <ol className={factList()} data-part="flux">
        <FactRows rows={rows.map((row, index) => ({ ...row, part: PARTS[index] }))} />
      </ol>

      <div data-part="locks/sweep">
        <ol className={factList()} data-part="flux">
          {/* A COUNT STILL RUNNING HAS ITS ROW, « comptage en cours »: the badge counts nothing of it, so it is said here. */}
          <FactRows rows={[leftoversRow(locks.sweep)]} />
          {/* AN ENTRY IS NAMED BY ITS MEDIUM AND ITS DISK: the local path is the machine's, never drawn. */}
          <FactRows
            rows={locks.sweep.orphans.map((orphan) => ({
              label: orphan.name,
              value: ageInWords(orphan.ageS, t),
              secondaryLine: t("screens.system.orphanLine", {
                kind: orphanKind(orphan.prefix), disk: diskName(orphan.disk),
              }),
              part: "locks/orphan",
            }))}
          />
        </ol>
      </div>

      <button className={crossReference()} data-part="cross-reference" data-page="maint">
        {t("screens.system.toLocksRepair")}
        <span className={crossReferenceLink()}>{t("screens.system.toMaintenanceLink")}</span>
      </button>
    </div>
  );
}
