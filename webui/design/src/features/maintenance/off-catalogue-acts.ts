// The episodes the provider's catalogue does not know: the read, « it is right », and the way back.
//
// NOTHING IS JUDGED (B-475): a file whose number the catalogue lacks is right, or misnumbered, and only a person can
// tell. « C'est juste » takes it out of the queue for good and touches no file. « C'est un autre épisode » renames the
// file and its companions, within its show or into another the library holds, after every new name was shown.
//
// WHAT WAS SHOWN IS WHAT IS DONE: every file is sent as the list gave it, a correction gives back the state its
// preview read (`seen`), an undo or a closing the one its line bore, and a file that changed since is refused by the server.
import i18next from "i18next";
import { useQuery, type QueryClient } from "@tanstack/react-query";
import { takeAct } from "../../lib/act-taken";
import { flightOf, fly, watchFlights } from "../../lib/acts-in-flight";
import type { Schemas } from "../../lib/contract-schemas";
import { sayQueued } from "../../lib/queued-acts";
import { HELD, read, send } from "../../lib/query-client";
import { mediaRefOf } from "../../lib/membership";
import type { Rights } from "../../lib/rights";
import { seasonsQuery } from "../../lib/season-rows";
import { dialog, toast } from "../../lib/shell-doors";
import { isDeletionRefused, neverHeldWords } from "../../lib/unsent-words";
import { LIBRARY_ITEMS_KEY } from "../../lib/query-keys";

export type OffCatalogueShow = Schemas["OffCatalogueShow"];
export type OffCatalogueFile = Schemas["OffCatalogueFile"];
export type EpisodeCorrection = Schemas["EpisodeCorrection"];
export type CorrectionPreview = Schemas["EpisodeCorrectionPreview"];
export type UnplacedShow = Schemas["UnplacedShow"];

/** The queue as the server answers it. */
type Queue = {
  shows: OffCatalogueShow[]; accepted: OffCatalogueShow[]; compared: number; uncompared: number; unplaced: UnplacedShow[]; corrections: EpisodeCorrection[];
};

/** Another show of the library a file may be said to belong to. */
export type OtherShow = { ref: Schemas["MediaRef"]; title: string };

/** What a person says a file is: its episode, and its show when it is another. */
export type Target = { season: number; episode: number; lastEpisode: number; to?: Schemas["MediaRef"] };

const ADDRESS = "/api/v1/library/off-catalogue";

/** The queue, as a definition its page and its row share. */
export const offCatalogueQuery = {
  queryKey: [ADDRESS],
  queryFn: async () => read<Queue>(ADDRESS),
};

/** The queue, for a surface. */
export function useOffCatalogue() {
  return useQuery(offCatalogueQuery);
}

/** Whether the account may read and answer the queue. */
export function mayAnswer(rights: Rights): boolean {
  return rights.holds("library.rescrape");
}

/** Where the preview of a file's correction is read. */
const previewOf = (file: number): string => `${ADDRESS}/${file}/correction`;

/**
 * What a correction would rename, read again each time what is said changes.
 *
 * @param file The file.
 * @param target What it is said to be; null while the form is not whole.
 */
export function useCorrectionPreview(file: number, target: Target | null) {
  const asked = new URLSearchParams(target === null ? {} : {
    season: String(target.season), episode: String(target.episode), lastEpisode: String(target.lastEpisode),
    ...(target.to === undefined ? {} : { toProvider: target.to.provider, toProviderId: target.to.providerId }),
  });
  const address = previewOf(file);
  return useQuery({
    queryKey: [address, asked.toString()],
    queryFn: async () => read<CorrectionPreview>(address, asked),
    enabled: target !== null,
    // THE DISK AND THE CLIENT ARE READ BY IT: an answer of a minute ago is no answer.
    gcTime: 0,
    retry: false,
  });
}

/**
 * The shows whose title answers what is typed: the library's own search, then the providers' for one it does not hold.
 *
 * @param typed What is typed; under two letters nothing is asked.
 * @param own The show the file is filed under, left out.
 * @param mayAsk Whether the account may search the providers: one that may not is offered the library's shows alone.
 * @returns The shows, the library's first; undefined until the library has answered.
 */
