// THE STAGING'S QUARANTINE: what was set aside, what it weighs, and its deletion for good.
//
// « ABANDONNER » MOVES A MEDIUM THERE and nothing ever took it out: the bytes stayed on the machine with no way to
// give them back. The heaviest first, each with the place it was in; the ones chosen go after a confirmation that
// names them. An entry a torrent still has its files in is listed with that reason and cannot be chosen: the server
// judges it again at the act, whatever this list said. One whose deletion waits its turn says so and cannot be chosen
// again: asked twice, it would only join the act listed above.
//
// BESIDE THEM, WHAT A CORRECTION MOVED OUT OF A LIBRARY FOLDER, kept on its own disk: deleted as the others are, or
// given back to its folder.
import { Fragment, useState, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useRights } from "../../lib/account";
import { sizeOf } from "../../lib/byte-size";
import { dayStampOf } from "../../lib/clock";
import { quarantineKeptWords } from "../../lib/queued-acts";
import { QueuedActs } from "../../ui/queued-acts";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { actionButton, option, optionLabel, optionList, optionMark, section, sectionHeading } from "../../ui/variants";
import { guidance, ruleNote } from "../../ui/variants/layout";
import { askToEmpty, askToReturn, type QuarantinedEntry } from "./quarantine-act";
import { useQuarantine } from "./queries";
import { marksUnbroken } from "../../lib/unbroken";

/** The acts asked from this list. */
const VERBS = ["delete_quarantined", "return_quarantined"] as const;

/**
 * What one entry holds, where it was and since when it is there, on one line.
 *
 * @param entry The entry.
 * @returns The line; the facts the journal does not hold are left out.
 */
export function entryLine(entry: QuarantinedEntry, t: (key: string, options?: Record<string, string | number>) => string): string {
  const said = (key: string, options?: Record<string, string | number>) => t(`screens.maintenance.quarantine.${key}`, options);
  return [
    said("holds", { count: entry.files, size: sizeOf(entry.sizeBytes) }),
    entry.origin === null ? said("originUnknown") : said(entry.verticalTrailer ? "verticalOrigin" : entry.former ? "formerOrigin" : "origin", { origin: entry.origin }),
    ...(entry.setAsideAt === null ? [] : [said("since", { when: dayStampOf(entry.setAsideAt) })]),
  ].join(" · ");
}

/**
 * Whether an entry can be chosen: nothing keeps it, no act on it waits, and its reader may delete it.
 *
 * @param entry The entry.
 * @param ofLibrary Whether the reader may delete the library's files, which a corrected folder's are.
 * @returns True where ticking it would do something.
 */
const canGo = (entry: QuarantinedEntry, ofLibrary: boolean): boolean =>
  entry.kept === null && !entry.deletionQueued && !entry.returnQueued && (ofLibrary || !entry.former);

/**
 * What stands under an entry that cannot be chosen: the act that waits on it, or why it stays.
 *
 * @param props.entry The entry.
 * @param props.ofLibrary Whether the reader may delete the library's files.
 * @returns The line; null under one that can.
 */
function Standing({ entry, ofLibrary }: { entry: QuarantinedEntry; ofLibrary: boolean }): ReactElement | null {
  const { t } = useTranslation();
  if (entry.deletionQueued) return <small data-part="quarantine/queued">{t("screens.maintenance.quarantine.queued")}</small>;
  if (entry.returnQueued) return <small data-part="quarantine/queued">{t("screens.maintenance.quarantine.returnWaiting")}</small>;
  if (entry.kept !== null) return <small data-part="quarantine/kept">{quarantineKeptWords(entry.kept)}</small>;
  return entry.former && !ofLibrary ? <small data-part="quarantine/kept">{t("screens.maintenance.quarantine.formerRight")}</small> : null;
}

/**
 * The section: its entries, the ones chosen, and the act.
 *
 * @returns The section; it says when the quarantine is empty, and when it could not be read.
 */
