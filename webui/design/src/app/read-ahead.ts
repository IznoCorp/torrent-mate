// THE SHEETS OF A LIST ARE READ WHILE THE LIST IS LOOKED AT (the operator, 2026-12-30: « que toutes les informations de
// la fiche soient déjà téléchargées en arrière-plan »): the sheet, its seasons, a follow's completeness, then the file of
// its wide picture. A tap then opens on what is already here.
//
// THE LIST IS READ OFF THE PAGE: every way to a sheet carries its medium's identity (`identityAttributes`), whichever
// feature drew it. Acquisition's lists are read whole, a few dozens; anywhere else only what is on screen, a library
// having thousands. « Découvrir » is left out: each of its cards is a medium only the provider knows.
//
// IT COSTS NOBODY ANYTHING THEY FEEL. It waits until the page is still and idle, asks for two media at a time at the
// lowest priority, stops when the person leaves the list, and does nothing on a connection that saves data. NO DISK IS
// OPENED: the server leaves out what a medium's folder holds (`ahead`), which the opened sheet asks for.
import type { QueryClient } from "@tanstack/react-query";
import { followsQuery } from "../features/acquisition/queries";
import type { Follow } from "../features/acquisition/types";
import { heldRights } from "../lib/account";
import { followKeyOf } from "../lib/follow-key";
import { carriesIdentity, identityOn, type ProviderAddress } from "../lib/held-identity";
import { mediaSheetAheadQuery } from "../lib/media-sheet";
import { completenessQuery, seasonsQuery } from "../lib/season-rows";
import { giveUpWide, wideArrival, wideArrived } from "../lib/wide-picture";

/** How many media are read at once. */
const AT_ONCE = 2;
/** How long the page has been still before anything is read, in milliseconds. */
const STILL_MS = 400;
/** How long what was read ahead is kept with nobody looking at it: a list stays open longer than the cache's five minutes. */
const KEPT_MS = 3_600_000;
/** How the browser asks for what nobody waits for: after everything else. */
const LAST: RequestInit = { priority: "low" };
/** What leads to a sheet. */
const LEADS_TO_A_SHEET = "[data-mediasheet][data-provider-id]";

/** One read of a medium: its key in the cache, and how it is asked. */
type Read = { queryKey: readonly unknown[]; queryFn: () => Promise<unknown> };

/** A medium being read, and whether its list has been left since. */
type Running = { address: ProviderAddress; left: boolean };

/** What reads ahead: the media of a list, in order; one a finger is on; what the person moving on gives up. */
export type ReadAhead = {
  want: (media: readonly ProviderAddress[]) => void;
  press: (address: ProviderAddress) => void;
  leave: (opened: ProviderAddress | null) => void;
};

/**
 * One medium's name, among those being read.
 *
 * @param address Its address.
 * @returns The name.
 */
const nameOf = (address: ProviderAddress): string => `${address.provider}/${address.id}/${address.kind ?? ""}`;

/**
 * What a medium's sheet draws from the server, in the order it draws it.
 *
 * @param client The cache.
 * @param address The medium.
 * @param init How the browser asks.
 * @returns The reads.
 */
function readsOf(client: QueryClient, address: ProviderAddress, init: RequestInit): Read[] {
  const sheet = mediaSheetAheadQuery(address, init);
  if (address.kind === "movie") return [sheet];
  const follow = client.getQueryData<Follow[]>(followsQuery().queryKey)?.find((one) => carriesIdentity(one, address));
  return [sheet, seasonsQuery(address.provider, address.id, address.kind, init),
    ...(follow === undefined ? [] : [completenessQuery(followKeyOf(follow))])];
}

/**
 * Builds what reads ahead into a cache.
 *
 * @param client The cache the sheets read.
 * @returns What asks for media, and what gives them up.
 */