export function useOtherShows(typed: string, own: Schemas["MediaRef"], mayAsk: boolean): OtherShow[] | undefined {
  const query = typed.trim();
  const offered = (ids: Schemas["ProviderIds"] | null, kind: string): Schemas["MediaRef"] | null => {
    const ref = kind === "show" && ids !== null ? mediaRefOf(ids, "show") : null;
    return ref === null || (ref.provider === own.provider && ref.providerId === own.providerId) ? null : ref;
  };
  const named = (title: string, year: number | null) => (year === null ? title : `${title} (${year})`);
  const library = useQuery({
    queryKey: [...LIBRARY_ITEMS_KEY, "other-show", query],
    queryFn: async () => (await read<{ items: Schemas["LibraryItem"][] }>("/api/v1/library/items", new URLSearchParams({ query }))).items,
    enabled: query.length >= 2,
  });
  const providers = useQuery({
    queryKey: ["/api/v1/acquisition/search", "other-show", query],
    queryFn: async () => (await read<Schemas["SearchResults"]>("/api/v1/acquisition/search", new URLSearchParams({ query, kind: "show" }))).results,
    enabled: mayAsk && query.length >= 2,
    retry: false,
  });
  if (library.data === undefined) return undefined;
  const held = library.data.flatMap((one) => {
    const ref = offered(one.ids, one.kind);
    return ref === null ? [] : [{ ref, title: named(one.title, one.year) }];
  });
  const others = (providers.data ?? []).flatMap((one) => {
    const ref = one.owned ? null : offered(one.ids, one.kind);
    return ref === null ? [] : [{ ref, title: say("form.notHeld", { title: named(one.title, one.year) }) }];
  });
  return [...held, ...others];
}

/**
 * The seasons of the other show, as its sheet reads them.
 *
 * @param other The show chosen; null for the file's own.
 */
export function useOtherSeasons(other: OtherShow | null) {
  const asked = seasonsQuery(other?.ref.provider ?? "", other?.ref.providerId ?? "", "show");
  return useQuery({ ...asked, enabled: other !== null });
}

/** Every act of this subject under one name: while one is out, no other leaves. */
export const ANSWERING = "off-catalogue";

/**
 * One sentence of this subject.
 *
 * @param key Its key.
 * @param options What it names.
 * @returns The sentence.
 */
export function say(key: string, options?: Record<string, string | number>): string {
  return i18next.t(`screens.maintenance.offCatalogue.${key}`, options);
}

/**
 * How a season is named.
 *
 * @param season Its number.
 * @returns « Saison 2 », or the specials.
 */
export function seasonNamed(season: number): string {
  return season === 0 ? say("specials") : say("season", { number: season });
}

/**
 * How a file's episodes are named.
 *
 * @param file The file.
 * @returns « Saison 1, épisode 12 », or « épisodes 12 à 13 ».
 */
export function episodesNamed(file: Pick<OffCatalogueFile, "season" | "episode" | "lastEpisode">): string {
  const { season, episode, lastEpisode } = file;
  return lastEpisode > episode
    ? say("episodesOf", { season: seasonNamed(season), first: episode, last: lastEpisode })
    : say("episodeOf", { season: seasonNamed(season), number: episode });
}

/**
 * Says why an answer was not taken, or that its outcome is not known.
 *
 * NO ANSWER IS NOT « NOT DONE »: the files may be renamed already when the network gives up, and a breakdown may come
 * after the first of them. Only a refusal says that nothing changed.
 *
 * @param failure What `send()` threw.
 */
function sayFailed(failure: unknown): void {
  const refused = isDeletionRefused(failure);
  toast?.show({ message: refused ? neverHeldWords(failure, "screens.maintenance.offCatalogue.refused") : say("unknown") });
}

/** Reads again what an answer moves. */
async function readAgain(client: QueryClient): Promise<void> {
  const moved = [
    ADDRESS, "/api/v1/library/incomplete", "/api/v1/acquisition/followed", "/api/v1/media", "/api/v1/media/seasons", "/api/v1/maintenance/destructive-log",
  ];
  await client.invalidateQueries({ predicate: ({ queryKey }) => moved.includes(String(queryKey[0])) });
}

