// The episodes the provider's catalogue does not know, as the server serves and answers them.
//
// THE SEED HOLDS NONE: a dial (`setOffCatalogue`) gives the queue its shows. A correction names the files as the engine
// does, refuses a number the catalogue lacks, and is undone; an accepted file leaves the queue and comes back when that
// is taken back.
import { GET, POST, field, route } from "./shared";
import INCOMPLETE_SHOWS from "../seeds/incomplete-shows.json";
import { mockState } from "../state";
import { queueAct } from "./queued-acts";
import { refused, type MockRequest, type MockRoute } from "../router";
import { pageNow } from "../../lib/clock";
import type { Schemas } from "../../lib/contract-schemas";

type Show = Schemas["OffCatalogueShow"];
type File = Schemas["OffCatalogueFile"];
type Preview = Schemas["EpisodeCorrectionPreview"];
type Named = Pick<Schemas["OffCatalogueEpisode"], "ref" | "season" | "episode" | "lastEpisode">;
type Shown = Schemas["OffCatalogueEpisode"];

/** What tells an episode of the queue, whatever its file. */
const keyOf = ({ ref, season, episode, lastEpisode }: Named) =>
  [ref.provider, ref.providerId, season, episode, lastEpisode].join(":");

/** What tells a file shown from another under the same numbers. */
const shownAs = (one: Shown) => [keyOf(one), one.name, one.sizeBytes].join(":");

/** Two digits, as a file name writes a number. */
const two = (value: number) => String(value).padStart(2, "0");

/** The files nobody answered, by show; a show with none left is not served. */
function waiting(): Show[] {
  const { shows, accepted, corrected } = mockState().offCatalogue;
  const waits = (show: Show, file: File) =>
    !accepted.includes(keyOf({ ref: show.ref, ...file })) && !corrected.some((one) => one.file === file.id);
  return shows.map((show) => ({ ...show, files: show.files.filter((file) => waits(show, file)) }))
    .filter((show) => show.files.length > 0);
}

/** The files said right that are still what the catalogue does not know, by show. */
function saidRight(): Show[] {
  const { shows, accepted } = mockState().offCatalogue;
  return shows.map((show) => ({ ...show, files: show.files.filter((file) => accepted.includes(keyOf({ ref: show.ref, ...file }))) }))
    .filter((show) => show.files.length > 0);
}

/** The file a request names, with its show. */
function named(request: MockRequest): { show: Show; file: File } | null {
  const id = Number(request.parameters.fileId);
  for (const show of waiting()) {
    const file = show.files.find((one) => one.id === id);
    if (file !== undefined) return { show, file };
  }
  return null;
}

/** The refusal of a file that waits no more. */
const gone = () => refused(404, "no such file waits", "library.file_not_waiting");

/** The refusal of a correction undone or closed on another page. */
const over = () => refused(404, "no such correction stands", "library.correction_gone");

/**
 * What renaming a file as another episode of its show does.
 *
 * @param file The file.
 * @param show Its show.
 * @param season The season.
 * @param episode The first episode.
 * @param lastEpisode The last one.
 * @returns The preview.
 */
function previewed(file: File, show: Show, season: number, episode: number, lastEpisode: number): Preview {
  const known = show.seasons.find((one) => one.season === season);
  const empty = { title: show.title, episodes: [null], folder: "", renames: [], left: [], rewritesNfo: false, seen: "", takenBy: null, replacesNfo: null, holds: [], copiesTo: null, newFolder: null, newFolderDisk: null };
  if (known === undefined || episode < 1 || lastEpisode > known.last) return { ...empty, block: "unknown_episode" };
  const span = lastEpisode > episode ? `-E${two(lastEpisode)}` : "";
  const title = file.nearby.find((one) => one.season === season && one.episode === episode)?.title ?? `Episode ${episode}`;
  const stem = `S${two(season)}E${two(episode)}${span} - ${title}`;
  const dot = file.name.lastIndexOf(".");
  const old = file.name.slice(0, dot);
  const tails = [file.name.slice(dot), ".fr.srt", ".nfo", "-thumb.jpg"];
  return {
    title: show.title, episodes: [title], folder: `${file.folder.split("/").slice(0, -1).join("/")}/Saison ${two(season)}`,
    renames: tails.map((tail) => ({ before: `${old}${tail}`, after: `${stem}${tail}` })),
    left: [], rewritesNfo: true, block: null, takenBy: null, replacesNfo: null, holds: [], copiesTo: null, newFolder: null, newFolderDisk: null, seen: `${file.id}:${season}:${episode}:${lastEpisode}`,
  };
}

