// The episodes the provider's catalogue does not know: the read, « it is right », and the way back.
//
// NOTHING IS JUDGED (B-475): a file whose number the catalogue lacks is right, or misnumbered, and only a person can
// tell. « C'est juste » takes it out of the queue for good and touches no file.
//
// WHAT WAS SHOWN IS WHAT IS ANSWERED: every file is sent as the list gave it, and one that changed since is refused by
// the server.
import i18next from "i18next";
import { useQuery, type QueryClient } from "@tanstack/react-query";
import { takeAct } from "../../lib/act-taken";
import { flightOf, fly, watchFlights } from "../../lib/acts-in-flight";
import type { Schemas } from "../../lib/contract-schemas";
import { HELD, read, send } from "../../lib/query-client";
import type { Rights } from "../../lib/rights";
import { dialog, toast } from "../../lib/shell-doors";
import { isDeletionRefused, neverHeldWords } from "../../lib/unsent-words";

export type OffCatalogueShow = Schemas["OffCatalogueShow"];
export type OffCatalogueFile = Schemas["OffCatalogueFile"];
export type UnplacedShow = Schemas["UnplacedShow"];

/** The queue as the server answers it. */
type Queue = { shows: OffCatalogueShow[]; accepted: OffCatalogueShow[]; uncompared: number; unplaced: UnplacedShow[] };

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
 * NO ANSWER IS NOT « NOT DONE »: the answer may be kept already when the network gives up. Only a refusal says that
 * nothing changed.
 *
 * @param failure What `send()` threw.
 */
function sayFailed(failure: unknown): void {
  const refused = isDeletionRefused(failure);
  toast?.show({ message: refused ? neverHeldWords(failure, "screens.maintenance.offCatalogue.refused") : say("unknown") });
}

/** Reads again what an answer moves. */
async function readAgain(client: QueryClient): Promise<void> {
  await client.invalidateQueries({ queryKey: [ADDRESS] });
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