/**
 * Every file of a show under the numbers some of them bear.
 *
 * AN ANSWER IS KEPT BY THE NUMBERS: two files of one episode are answered together, and the server refuses an answer
 * that names one of them only.
 *
 * @param show The show.
 * @param files The files answered.
 * @returns Them, and those of the same numbers.
 */
function ofTheirNumbers(show: OffCatalogueShow, files: readonly OffCatalogueFile[]): OffCatalogueFile[] {
  const key = (one: OffCatalogueFile) => `${one.season}:${one.episode}:${one.lastEpisode}`;
  const keys = new Set(files.map(key));
  return show.files.filter((one) => keys.has(key(one)));
}

/**
 * Says files are right as they are, or takes that back.
 *
 * @param client The cache.
 * @param show Their show.
 * @param files The files.
 * @param accepted Whether they are right.
 */
async function answerRight(
  client: QueryClient, show: OffCatalogueShow, files: readonly OffCatalogueFile[], accepted: boolean,
): Promise<void> {
  const end = takeAct(ANSWERING, say(accepted ? "accepting" : "takingBack"));
  if (end === null) return;
  const episodes = ofTheirNumbers(show, files).map(({ season, episode, lastEpisode, name, sizeBytes }) => (
    { ref: show.ref, season, episode, lastEpisode, name, sizeBytes }
  ));
  try {
    const answer = await send<{ episodes: number }>("POST", `${ADDRESS}/accept`, { episodes, accepted });
    if (answer === HELD || answer === undefined) return;
    if (!accepted) toast?.show({ message: say("takenBack", { count: answer.episodes }) });
    else
      toast?.show({
        message: say("accepted", { count: answer.episodes, title: show.title }),
        undo: () => void undoAnswer(client, show, files),
      });
  } catch (failure) {
    sayFailed(failure);
  } finally {
    await readAgain(client);
    end();
  }
}

/**
 * Takes back that files are right: the queue asks about them again.
 *
 * @param client The cache.
 * @param show Their show.
 * @param files The files.
 */
export function takeBack(client: QueryClient, show: OffCatalogueShow, files: readonly OffCatalogueFile[]): void {
  void fly(ANSWERING, "undo", () => answerRight(client, show, files, false));
}

/**
 * Takes an answer back from its own message, whenever that is tapped.
 *
 * THE MESSAGE COMES BEFORE THE ACT ENDS: the answer still holds the subject while the list is read again, or another
 * answer does by then. The tap is said taken at once, and leaves when the way is free: a message's undo is tapped once.
 *
 * @param client The cache.
 * @param show Their show.
 * @param files The files.
 */
async function undoAnswer(client: QueryClient, show: OffCatalogueShow, files: readonly OffCatalogueFile[]): Promise<void> {
  if (flightOf(ANSWERING) !== undefined) toast?.show({ message: say("takingBack"), standing: true });
  while (flightOf(ANSWERING) !== undefined) {
    await new Promise<void>((resolve) => {
      const stop = watchFlights(() => {
        if (flightOf(ANSWERING) !== undefined) return;
        stop();
        resolve();
      });
    });
  }
  takeBack(client, show, files);
}

/**
 * « C'est juste »: at once for one file, after a confirmation that counts them for several.
 *
 * @param client The cache.
 * @param show The show.
 * @param answered The files.
 * @param where What the confirmation names: a season, or the whole show.
 */
export function accept(client: QueryClient, show: OffCatalogueShow, answered: readonly OffCatalogueFile[], where: string): void {
  const files = ofTheirNumbers(show, answered);
  const go = () => void fly(ANSWERING, where, () => answerRight(client, show, files, true));
  if (files.length === 1) return go();
  dialog?.open({
    heading: say("confirm.heading", { count: files.length }),
    body: [
      { type: "paragraph", runs: [{ text: say("confirm.where", { where }), strong: true }] },
      { type: "paragraph", runs: [{ text: say("confirm.effect") }] },
    ],
    actions: [
      { text: say("confirm.act"), tone: "primary", run: go },
      { text: say("confirm.cancel"), tone: "ghost", dismiss: true },
    ],
  });
}