/** Keeps a correction: its file leaves the queue. */
function keep(show: Show, file: File, preview: Preview): number {
  const state = mockState().offCatalogue;
  const id = Math.max(0, ...state.corrected.map((one) => one.view.id)) + 1;
  state.corrected.push({
    file: file.id,
    view: {
      id, seen: `${id}:${file.id}`, title: show.title, before: file.name, after: preview.renames[0].after,
      at: pageNow().getTime() / 1000, state: "corrected", block: null, closable: false,
      formerNfo: true, stays: [], leaves: [], takenBy: null, ref: show.ref,
    },
  });
  return id;
}

/** Whether a run holds the folder. */
const held = () => mockState().pipelineSince !== null;

const DONE = { status: "done", act: null } as const;
const QUEUED = { status: "queued", correction: null, title: null, name: null, files: 0, leaves: [] } as const;

/**
 * Renames a file, at once or once the run that holds it ends.
 *
 * @param request The request.
 * @returns The layer's answer.
 */
function correct(request: MockRequest): unknown {
  const found = named(request);
  if (found === null) return gone();
  const { show, file } = found;
  const number = (key: string) => Number(field(request.body, key));
  const preview = previewed(file, show, number("season"), number("episode"), number("lastEpisode"));
  if (preview.block !== null)
    return refused(409, "the file cannot be renamed so", "library.correction_refused", { reason: preview.block });
  if (preview.seen !== field(request.body, "seen")) return refused(409, "the file changed", "library.folders_changed");
  if (held())
    return {
      ...QUEUED,
      act: queueAct({
        verb: "correct_episode", title: show.title, subject: `${file.id}:${preview.seen}`, waitReason: "behind_run", held,
        run: () => {
          keep(show, file, preview);
          return {};
        },
      }),
    };
  const correction = keep(show, file, preview);
  return { ...DONE, correction, title: preview.title, name: preview.renames[0].after, files: preview.renames.length, leaves: [] };
}

/** Every route of the queue. */
export function offCatalogueRoutes(): MockRoute[] {
  return [
    route("readOffCatalogue", GET, "/library/off-catalogue", () => ({
      shows: waiting(), accepted: saidRight(), compared: INCOMPLETE_SHOWS.length, uncompared: 0, unplaced: mockState().offCatalogue.unplaced,
      corrections: mockState().offCatalogue.corrected.map((one) => one.view).reverse(),
    })),
    route("acceptOffCatalogue", POST, "/library/off-catalogue/accept", (request) => {
      const state = mockState().offCatalogue;
      const right = field(request.body, "accepted") === true;
      const asked = (field(request.body, "episodes") ?? []) as Shown[];
      const keys = [...new Set(asked.map(keyOf))];
      const there = (right ? waiting() : saidRight()).flatMap((show) => show.files.map((file) => ({ ref: show.ref, ...file })))
        .filter((one) => keys.includes(keyOf(one))).map(shownAs);
      if (asked.length === 0 || there.sort().join() !== asked.map(shownAs).sort().join())
        return refused(409, "the list changed", "library.folders_changed");
      state.accepted = right ? [...state.accepted, ...keys] : state.accepted.filter((one) => !keys.includes(one));
      return { episodes: asked.length };
    }),
    route("previewEpisodeCorrection", GET, "/library/off-catalogue/{fileId}/correction", (request) => {
      const found = named(request);
      if (found === null) return gone();
      const number = (key: string) => Number(request.query.get(key));
      return previewed(found.file, found.show, number("season"), number("episode"), number("lastEpisode"));
    }),
    route("correctEpisode", POST, "/library/off-catalogue/{fileId}/correct", correct),
    route("undoEpisodeCorrection", POST, "/library/off-catalogue/corrections/{correctionId}/undo", (request) => {
      const state = mockState().offCatalogue;
      const one = state.corrected.find((held_) => held_.view.id === Number(request.parameters.correctionId));
      if (one === undefined) return over();
      if (one.view.seen !== field(request.body, "seen")) return refused(409, "another correction", "library.folders_changed");
      state.corrected = state.corrected.filter((other) => other !== one);
      return { ...DONE, correction: one.view.id, title: one.view.title, name: one.view.before, files: 4, leaves: one.view.leaves };
    }),
    route("dismissEpisodeCorrection", POST, "/library/off-catalogue/corrections/{correctionId}/dismiss", (request) => {
      const state = mockState().offCatalogue;
      const one = state.corrected.find((held_) => held_.view.id === Number(request.parameters.correctionId));
      if (one === undefined) return over();
      if (one.view.seen !== field(request.body, "seen")) return refused(409, "another correction", "library.folders_changed");
      if (!one.view.closable) return refused(409, "it can be undone", "library.folders_changed");
      state.corrected = state.corrected.filter((other) => other !== one);
      return { ...DONE, correction: one.view.id };
    }),
  ];
}
