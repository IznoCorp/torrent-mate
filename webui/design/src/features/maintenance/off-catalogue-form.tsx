// « C'est un autre épisode » — what the file is said to be, and every new name before anything is renamed.
//
// THE SHOW FIRST: its own, or another, held by the library or found at the providers (its folder is then made). The seasons offered are that
// show's, the specials among them. The names are read
// from the server at each change, never composed here: what is shown is what is done.
import { useEffect, useState, type ReactElement } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useRights } from "../../lib/account";
import { useFlights } from "../../lib/acts-in-flight";
import { correctionWords, failureWords } from "../../lib/refusal";
import { actionButton, factDetail, fieldError, fieldHint, formControl, formField, creationForm } from "../../ui/variants";
import {
  ANSWERING, correct, say, seasonNamed, useCorrectionPreview, useOtherSeasons, useOtherShows, type CorrectionPreview,
  type OffCatalogueFile, type OffCatalogueShow, type OtherShow, type Target,
} from "./off-catalogue-acts";

/** What tells one show of the list from another. */
const keyOf = (one: OtherShow): string => `${one.ref.provider}:${one.ref.providerId}`;

/** How long after the last key what is typed is asked, in milliseconds. */
const SETTLES = 350;

/**
 * A value once it has stopped changing.
 *
 * @param value The value.
 * @returns It, {@link SETTLES} after its last change.
 */
function useSettled(value: string): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), SETTLES);
    return () => window.clearTimeout(timer);
  }, [value]);
  return settled;
}

/**
 * What the form says the file is, once it is whole.
 *
 * @param season The season chosen.
 * @param typed The first episode typed.
 * @param file The file, whose count of episodes is kept.
 * @returns The target; null while a number is missing.
 */
export function targetOf(season: string, typed: string, file: OffCatalogueFile): Target | null {
  if (season === "" || !/^\d{1,4}$/.test(typed.trim())) return null;
  const episode = Number(typed);
  return { season: Number(season), episode, lastEpisode: episode + file.lastEpisode - file.episode };
}

/**
 * Whether the new names are being read, from the last key typed.
 *
 * THE WAIT BEFORE THE READ COUNTS: « Renommer » is closed through it too, and a tap on it met no word saying why.
 *
 * @param target What the form says as it is typed; null while a number is missing.
 * @param settled Whether the typing has stopped.
 * @param fetching Whether the server is being asked.
 * @returns True while a preview is on its way.
 */
export function isReading(target: Target | null, settled: boolean, fetching: boolean): boolean {
  return target !== null && (!settled || fetching);
}

/**
 * Whether the show chosen lists no season to offer. A re-read that fails leaves the seasons read before: they are
 * still offered, and nothing is said.
 *
 * @param read The reading of its seasons.
 * @returns True once it was read, or refused, and holds none.
 */
export function listsNoSeason(read: { isFetching: boolean; isError: boolean; data?: { seasons: readonly unknown[] } }): boolean {
  if (read.isFetching) return false;
  return read.data === undefined ? read.isError : read.data.seasons.length === 0;
}

/**
 * What the correction would do, or why it cannot be done.
 *
 * @param props.preview The server's answer.
 * @returns The lines.
 */
export function PreviewLines({ preview }: { preview: CorrectionPreview }): ReactElement {
  if (preview.block !== null) return (
    <div data-part="off-catalogue/blocked">
      <p className={fieldError()} role="alert">{correctionWords(preview.block, preview.takenBy)}</p>
      {preview.holds.length > 0 ? <p className={fieldHint()}>{say("holds", { names: preview.holds.join(", ") })}</p> : null}
    </div>
  );
  const named = preview.episodes.filter((one) => one !== null).join(", ");
  return (
    <div className={factDetail()} data-part="off-catalogue/preview" aria-live="polite">
      <p>{say("goesTo", { title: preview.title, episodes: named, folder: preview.folder })}</p>
      <ul className="list-none m-0 mt-3 p-0 flex flex-col gap-3">
        {preview.renames.map((one) => (
          <li key={one.before}>
            <span className="block">{one.before}</span>
            <span className="block text-foreground font-semibold">{`→ ${one.after}`}</span>
          </li>
        ))}
      </ul>
      {preview.left.length > 0
        ? <p className="mt-3">{say("left", { count: preview.left.length, names: preview.left.join(", ") })}</p> : null}
      {preview.newFolder === null ? null
        : <p className="mt-3">{say("newFolder", { folder: preview.newFolder, disk: preview.newFolderDisk ?? "" })}</p>}
      {preview.copiesTo === null ? null : <p className="mt-3">{say("copies", { disk: preview.copiesTo })}</p>}
      {preview.rewritesNfo ? <p className="mt-3">{say("rewritesNfo")}</p> : null}
      {preview.replacesNfo === null ? null : <p className="mt-3">{say("replacesNfo", { name: preview.replacesNfo })}</p>}
      <p className="mt-3">{say("watched")}</p>
    </div>
  );
}

