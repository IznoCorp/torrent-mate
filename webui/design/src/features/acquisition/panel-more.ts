// « Détection des nouveautés » — the « ⋮ » sheet of the Acquisition page.
//
// It says what it does: it checks whether the follows have something new, so that
// it gets searched for — and that a tap searches and takes it at once, within the
// limits, for an account that may (the operator, 2026-12-26). It lives with Acquisitions because that is what makes it
// change — when the check last ran, and when it runs next.
//
// THE RATIO AND THE OBLIGATIONS ARE NOT HERE: they have their own page, the
// « Trackers » one, per tracker and per torrent, with its badge on the bar
// (§ 18). A global figure here would be a second answer to a question that
// page already answers — and a ratio averaged across trackers, which § 18 refuses.
//
// ITS TWO FACTS ARE READ, never declared: the detection job's last and next pass, off the
// scheduler read Système draws (`GET /maintenance/schedulers`, job `follow-detect`). They were two
// constants once, « il y a 22 min » and « dans 38 min », printed whatever the detection did
// (§ 13: a displayed constant). A pass the read does not hold is said as none, never invented.
//
// « Vérifier maintenant » is the trigger DOIT-6 names, and it is
// unchanged: a producer here offers exactly what it offered.
import { icons } from "../../lib/shell-doors";
import i18next from "i18next";
import { accountQuery } from "../../lib/account";
import { checkScope } from "../../lib/check-scope";
import { momentOf } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";
import { rightsOf } from "../../lib/rights";
import { registerProducer, type FactLine, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
import { schedulersQuery } from "./queries";


/** The scheduled job that runs the detection, as the contract names it. */
const DETECTION_JOB = "follow-detect";

/**
 * The detection's job, as the scheduler read holds it.
 *
 * Args:
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The job, or undefined while the read has not landed (or holds no such job).
 */
function detectionJob(cache: PanelCache): Schemas["SchedulerFact"] | undefined {
  return cache.held<Schemas["SchedulerFact"][]>(schedulersQuery.queryKey)?.find((one) => one.id === DETECTION_JOB);
}

// How a pass that did not succeed is worded beside its time; a success says its time alone.
const ENDED_BADLY: Readonly<Record<string, string>> = {
  error: "panels.standby.lastFailed",
  killed: "panels.standby.lastKilled",
  incomplete: "panels.standby.lastIncomplete",
};

/**
 * The last pass, as its line says it: when, and how it ended when it did not succeed.
 *
 * A PASS THAT FAILED IS NOT « A CHECK THAT TOOK PLACE »: its time alone read as one, where Système words the same
 * fact « … — elle a échoué ».
 *
 * Args:
 *     at: When the pass ran, in epoch seconds.
 *     outcome: How it ended, in the contract's names, or null when the read holds none.
 *
 * Returns:
 *     The line's value.
 */
function lastPassOf(at: number, outcome: string | null | undefined): string {
  const key = ENDED_BADLY[outcome ?? ""];
  return key === undefined ? momentOf(at) : i18next.t(key, { when: momentOf(at) });
}

/**
 * The detection's two fact lines, from the scheduler read.
 *
 * Args:
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The last and next pass, or none while the read has not landed (or holds no such job): the sheet
 *     then offers its button without a figure it cannot back.
 */
function passes(cache: PanelCache): FactLine[] {
  const job = detectionJob(cache);
  if (job === undefined) return [];
  const translate = i18next.t.bind(i18next);
  return [
    { c: translate("panels.standby.lastPass"), v: job.lastAt === null ? translate("panels.standby.neverRan") : lastPassOf(job.lastAt, job.lastOutcome) },
    { c: translate("panels.standby.nextPass"), v: job.nextAt === null ? translate("panels.standby.noNext") : momentOf(job.nextAt) },
  ];
}

/**
 * Builds the « ⋮ » sheet's descriptor.
 *
 * Args:
 *     _subject: Unused: the sheet has one subject.
 *     cache: What the query cache holds.
 *
 * Returns:
 *     The descriptor. It never answers null: without the scheduler read the sheet keeps its button.
 */
function standbyPanel(_subject: string, cache: PanelCache): PanelDescriptor {
  const translate = i18next.t.bind(i18next);
  const lines = passes(cache);
  const scope = checkScope(rightsOf(cache.held<Schemas["Account"]>(accountQuery.queryKey)));
  const automatic = translate(detectionJob(cache)?.enabled === false ? "panels.standby.metaOff" : "panels.standby.meta");
  return {
    title: translate("panels.standby.title"),
    // A DETECTION THE READ SAYS IS OFF does not « se fait automatiquement » (row 786 j): the explanation said it
    // ran at regular intervals right above « Aucune : la détection est désactivée ».
    // THEN WHAT A TAP DOES, which can download: the sentence Système's block says, for the same account.
    meta: scope === null ? automatic : `${automatic} ${translate(`screens.system.watchEffect.${scope}`)}`,
    blocs: [
      lines.length === 0 ? null : { type: "faits", lignes: lines },
      // THE BUTTON IS OFFERED TO WHO MAY PRESS IT: the sentence above says why it is not there.
      scope === "refused" ? null : {
        type: "actions",
        actions: [
          {
            text: translate("panels.standby.runNow"),
            icone: icons.refresh,
            ton: "primary",
            // THE SAME VERB THE LEVERS SECTION EMITS, registered once in
            // `features/system/watch-run.ts`. This button used to carry a name
            // nothing answered: it said a sentence and asked the server for
            // nothing, which is what the register row about it is.
            target: { "watch-now": "" },
          },
        ],
      },
    ],
  };
}

registerProducer("more", { produce: standbyPanel, needs: [schedulersQuery] });
