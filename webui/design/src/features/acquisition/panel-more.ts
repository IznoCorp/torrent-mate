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
// ITS FACTS ARE READ, never declared, and never those of the moment it opened: the last pass, what it found and
// what became of it, the next one and the button are one live block, which Système owns and registers. They were
// two constants once, « il y a 22 min » and « dans 38 min » (§ 13), then two reads the open sheet never made again.
//
// « Vérifier maintenant » is the trigger DOIT-6 names, inside that block.
import i18next from "i18next";
import { accountQuery } from "../../lib/account";
import { checkScope } from "../../lib/check-scope";
import type { Schemas } from "../../lib/contract-schemas";
import { rightsOf } from "../../lib/rights";
import { registerProducer, type PanelCache, type PanelDescriptor } from "../../ui/panel/contract";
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
  const scope = checkScope(rightsOf(cache.held<Schemas["Account"]>(accountQuery.queryKey)));
  const automatic = translate(detectionJob(cache)?.enabled === false ? "panels.standby.metaOff" : "panels.standby.meta");
  return {
    title: translate("panels.standby.title"),
    // A DETECTION THE READ SAYS IS OFF does not « se fait automatiquement » (row 786 j): the explanation said it
    // ran at regular intervals right above « Aucune : la détection est désactivée ».
    // THEN WHAT A TAP DOES, which can download: the sentence Système's block says, for the same account.
    meta: scope === null ? automatic : `${automatic} ${translate(`screens.system.watchEffect.${scope}`)}`,
    // WHERE THE CHECK STANDS, AND ITS BUTTON, ARE LIVE: Système registers the block, over the reads its own screen
    // draws (`features/system/detection-block.tsx`). Facts held here would be those of the sheet's opening.
    blocs: [{ type: "detection" }],
  };
}

registerProducer("more", { produce: standbyPanel, needs: [schedulersQuery] });