/**
 * The form under a file.
 *
 * @param props.show The show it is filed under.
 * @param props.file The file.
 * @returns The form.
 */
export function CorrectionForm({ show, file }: { show: OffCatalogueShow; file: OffCatalogueFile }): ReactElement {
  const client = useQueryClient();
  const [season, setSeason] = useState(show.seasons.some((one) => one.season === file.season) ? String(file.season) : "");
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  const [other, setOther] = useState<OtherShow | null>(null);
  const found = useOtherShows(useSettled(search), show.ref, useRights().holds("acquisition.request"));
  const seasons = useOtherSeasons(other);
  const offered = other === null
    ? show.seasons.map((one) => ({ season: one.season, name: say("form.seasonOption", { season: seasonNamed(one.season), last: one.last }) }))
    : (seasons.data?.seasons ?? []).map((one) => ({ season: one.number, name: seasonNamed(one.number) }));
  const shows = [...(other === null || found?.some((one) => keyOf(one) === keyOf(other)) ? [] : [other]), ...(found ?? [])];
  const held = useFlights().has(ANSWERING);
  const settled = useSettled(typed);
  const to = other === null ? {} : { to: other.ref };
  const whole = targetOf(season, settled, file);
  const target = whole === null ? null : { ...whole, ...to };
  const { data: preview, error, isFetching } = useCorrectionPreview(file.id, target);
  // WHAT IS SHOWN IS OF WHAT IS TYPED: a preview a key behind the field never opens the act.
  const reading = isReading(targetOf(season, typed, file), settled === typed, isFetching);
  const ready = target !== null && settled === typed && !isFetching && preview !== undefined && preview.block === null;
  return (
    <form className={creationForm()} data-part="off-catalogue/form" data-unsent={typed === "" ? undefined : ""} noValidate onSubmit={(event) => {
      event.preventDefault();
      if (ready && !held) void correct(client, show, file, target, preview.seen);
    }}>
      <div className={formField()}>
        <label htmlFor={`off-search-${file.id}`}>{say("form.search")}</label>
        <input id={`off-search-${file.id}`} className={formControl()} type="search" autoComplete="off" value={search}
          onChange={(event) => setSearch(event.currentTarget.value)} />
        {found?.length === 0 ? <p className={fieldHint()}>{say("form.searchNone")}</p> : null}
      </div>
      <div className={formField()}>
        <label htmlFor={`off-show-${file.id}`}>{say("form.show")}</label>
        <select id={`off-show-${file.id}`} className={formControl()} value={other === null ? "" : keyOf(other)}
          onChange={(event) => {
            setOther(shows.find((one) => keyOf(one) === event.currentTarget.value) ?? null);
            setSeason("");
          }}>
          <option value="">{say("form.showSame", { title: show.title })}</option>
          {shows.map((one) => <option key={keyOf(one)} value={keyOf(one)}>{one.title}</option>)}
        </select>
      </div>
      <div className={formField()}>
        <label htmlFor={`off-season-${file.id}`}>{say("form.season")}</label>
        <select id={`off-season-${file.id}`} className={formControl()} value={season}
          onChange={(event) => setSeason(event.currentTarget.value)}>
          <option value="">{say("form.choose")}</option>
          {offered.map((one) => <option key={one.season} value={one.season}>{one.name}</option>)}
        </select>
        {other !== null && listsNoSeason(seasons)
          ? <p className={fieldHint()} role="status">{say("form.seasonsNone")}</p> : null}
      </div>
      <div className={formField()}>
        <label htmlFor={`off-episode-${file.id}`}>{say(file.lastEpisode > file.episode ? "form.firstEpisode" : "form.episode")}</label>
        <input id={`off-episode-${file.id}`} className={formControl()} inputMode="numeric" autoComplete="off" value={typed}
          onChange={(event) => setTyped(event.currentTarget.value)} />
        {file.lastEpisode > file.episode
          ? <p className={fieldHint()}>{say("form.several", { count: file.lastEpisode - file.episode + 1 })}</p> : null}
      </div>
      {reading ? <p className={fieldHint()} aria-live="polite">{say("reading")}</p> : null}
      {error !== null && !isFetching ? <p className={fieldError()} role="alert">{failureWords(error) ?? say("unread")}</p> : null}
      {target !== null && preview !== undefined && !isFetching ? <PreviewLines preview={preview} /> : null}
      <button type="submit" className={actionButton({ kind: "cardFoot", tone: "solid" })} disabled={!ready || held}>
        {say("form.act")}
      </button>
    </form>
  );
}