export function QuarantineSection(): ReactElement {
  const { t } = useTranslation();
  const rights = useRights();
  const { data, isError, error } = useQuarantine();
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set());
  const heading = <h2 className={sectionHeading()} data-part="heading">{t("screens.maintenance.quarantine.heading")}</h2>;
  if (data === undefined) {
    return (
      <>
        {heading}
        {isError
          ? <SurfaceError subject={t("screens.maintenance.quarantine.errorSubject")} failure={error ?? undefined} />
          : <div className={section()} data-part="section"><Skeletons count={1} shape="card" /></div>}
      </>
    );
  }
  const { entries, disksAway } = data;
  const ofLibrary = rights.holds("library.delete");
  const mayDelete = rights.holds("pipeline.control");
  // WHAT IS CHOSEN IS WHAT IS STILL THERE AND WOULD GO: an entry gone, or held since, leaves the choice with it.
  const going = entries.filter((entry) => chosen.has(entry.id) && canGo(entry, ofLibrary));
  const total = entries.reduce((bytes, entry) => bytes + entry.sizeBytes, 0);
  const toggle = (id: string) => {
    const next = new Set(chosen);
    if (!next.delete(id)) next.add(id);
    setChosen(next);
  };
  return (
    <>
      {heading}
      <div className={guidance()} data-part="guidance">
        {entries.length === 0
          ? t(`screens.maintenance.quarantine.${disksAway.length === 0 ? "empty" : "emptyElsewhere"}`)
          : t("screens.maintenance.quarantine.guidance", { count: entries.length, size: sizeOf(total) })}
      </div>
      {/* A DISK AWAY KEEPS WHAT NOBODY CAN LIST: « vide » said that nothing was there. */}
      {disksAway.length === 0 ? null : (
        <p className={ruleNote()} data-part="quarantine/away">
          {t("screens.maintenance.quarantine.away", { count: disksAway.length, disks: disksAway.join(", ") })}
        </p>
      )}
      <QueuedActs verbs={VERBS} entries={entries.map((entry) => entry.id)} />
      {entries.length === 0 ? null : (
        <div className={`${optionList()} quarantine`} data-part="quarantine"
          data-unsent={going.length > 0 ? "" : undefined}>
          {entries.map((entry) => (
            <Fragment key={entry.id}>
            <button
              type="button"
              className={`${option()} check`}
              data-part="quarantine/entry"
              data-fact={entry.id}
              {...(mayDelete ? { role: "checkbox", "aria-checked": chosen.has(entry.id) && canGo(entry, ofLibrary) } : {})}
              disabled={!mayDelete || !canGo(entry, ofLibrary)}
              onClick={() => toggle(entry.id)}
            >
              {mayDelete ? <span className={optionMark({ kind: "check" })} /> : null}
              <span className={optionLabel({ wraps: true })}>
                {marksUnbroken(entry.title)}
                <small>{entryLine(entry, t)}</small>
                <Standing entry={entry} ofLibrary={ofLibrary} />
              </span>
            </button>
            {/* WHAT A CORRECTION MOVED OUT OF A FOLDER GOES BACK TO IT: it was moved without knowing whose it was. */}
            {mayDelete && entry.former && entry.origin !== null && !entry.deletionQueued && !entry.returnQueued ? (
              <button type="button" className={actionButton({ kind: "cardFoot" })} data-part="quarantine/return"
                aria-label={t("screens.maintenance.quarantine.giveBackOf", { title: entry.title })}
                onClick={(event) => askToReturn(entry, event.currentTarget)}>
                {t("screens.maintenance.quarantine.giveBack")}
              </button>
            ) : null}
            </Fragment>
          ))}
          {mayDelete ? (!entries.some((entry) => canGo(entry, ofLibrary)) ? null : (
            <button
              type="button"
              className={actionButton({ kind: "panelAction", size: "screen", tone: "danger" })}
              data-part="quarantine/delete"
              disabled={going.length === 0}
              onClick={(event) => askToEmpty(going, event.currentTarget)}
            >
              {going.length === 0
                ? t("screens.maintenance.quarantine.choose")
                : t("screens.maintenance.quarantine.act", {
                  count: going.length, size: sizeOf(going.reduce((bytes, entry) => bytes + entry.sizeBytes, 0)),
                })}
            </button>
          )) : null}
        </div>
      )}
    </>
  );
}
