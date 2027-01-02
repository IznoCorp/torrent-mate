// « Épisodes hors catalogue » — the queue of the files whose number the provider's catalogue lacks, by show.
//
// THE FACT, WITHOUT A JUDGMENT (B-475): the file, where it is, the number it bears, and what the catalogue holds near
// it. Two answers stand under each: it is right, or it is another episode of its show. A whole season or show is
// answered at once, since one show counted otherwise by its provider may hold hundreds.
import { showActs } from "./variants";
import { useState, type ReactElement } from "react";
import { useTranslation } from "react-i18next";
import { useQueryClient } from "@tanstack/react-query";
import { useFlights } from "../../lib/acts-in-flight";
import { sizeOf } from "../../lib/byte-size";
import { dayOf } from "../../lib/clock";
import { sheetLinkAttributes } from "../../lib/held-identity";
import { correctionWords } from "../../lib/refusal";
import { Disclosure } from "../../ui/disclosure";
import { QueuedActs } from "../../ui/queued-acts";
import { TopicRow } from "../../ui/topic-row";
import { Skeletons, SurfaceError } from "../../ui/state-surfaces";
import { Opener } from "../../ui/opener";
import {
  actionButton, factActions, factDetail, factList, factName, factRow, factRowBody, factValue, sectionHeading,
} from "../../ui/variants";
import {
  accept, ANSWERING, dismiss, episodesNamed, say, seasonNamed, takeBack, undo, useOffCatalogue, type EpisodeCorrection,
  type OffCatalogueFile, type OffCatalogueShow, type UnplacedShow,
} from "./off-catalogue-acts";
import { CorrectionForm } from "./off-catalogue-form";

/** The rubric that is no group of commands: the episodes the provider's catalogue does not know. */
export const OFF_CATALOGUE = "off-catalogue";

/** How many files of a season, or corrections, are drawn before the rest is asked for. */
const DRAWN = 20;

/** What is asked here that may wait its turn: a folder to make or to take back is never done on the spot. */
const CORRECTION_ACTS = ["correct_episode", "undo_correction", "close_correction"] as const;

/** The look of an answer under a row. */
const ANSWER = actionButton({ kind: "panelAction", tone: "plain" });

/**
 * The way to a show's sheet, which every medium named here has (NE-DOIT-PAS-9): the shell's own door answers the tap.
 *
 * @param props.title The show.
 * @param props.of Its address.
 * @returns The control.
 */
function SheetLink({ title, of }: { title: string; of: OffCatalogueShow["ref"] }): ReactElement {
  return (
    <Opener className={ANSWER} data-mediasheet={title} {...sheetLinkAttributes({ [of.provider]: of.providerId }, "show")}>
      {say("sheet")}
    </Opener>
  );
}

/**
 * What the catalogue holds near a file's number.
 *
 * @param file The file.
 * @returns « Le catalogue a : S01E09 Titre, … ».
 */
export function nearbyWords(file: OffCatalogueFile): string {
  const episodes = file.nearby.map((one) => {
    const number = `S${String(one.season).padStart(2, "0")}E${String(one.episode).padStart(2, "0")}`;
    return one.title === null ? number : `${number} ${one.title}`;
  });
  return say("nearby", { episodes: episodes.join(", ") });
}

/**
 * One file: what it is, what the catalogue holds near it, and the two answers.
 *
 * @param props.show Its show.
 * @param props.file The file.
 * @returns The row.
 */
function FileRow({ show, file }: { show: OffCatalogueShow; file: OffCatalogueFile }): ReactElement {
  const client = useQueryClient();
  const held = useFlights().has(ANSWERING);
  const [correcting, setCorrecting] = useState(false);
  return (
    <li className={factRow()} data-part="off-catalogue/file">
      <div className={factRowBody()}>
        <span className={factName({ wraps: true })}>{file.name}</span>
        <span className={factValue()}>{sizeOf(file.sizeBytes)}</span>
        <span className={factDetail()}>{`${episodesNamed(file)} · ${file.disk} · ${file.folder}`}</span>
        <span className={factDetail()}>{nearbyWords(file)}</span>
        <div className={factDetail()}>
          <div className={factActions()}>
            <button type="button" className={ANSWER} disabled={held} onClick={() => accept(client, show, [file], episodesNamed(file))}>
              {say("right")}
            </button>
            <button type="button" className={ANSWER} disabled={held} aria-expanded={correcting} onClick={() => setCorrecting(!correcting)}>
              {say(correcting ? "hideForm" : "another")}
            </button>
          </div>
          {correcting ? <div className="mt-5"><CorrectionForm show={show} file={file} /></div> : null}
        </div>
      </div>
    </li>
  );
}