/** What the server answers of a correction or of its undo. */
type Corrected = Schemas["EpisodeCorrected"];

/** What the server answers of a closing. */
type Closed = { status: "done" | "queued"; act: string | null; correction: number };

/**
 * Renames a file as the episode it is, exactly as its preview said.
 *
 * A REFUSAL READS THE PREVIEW AGAIN: what was shown is no longer what the disk holds, and the same names would be
 * refused for ever.
 *
 * @param client The cache.
 * @param show The show it is filed under.
 * @param file The file.
 * @param target What it is.
 * @param seen The preview's.
 * @returns Once its end was said.
 */
export async function correct(
  client: QueryClient, show: OffCatalogueShow, file: OffCatalogueFile, target: Target, seen: string,
): Promise<void> {
  await fly(ANSWERING, String(file.id), async () => {
    const end = takeAct(ANSWERING, say("correcting"));
    if (end === null) return;
    try {
      const answer = await send<Corrected>("POST", `${ADDRESS}/${file.id}/correct`, { ...target, seen });
      if (answer === HELD || answer === undefined) return;
      if (answer.status === "queued") sayQueued("correct_episode", show.title, answer.act);
      else toast?.show({ message: say("corrected", { name: String(answer.name) }) });
    } catch (failure) {
      sayFailed(failure);
      await client.invalidateQueries({ queryKey: [previewOf(file.id)] });
    } finally {
      await readAgain(client);
      end();
    }
  });
}

/**
 * Puts a corrected file back.
 *
 * @param client The cache.
 * @param one The correction.
 * @returns Once its end was said.
 */
export async function undo(client: QueryClient, one: EpisodeCorrection): Promise<void> {
  await fly(ANSWERING, `correction-${one.id}`, async () => {
    const end = takeAct(ANSWERING, say("undoing"));
    if (end === null) return;
    try {
      const answer = await send<Corrected>("POST", `${ADDRESS}/corrections/${one.id}/undo`, { seen: one.seen });
      if (answer === HELD || answer === undefined) return;
      if (answer.status === "queued") sayQueued("undo_correction", one.title, answer.act);
      else {
        const left = answer.leaves.length === 0 ? "" : ` ${say("undoneLeaves", { names: answer.leaves.join(", ") })}`;
        toast?.show({ message: `${say("undone", { name: one.before })}${left}` });
      }
    } catch (failure) {
      sayFailed(failure);
    } finally {
      await readAgain(client);
      end();
    }
  });
}

/**
 * Closes a correction whose undo will not go by itself, once the person has read what is lost and where each file is.
 *
 * @param client The cache.
 * @param one The correction.
 */
export function dismiss(client: QueryClient, one: EpisodeCorrection): void {
  const go = () => void fly(ANSWERING, `correction-${one.id}`, async () => {
    const end = takeAct(ANSWERING, say("dismissing"));
    if (end === null) return;
    try {
      const answer = await send<Closed>("POST", `${ADDRESS}/corrections/${one.id}/dismiss`, { seen: one.seen });
      if (answer === HELD || answer === undefined) return;
      if (answer.status === "queued") sayQueued("close_correction", one.title, answer.act);
      else toast?.show({ message: say("dismissed") });
    } catch (failure) {
      sayFailed(failure);
    } finally {
      await readAgain(client);
      end();
    }
  });
  const lines = [
    say("dismiss.effect"),
    ...(one.formerNfo ? [say("dismiss.formerNfo")] : []),
    ...(one.stays === null || one.stays.length === 0 ? [] : [say("stays"), ...one.stays]),
  ];
  dialog?.open({
    heading: say("dismiss.heading"),
    body: lines.map((text) => ({ type: "paragraph" as const, runs: [{ text }] })),
    actions: [
      { text: say("dismiss.act"), tone: "primary", run: go },
      { text: say("confirm.cancel"), tone: "ghost", dismiss: true },
    ],
  });
}