export function createReadAhead(client: QueryClient): ReadAhead {
  let waiting: ProviderAddress[] = [];
  const running = new Map<string, Running>();
  // REFUSED ONCE, it is not asked again for as long as the list is looked at: the opened sheet says why.
  const refused = new Set<string>();
  const held = (read: Read) => client.getQueryData(read.queryKey) !== undefined;
  const heroOf = (sheet: Read) => client.getQueryData<{ hero?: string | null } | null>(sheet.queryKey)?.hero ?? null;
  const done = (address: ProviderAddress) => {
    const reads = readsOf(client, address, LAST);
    const hero = heroOf(reads[0]);
    return reads.every(held) && (hero === null || wideArrived(hero));
  };

  const start = (address: ProviderAddress): void => {
    const name = nameOf(address);
    const reads = readsOf(client, address, LAST);
    const own: Running = { address, left: false };
    const read = async () => {
      for (const one of reads) {
        if (own.left) return;
        // ALREADY HELD, it is not read again: what an event marked stale is read by the sheet that draws it.
        if (!held(one)) await client.fetchQuery({ ...one, gcTime: KEPT_MS });
      }
      const hero = heroOf(reads[0]);
      if (hero !== null && !own.left) await wideArrival(hero, true);
    };
    running.set(name, own);
    void read().catch(() => { if (!own.left) refused.add(name); }).finally(() => {
      if (running.get(name) === own) running.delete(name);
      next();
    });
  };

  const press = (address: ProviderAddress): void => {
    if (!running.has(nameOf(address)) && !refused.has(nameOf(address)) && !done(address)) start(address);
  };

  const next = (): void => {
    while (running.size < AT_ONCE) {
      const address = waiting.shift();
      if (address === undefined) return;
      press(address);
    }
  };

  return {
    press,
    want: (media) => {
      waiting = [...media];
      next();
    },
    leave: (opened) => {
      waiting = [];
      refused.clear();
      // THE ANSWER ALREADY ASKED FOR IS LEFT TO COME, a few kilobytes: given up, a refusal that says why the session is
      // over would be lost with it. The picture is not.
      for (const [name, own] of running) {
        // THE ONE JUST OPENED IS NOT GIVEN UP: its sheet joined the read.
        if (opened !== null && opened.provider === own.address.provider && opened.id === own.address.id) continue;
        running.delete(name);
        own.left = true;
        const hero = heroOf(mediaSheetAheadQuery(own.address, LAST));
        if (hero !== null) giveUpWide(hero);
      }
    },
  };
}

/**
 * Whether the connection asks that data be saved.
 *
 * @returns True when it does; false where the browser does not say.
 */
function savesData(): boolean {
  return (navigator as Navigator & { connection?: { saveData?: boolean } }).connection?.saveData === true;
}

/**
 * The media the page in view leads to, those on screen first.
 *
 * @param path The address in view.
 * @returns Their addresses, each once; none where a list is not what is looked at.
 */
function mediaInView(path: string): ProviderAddress[] {
  if (path === "/discover" || openedAt(path) !== null) return [];
  const [seen, beyond] = [new Map<string, ProviderAddress>(), new Map<string, ProviderAddress>()];
  for (const link of document.querySelectorAll<HTMLElement>(LEADS_TO_A_SHEET)) {
    const address = identityOn(link);
    // A LIST UNDER A SCREEN is still drawn, inert: nobody looks at it.
    if (address === null || link.closest("[inert]") !== null || !link.checkVisibility()) continue;
    const { top, bottom } = link.getBoundingClientRect();
    (bottom > 0 && top < innerHeight ? seen : beyond).set(nameOf(address), address);
  }
  return [...(path === "/acquisition" ? new Map([...seen, ...beyond]) : seen).values()];
}

/**
 * The medium whose sheet an address opens.
 *
 * @param path The address's path.
 * @returns The medium, or null where the address opens no sheet.
 */
function openedAt(path: string): ProviderAddress | null {
  const [provider, id] = /^\/media\/([^/]+)\/([^/]+)$/.exec(path)?.slice(1).map(decodeURIComponent) ?? [];
  return provider === undefined || id === undefined ? null : { provider, id };
}

/**
 * Reads the lists' sheets ahead for the document's lifetime.
 *
 * @param client The cache the sheets read.
 * @param history The addresses: leaving one gives up what was being read for it.
 */
export function installReadAhead(
  client: QueryClient, history: { subscribe: (moved: () => void) => unknown; location: { pathname: string } },
): void {
  const ahead = createReadAhead(client);
  let path = history.location.pathname;
  let still: ReturnType<typeof setTimeout> | undefined;
  // A SHEET READS THE LIBRARY: an account without that right is refused each of them, and a card drew the refusal.
  const mayRead = () => !savesData() && heldRights().holds("library.read");
  const look = () => {
    if (mayRead() && document.visibilityState === "visible") ahead.want(mediaInView(history.location.pathname));
  };
  // THE PAGE IS STILL, THEN IDLE. Safari has no idle callback: the stillness answers alone there.
  const soon = () => {
    clearTimeout(still);
    still = setTimeout(() => {
      if (typeof requestIdleCallback === "function") requestIdleCallback(look);
      else look();
    }, STILL_MS);
  };
  history.subscribe(() => {
    if (history.location.pathname !== path) ahead.leave(openedAt(history.location.pathname));
    path = history.location.pathname;
    soon();
  });
  client.getQueryCache().subscribe((event) => {
    if (event.type === "updated" && event.action.type === "success") soon();
  });
  document.addEventListener("scroll", soon, { capture: true, passive: true });
  // A FINGER DOWN ON A CARD is most of a tap: its sheet is asked for at once, beside whatever is being read.
  document.addEventListener("pointerdown", (event) => {
    const address = event.target instanceof Element ? identityOn(event.target.closest(LEADS_TO_A_SHEET)) : null;
    if (address !== null && mayRead()) ahead.press(address);
  }, { capture: true, passive: true });
}