/**
 * One season of a show: its files, and the one answer for all of them.
 *
 * @param props.show The show.
 * @param props.season The season.
 * @param props.files Its files.
 * @returns The section.
 */
function SeasonFiles({ show, season, files }: { show: OffCatalogueShow; season: number; files: OffCatalogueFile[] }): ReactElement {
  const client = useQueryClient();
  const held = useFlights().has(ANSWERING);
  const [drawn, setDrawn] = useState(DRAWN);
  const where = `${show.title} · ${seasonNamed(season)}`;
  return (
    <section className="flex flex-col gap-3 mt-5" data-part="off-catalogue/season">
      <h3 className={sectionHeading()}>{seasonNamed(season)}</h3>
      {files.length > 1 ? (
        <button type="button" className={ANSWER} disabled={held} onClick={() => accept(client, show, files, where)}>
          {say("rightSeason", { count: files.length })}
        </button>
      ) : null}
      <ol className={factList()}>
        {files.slice(0, drawn).map((file) => <FileRow key={file.id} show={show} file={file} />)}
      </ol>
      {files.length > drawn ? (
        <button type="button" className={ANSWER} onClick={() => setDrawn(drawn + DRAWN)}>
          {say("more", { count: files.length - drawn })}
        </button>
      ) : null}
    </section>
  );
}

/**
 * One show, folded: how many files wait, what the catalogue holds, then its seasons.
 *
 * @param props.show The show.
 * @param props.open Whether it is drawn open: the only show of the queue is.
 * @returns The fold.
 */
function ShowFiles({ show, open }: { show: OffCatalogueShow; open: boolean }): ReactElement {
  const client = useQueryClient();
  const held = useFlights().has(ANSWERING);
  const seasons = [...new Set(show.files.map((file) => file.season))];
  const holds = show.seasons.map((one) => say("seasonHolds", { season: seasonNamed(one.season), count: one.episodes }));
  return (
    <Disclosure data-part="off-catalogue/show" open={open} summary={say("showLine", { title: show.title, count: show.files.length })}>
      <p className={factDetail()}>{say("catalogueHolds", { provider: show.ref.provider.toUpperCase(), seasons: holds.join(", ") })}</p>
      {show.catalogueReadAt === null
        ? null : <p className={factDetail()}>{say("catalogueReadAt", { date: dayOf(show.catalogueReadAt) })}</p>}
      <div className={showActs()} data-part="off-catalogue/show-acts">
        <SheetLink title={show.title} of={show.ref} />
        {seasons.length > 1 ? (
          <button type="button" className={ANSWER} disabled={held} onClick={() => accept(client, show, show.files, show.title)}>
            {say("rightShow", { count: show.files.length })}
          </button>
        ) : null}
      </div>
      {seasons.map((season) => (
        <SeasonFiles key={season} show={show} season={season} files={show.files.filter((file) => file.season === season)} />
      ))}
    </Disclosure>
  );
}

/**
 * Where a correction stands: what stopped it, where its files are, and why its undo is closed.
 *
 * @param props.one The correction.
 * @returns The lines; none for one that is whole and can be undone.
 */
function CorrectionState({ one }: { one: EpisodeCorrection }): ReactElement {
  const line = factDetail();
  if (one.state === "under_way") return <span className={line}>{say("correcting")}</span>;
  return (
    <>
      {one.state === "stopped" ? <span className={line}>{say("stopped")}</span> : null}
      {one.state === "stopped" ? (
        <span className={line} data-part="off-catalogue/stays">
          {one.stays === null ? say("staysUnknown") : `${say("stays")} ${one.stays.join(", ")}`}
        </span>
      ) : null}
      {one.state === "stopped" && one.block === null ? <span className={line}>{say("stoppedNext")}</span> : null}
      {one.block === null ? null : (
        <span className={line}>{say(one.block === "replaced" ? "undoGone" : one.closable ? "undoBlocked" : "noUndo", { reason: correctionWords(one.block, one.takenBy) })}</span>
      )}
      {one.leaves.length === 0
        ? null : <span className={line} data-part="off-catalogue/leaves">{say("undoLeaves", { names: one.leaves.join(", ") })}</span>}
    </>
  );
}

