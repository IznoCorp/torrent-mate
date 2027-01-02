// RWK's last pass: when and how, what each tracker gave and why releases were left out, then the candidates, best
// first, each with why it stands there and what became of it.
//
// A CANDIDATE TAKEN KEEPS ITS CONTROL'S PLACE, saying « Pris »: a row that shrank would move the next one under the
// finger.
import type { ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { sizeOf, written } from "../../lib/byte-size";
import type { Schemas } from "../../lib/contract-schemas";
import { momentOf } from "../../lib/clock";
import { trackerName } from "../../lib/tracker-name";
import { Breakable, RELEASE_SEPARATORS } from "../../ui/breakable";
import { Chip } from "../../ui/chip";
import {
  actionButton, factDetail, factList, factName, factRow, factRowBody, guidance, qualityHint,
} from "../../ui/variants";
import type { RatioKeeper, RatioPassState } from "./ratio-reads";
import { useBlockedReason } from "./ratio-mode";
import { reasonWords, refusedCount } from "./ratio-words";

// The decimals a yield is written with.
const YIELD_DECIMALS = 2;

// A gibibyte, in bytes: the yield is served per GiB held.
const GIB = 1024 ** 3;

// THE REASONS NO TAP OVERCOMES: the tracker now counts it, or the client already holds it. Every other one may have
// changed since the pass (room, a tracker that did not answer), so the take stays offered.
const FINAL: ReadonlySet<string> = new Set<Schemas["RwkNotTaken"]>(["freeleech_gone", "in_client", "in_library", "followed"]);

/** What the last pass needs. */
type Props = { keeper: RatioKeeper; state: RatioPassState; pilot: boolean };

/** The last pass and its candidates. */
export function RatioPassView({ keeper, state, pilot }: Props): ReactElement {
  const { t } = useTranslation();
  const blocked = useBlockedReason(keeper, state, false);
  const last = state.last;
  if (last === null) return <p className={guidance()} data-part="rwk/last">{t("screens.rwk.never")}</p>;
  const mode = {
    off: t("screens.rwk.inMode.off"), trial: t("screens.rwk.inMode.trial"), on: t("screens.rwk.inMode.on"),
  }[last.mode];
  const full: ReadonlySet<string> = new Set(keeper.trackers
    .filter((one) => one.takenToday !== null && one.takenToday >= one.batch).map((one) => one.name));
  const tookSome = last.candidates.some((one) => one.taken);
  // WHILE IT TAKES, nothing is concluded: a pass still running has no « nothing was taken » yet.
  const over = last.endedAt !== null;
  // STOPPED IN THE MIDDLE, it may have taken one it had no time to write: « nothing was taken » is not known.
  const conclusion = !over ? null : last.stoppedReason === "interrupted" ? t("screens.rwk.interrupted")
    : last.stoppedReason !== null
    ? t(tookSome ? "screens.rwk.nothingMore" : "screens.rwk.nothingTaken", { why: reasonWords(last.stoppedReason) })
    : tookSome || last.candidates.length === 0 ? null : t("screens.rwk.nothingJudged");
  return (
    <>
      <p className={qualityHint()} data-part="rwk/last">
        {[
          t("screens.rwk.startedAt", { moment: momentOf(last.startedAt) }),
          t(last.byHand ? "screens.rwk.askedByHand" : "screens.rwk.askedBySchedule"),
          mode,
          ...(last.endedAt === null ? [t("screens.rwk.running")] : []),
        ].join(" · ")}
      </p>
      <ol className={factList()} data-part="rwk/searched">
        {last.trackers.map((tracker) => (
          <li key={tracker.name} className={factRow()} data-tracker={tracker.name}>
            <span className={factRowBody()}>
              <span className={factName()}>{trackerName(tracker.name)}</span>
              <span className={factDetail()}>
                {tracker.outcome === "failed" ? t("screens.rwk.trackerFailed")
                  : tracker.outcome === "skipped"
                    ? t("screens.rwk.trackerSkipped", {
                        why: tracker.reason === null ? t("screens.rwk.unknown") : reasonWords(tracker.reason),
                      })
                    : [
                        t("screens.rwk.seen", { count: tracker.seen }),
                        tracker.free === 0 ? t("screens.rwk.freeNone") : t("screens.rwk.freeCount", { count: tracker.free }),
                      ].join(", ")}
              </span>
              {tracker.refused.length === 0 ? null : (
                <span className={factDetail()}>
                  {t("screens.rwk.setAside", {
                    list: tracker.refused.map((one) => refusedCount(one.reason, one.count)).join(", "),
                  })}
                </span>
              )}
            </span>
          </li>
        ))}
      </ol>
      {conclusion === null ? null : <p className={guidance()} data-part="rwk/conclusion">{conclusion}</p>}
      {last.candidates.length === 0 ? (!over ? null :
        <p className={qualityHint()} data-part="rwk/candidates">{t("screens.rwk.noCandidates")}</p>
      ) : (
        <>
          <p className={qualityHint()}>
            {t("screens.rwk.candidatesTitle")}. {t("screens.rwk.candidatesNote")}
          </p>
          <ol className={factList()} data-part="rwk/candidates">
            {last.candidates.map((one) => {
              const taking = state.pendingCandidateId === one.id;
              // A TAKE THE DAY'S NUMBER REFUSES IS NOT OFFERED, read off the count as it stands now.
              const dayFull = !one.taken && full.has(one.tracker);
              const notTaken = dayFull ? "batch_reached" : one.notTaken;
              // WHAT THE WHOLE RELEASE EARNS, the figure it is placed by: a tracker allows few takes a day.
              const daily = (one.pointsPerGibDay ?? 0) * (one.sizeBytes / GIB);
              const points = one.pointsPerGibDay === null || one.pointsSource === "none"
                ? t("screens.rwk.points.none")
                : t(one.pointsSource === "published" ? "screens.rwk.points.published" : "screens.rwk.points.estimate",
                    { count: daily, points: written(daily, YIELD_DECIMALS) });
              return (
                <li key={one.id} className={factRow()} data-part="rwk/candidate" data-candidate={one.id}>
                  <span className={factRowBody()}>
                    <span className={`${factName({ wraps: true })} col-span-full`}>
                      <Breakable text={one.title} at={RELEASE_SEPARATORS} />
                    </span>
                    <span className={factDetail()}>
                      {t("screens.rwk.candidateMeta", {
                        tracker: trackerName(one.tracker), size: sizeOf(one.sizeBytes), count: one.seeders,
                      })}
                    </span>
                    <span className={factDetail()}>{points}</span>
                    <span className={factDetail()}>
                      {t(one.rankedBy === "points" ? "screens.rwk.rank.points" : "screens.rwk.rank.seeders")}
                    </span>
                    {taking ? <span className={factDetail()}>{t("screens.rwk.taking")}</span>
                      : one.taken || notTaken === null ? null : (
                        <span className={factDetail()}>
                          {t("screens.rwk.notTakenWhy", { why: reasonWords(notTaken) })}
                        </span>
                      )}
                    {!pilot && one.taken ? (
                      <span className={factDetail({ holds: "chips" })}>
                        <Chip tone="success" label={t("screens.rwk.taken")} />
                      </span>
                    ) : null}
                    {!pilot || dayFull || (!one.taken && one.notTaken !== null && FINAL.has(one.notTaken)) ? null : (
                      <span className="col-span-full mt-3">
                        {one.taken ? (
                          <button type="button" className={actionButton({ kind: "add", tone: "done", size: "footer" })}
                            disabled>{t("screens.rwk.taken")}</button>
                        ) : (
                          <button type="button" className={actionButton({ kind: "panelAction", size: "footer" })}
                            data-rwk-take={one.id} disabled={blocked !== null}>
                            {taking ? t("screens.rwk.taking") : t("screens.rwk.take")}
                          </button>
                        )}
                      </span>
                    )}
                  </span>
                </li>
              );
            })}
          </ol>
          {!last.candidatesLeftOut ? null : (
            <p className={qualityHint()} data-part="rwk/left-out">
              {t("screens.rwk.leftOut", { count: last.candidatesLeftOut })}
            </p>
          )}
        </>
      )}
    </>
  );
}
