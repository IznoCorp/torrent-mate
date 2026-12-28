// « C'est un autre épisode » — what the file is said to be, and every new name before anything is renamed.
//
// THE FORM OFFERS ONLY WHAT THE CATALOGUE HOLDS: the seasons are its own, the specials among them. The names are read
// from the server at each change, never composed here: what is shown is what is done.
import { useEffect, useState, type ReactElement } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useFlights } from "../../lib/acts-in-flight";
import { failureWords } from "../../lib/refusal";
import { actionButton, factDetail, fieldError, fieldHint, formControl, formField, creationForm } from "../../ui/variants";
import {
  ANSWERING, correct, say, seasonNamed, useCorrectionPreview, useCorrectionShows, type CorrectionPreview, type CorrectionShow,
  type OffCatalogueFile, type OffCatalogueShow, type Target,
} from "./off-catalogue-acts";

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
 * @param other The other show, if one is chosen.
 * @returns The target; null while a number is missing.
 */
export function targetOf(season: string, typed: string, file: OffCatalogueFile, other: CorrectionShow | null): Target | null {
  if (season === "" || !/^\d{1,4}$/.test(typed.trim())) return null;
  const episode = Number(typed);
  return { season: Number(season), episode, lastEpisode: episode + file.lastEpisode - file.episode, ref: other?.ref ?? null };
}

/**
 * What the correction would do, or why it cannot be done.
 *
 * @param props.preview The server's answer.
 * @returns The lines.
 */
export function PreviewLines({ preview }: { preview: CorrectionPreview }): ReactElement {
  if (preview.block !== null) return <p className={fieldError()} role="alert">{say(`block.${preview.block}`)}</p>;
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
      {preview.folderDoubt === null
        ? null : <p className="mt-3" data-part="off-catalogue/doubt">{say(`doubt.${preview.folderDoubt}`, { title: preview.folderNfoTitle ?? "" })}</p>}
      {preview.rewritesNfo ? <p className="mt-3">{say("rewritesNfo")}</p> : null}
      <p className="mt-3">{say("watched")}</p>
    </div>
  );
}

/**
 * The choice of another show: what is typed, and the shows of the library whose title holds it.
 *
 * @param props.file The file.
 * @param props.onChoose What a choice does.
 * @returns The field.
 */
function OtherShow({ file, onChoose }: { file: OffCatalogueFile; onChoose: (show: CorrectionShow) => void }): ReactElement {
  const [typed, setTyped] = useState("");
  const query = useSettled(typed.trim());
  const found = useCorrectionShows(file.id, query);
  return (
    <div className={formField()}>
      <label htmlFor={`off-show-${file.id}`}>{say("form.otherShow")}</label>
      <input id={`off-show-${file.id}`} className={formControl()} type="search" autoComplete="off" value={typed}
        onChange={(event) => setTyped(event.currentTarget.value)} />
      <p className={fieldHint()}>{say("form.otherShowHint", { disk: file.disk })}</p>
      {found.isError ? <p className={fieldError()} role="alert">{failureWords(found.error) ?? say("unread")}</p> : null}
      {query !== "" && found.data?.length === 0 ? <p className={fieldHint()}>{say("form.noShow")}</p> : null}
      {(found.data ?? []).map((show) => (
        <button key={`${show.ref.provider}:${show.ref.providerId}`} type="button"
          className={actionButton({ kind: "panelAction", tone: "plain" })} onClick={() => onChoose(show)}>
          {show.year === null ? show.title : `${show.title} (${show.year})`}
        </button>
      ))}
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
  const [other, setOther] = useState<CorrectionShow | null>(null);
  const [elsewhere, setElsewhere] = useState(false);
  const [season, setSeason] = useState(show.seasons.some((one) => one.season === file.season) ? String(file.season) : "");
  const [typed, setTyped] = useState("");
  const held = useFlights().has(ANSWERING);
  const settled = useSettled(typed);
  const target = elsewhere && other === null ? null : targetOf(season, settled, file, other);
  const { data: preview, error, isFetching } = useCorrectionPreview(file.id, target);
  // WHAT IS SHOWN IS OF WHAT IS TYPED: a preview a key behind the field never opens the act.
  const ready = target !== null && settled === typed && !isFetching && preview !== undefined && preview.block === null;
  const seasons = (other ?? show).seasons;
  return (
    <form className={creationForm()} data-part="off-catalogue/form" noValidate onSubmit={(event) => {
      event.preventDefault();
      if (ready && !held) void correct(client, show, file, target, preview.seen);
    }}>
      {elsewhere ? (
        other === null ? <OtherShow file={file} onChoose={(chosen) => {
          setOther(chosen);
          setSeason("");
        }} /> : <p className={factDetail()}>{say("form.chosen", { title: other.title })}</p>
      ) : null}
      {elsewhere && other === null ? null : (
        <>
          <div className={formField()}>
            <label htmlFor={`off-season-${file.id}`}>{say("form.season")}</label>
            <select id={`off-season-${file.id}`} className={formControl()} value={season}
              onChange={(event) => setSeason(event.currentTarget.value)}>
              <option value="">{say("form.choose")}</option>
              {seasons.map((one) => (
                <option key={one.season} value={one.season}>
                  {say("form.seasonOption", { season: seasonNamed(one.season), last: one.last })}
                </option>
              ))}
            </select>
          </div>
          <div className={formField()}>
            <label htmlFor={`off-episode-${file.id}`}>{say(file.lastEpisode > file.episode ? "form.firstEpisode" : "form.episode")}</label>
            <input id={`off-episode-${file.id}`} className={formControl()} inputMode="numeric" autoComplete="off" value={typed}
              onChange={(event) => setTyped(event.currentTarget.value)} />
            {file.lastEpisode > file.episode
              ? <p className={fieldHint()}>{say("form.several", { count: file.lastEpisode - file.episode + 1 })}</p> : null}
          </div>
        </>
      )}
      {target !== null && isFetching ? <p className={fieldHint()} aria-live="polite">{say("reading")}</p> : null}
      {error !== null && !isFetching ? <p className={fieldError()} role="alert">{failureWords(error) ?? say("unread")}</p> : null}
      {target !== null && preview !== undefined && !isFetching ? <PreviewLines preview={preview} /> : null}
      <button type="submit" className={actionButton({ kind: "cardFoot", tone: "solid" })} disabled={!ready || held}>
        {say("form.act")}
      </button>
      <button type="button" className={actionButton({ kind: "panelAction", tone: "plain" })} onClick={() => {
        setElsewhere(!elsewhere);
        setOther(null);
        setSeason("");
      }}>
        {say(elsewhere ? "form.sameShow" : "form.another")}
      </button>
    </form>
  );
}