/**
 * One correction made lately, with its undo or why there is none.
 *
 * @param props.one The correction.
 * @returns The row.
 */
function CorrectionRow({ one }: { one: EpisodeCorrection }): ReactElement {
  const client = useQueryClient();
  const held = useFlights().has(ANSWERING);
  return (
    <li className={factRow()} data-part="off-catalogue/correction">
      <div className={factRowBody()}>
        <span className={factName({ wraps: true })}>{one.after}</span>
        <span className={factDetail()}>{say("was", { title: one.title, name: one.before })}</span>
        <CorrectionState one={one} />
        <div className={factDetail()}>
          <div className={factActions()}>
            {one.state === "under_way" ? null : (
              <button type="button" className={ANSWER} disabled={held || one.block !== null} onClick={() => void undo(client, one)}>
                {say("undo")}
              </button>
            )}
            {one.closable ? (
              <button type="button" className={ANSWER} disabled={held} onClick={() => dismiss(client, one)}>{say("dismiss.act")}</button>
            ) : null}
            {one.ref === null ? null : <SheetLink title={one.title} of={one.ref} />}
          </div>
        </div>
      </div>
    </li>
  );
}

/**
 * The corrections made lately, the latest first.
 *
 * @param props.corrections The corrections: every one of the thirty days, each with its undo.
 * @returns The list, {@link DRAWN} at a time.
 */
function Corrections({ corrections }: { corrections: EpisodeCorrection[] }): ReactElement {
  const [drawn, setDrawn] = useState(DRAWN);
  return (
    <>
      <h2 className={sectionHeading()} data-part="heading">{say("lately")}</h2>
      <p className={factDetail()}>{say("latelyHint")}</p>
      <ol className={factList()}>{corrections.slice(0, drawn).map((one) => <CorrectionRow key={one.id} one={one} />)}</ol>
      {corrections.length > drawn ? (
        <button type="button" className={ANSWER} onClick={() => setDrawn(drawn + DRAWN)}>
          {say("moreCorrections", { count: corrections.length - drawn })}
        </button>
      ) : null}
    </>
  );
}

/**
 * One show with files somebody said are right, folded: each can be asked about again.
 *
 * @param props.show The show, with those files.
 * @returns The fold.
 */
function AcceptedShow({ show }: { show: OffCatalogueShow }): ReactElement {
  const client = useQueryClient();
  const held = useFlights().has(ANSWERING);
  const [drawn, setDrawn] = useState(DRAWN);
  const { files } = show;
  return (
    <Disclosure data-part="off-catalogue/accepted" summary={say("showLine", { title: show.title, count: files.length })}>
      <div className={showActs()} data-part="off-catalogue/show-acts">
        <SheetLink title={show.title} of={show.ref} />
        {files.length > 1 ? (
          <button type="button" className={ANSWER} disabled={held} onClick={() => takeBack(client, show, files)}>
            {say("takeBackShow", { count: files.length })}
          </button>
        ) : null}
      </div>
      <ol className={factList()}>
        {files.slice(0, drawn).map((file) => (
          <li key={file.id} className={factRow()}>
            <div className={factRowBody()}>
              <span className={factName({ wraps: true })}>{file.name}</span>
              <span className={factDetail()}>{episodesNamed(file)}</span>
              <div className={factDetail()}>
                <div className={factActions()}>
                  <button type="button" className={ANSWER} disabled={held} onClick={() => takeBack(client, show, [file])}>
                    {say("takeBack")}
                  </button>
                </div>
              </div>
            </div>
          </li>
        ))}
      </ol>
      {files.length > drawn ? (
        <button type="button" className={ANSWER} onClick={() => setDrawn(drawn + DRAWN)}>
          {say("more", { count: files.length - drawn })}
        </button>
      ) : null}
    </Disclosure>
  );
}

/**
 * One show with videos no episode holds, folded: each is said with where it is, and nothing is done to it here.
 *
 * @param props.show The show.
 * @param props.open Whether it is drawn open.
 * @returns The fold.
 */
function UnplacedFiles({ show, open }: { show: UnplacedShow; open: boolean }): ReactElement {
  const [drawn, setDrawn] = useState(DRAWN);
  const { files } = show;
  return (
    <Disclosure data-part="off-catalogue/unplaced" open={open} summary={say("showLine", { title: show.title, count: files.length })}>
      {show.ref === null ? null : <SheetLink title={show.title} of={show.ref} />}
      <ol className={factList()}>
        {files.slice(0, drawn).map((file) => (
          <li key={file.id} className={factRow()}>
            <div className={factRowBody()}>
              <span className={factName({ wraps: true })}>{file.name}</span>
              <span className={factValue()}>{sizeOf(file.sizeBytes)}</span>
              <span className={factDetail()}>{`${file.disk} · ${file.folder}`}</span>
            </div>
          </li>
        ))}
      </ol>
      {files.length > drawn ? (
        <button type="button" className={ANSWER} onClick={() => setDrawn(drawn + DRAWN)}>
          {say("more", { count: files.length - drawn })}
        </button>
      ) : null}
    </Disclosure>
  );
}

/**
 * The rubric's row among Maintenance's, with how many files wait.
 *
 * @param props.pane Whether the rubrics stand beside the one shown.
 * @param props.current Whether this is the one shown.
 * @returns The row.
 */
export function OffCatalogueRow({ pane, current }: { pane?: boolean; current?: boolean }): ReactElement {
  const { t } = useTranslation();
  const queue = useOffCatalogue().data;
  const waiting = queue === undefined
    ? undefined : [...queue.shows, ...queue.unplaced].reduce((sum, show) => sum + show.files.length, 0);
  const count = waiting === undefined ? "" : say("count", { count: waiting });
  return (
    <TopicRow pane={pane} current={current} title={say("title")} subtitle={say("explanation")} value={`${count}${t("screens.maintenance.arrow")}`}
      target={{ "data-maintopic": OFF_CATALOGUE }} />
  );
}

/**
 * The whole queue, under its rubric.
 *
 * @returns The shows, the corrections made lately, then what was said right.
 */
export function OffCatalogue(): ReactElement {
  const queue = useOffCatalogue();
  if (queue.data === undefined) {
    return queue.isError
      ? <SurfaceError subject={say("errorSubject")} failure={queue.error ?? undefined} />
      : <Skeletons count={3} shape="card" />;
  }
  const { shows, accepted, compared, uncompared, unplaced, corrections } = queue.data;
  return (
    <>
      <QueuedActs verbs={CORRECTION_ACTS} />
      {shows.length === 0 && unplaced.length === 0 ? <p className={factDetail()} data-part="off-catalogue/empty">{say(compared === 0 ? "nothingCompared" : "empty")}</p> : null}
      {uncompared === 0 ? null : <p className={factDetail()} data-part="off-catalogue/uncompared">{say("uncompared", { count: uncompared })}</p>}
      {shows.map((show) => <ShowFiles key={`${show.ref.provider}:${show.ref.providerId}`} show={show} open={shows.length === 1} />)}
      {unplaced.length === 0 ? null : (
        <>
          <h2 className={sectionHeading()} data-part="heading">{say("unplacedTitle")}</h2>
          <p className={factDetail()}>{say("unplacedHint")}</p>
          {unplaced.map((show) => <UnplacedFiles key={show.files[0]?.id} show={show} open={unplaced.length === 1} />)}
        </>
      )}
      {corrections.length === 0 ? null : <Corrections corrections={corrections} />}
      {accepted.length === 0 ? null : (
        <>
          <h2 className={sectionHeading()} data-part="heading">{say("acceptedTitle")}</h2>
          <p className={factDetail()}>{say("acceptedHint")}</p>
          {accepted.map((show) => <AcceptedShow key={`${show.ref.provider}:${show.ref.providerId}`} show={show} />)}
        </>
      )}
    </>
  );
}
