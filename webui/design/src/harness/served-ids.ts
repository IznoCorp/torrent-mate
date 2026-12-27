// THE IDS A STATE OR A RULE OPENS A PANEL BY, read off the served answers (served-state P2).
//
// A panel is addressed by the id its card or follow serves: `follow:<followKey>`, `journey:<journeyId>`,
// `acquisition:<acquisitionId>`, `dossier:<mediaId>`, `ladder:<id>`. The harness names its seeds by
// title, as a reader names what he taps, so a state or a rule asks here for the id the served card or
// follow of that seed carries. It reads the id the interface itself would read off what it drew. It
// never builds an id and never decodes one.
//
// THE HARNESS'S OWN, and no part of the interface: the product resolves no title to an id.
import { CancelledError } from "@tanstack/react-query";
import { acquisitionKey, ladderIdOf } from "../lib/arrival-slots";
import { onLeave } from "./drive";
import { cardBodyAddress } from "../features/acquisition/card-markup";
import { followKeyOf } from "../lib/follow-key";
import { sharedQueryClient } from "../lib/query-client";
import { heldCardWhere, servedCardWhere } from "../lib/queue";
import type { QueueCard } from "../lib/engine-queue";
import { followsQuery } from "../features/acquisition/queries";
import { DECISIONS_QUERY, type Decisions } from "../features/acquisition/decision-queries";
import { decisionJourneyOf } from "../features/acquisition/follow-facts";

/**
 * The served card a seed names: by its acquisition's key (« Silo|S03E07 »), else the first of its title.
 *
 * Args:
 *     seed: The seed's acquisition key, or its title.
 *
 * Returns:
 *     The card, or undefined where no answer serves one.
 */
export async function servedCardOf(seed: string): Promise<QueueCard | undefined> {
  return (await servedCardWhere((card) => acquisitionKey(card) === seed))
    ?? servedCardWhere((card) => card.title === seed);
}

/**
 * The id the journey sheet of a seed is addressed by: its card's, else the journey its decision names — by the
 * product's own rule (`decisionJourneyOf`), never a second spelling of it.
 *
 * Args:
 *     seed: The seed's acquisition key, its title, or a decision's folder.
 *
 * Returns:
 *     The id.
 *
 * Raises:
 *     Error: Where no card and no decision serves the seed — LOUDLY, so a state never produces `ladder:` of
 *     nothing (the auditor's round 2 on torrent-mate#1416, point 2).
 *     CancelledError: Where none serves it because the state that asked was left while it read.
 */
export async function ladderOf(seed: string): Promise<string> {
  // A STATE LEFT WHILE THIS READS is no seed missing: the next state's reset cleared the world under it (persistence.py
  // drives them back to back). Its refusal is then the cancellation the states' catch absorbs (`quietWhenCancelled`).
  let left = false;
  onLeave(() => {
    left = true;
  });
  const card = await servedCardOf(seed);
  const id = (card === undefined ? null : ladderIdOf(card))
    ?? decisionJourneyOf(await sharedQueryClient?.ensureQueryData(DECISIONS_QUERY) as Decisions | undefined, seed);
  if (id === null && left) throw new CancelledError();
  if (id === null) throw new Error(`no card and no decision serves the seed « ${seed} »: no journey sheet to open`);
  return id;
}

/**
 * The key of the served follow a title names.
 *
 * Args:
 *     title: The follow's title.
 *
 * Returns:
 *     Its `<provider>:<providerId>`, or an empty string where no served follow has that title.
 */
export async function followKeyOfSeed(title: string): Promise<string> {
  const followed = await sharedQueryClient?.ensureQueryData(followsQuery()) ?? [];
  const follow = followed.find((one) => one.title === title);
  return (follow === undefined ? null : followKeyOf(follow)) ?? "";
}

/**
 * The address of a seed card's own panel, as its card body carries it.
 *
 * Args:
 *     seed: The seed's acquisition key, or its title.
 *
 * Returns:
 *     The address, or an empty string where no answer serves the card.
 */
export async function cardPanelOf(seed: string): Promise<string> {
  const card = await servedCardOf(seed);
  return card === undefined ? "" : cardBodyAddress(card);
}

/**
 * The ids a seed's served card carries, and the id its journey sheet is addressed by.
 *
 * Args:
 *     seed: The seed's acquisition key, or its title.
 *
 * Returns:
 *     The ids, each of the card's an empty string where it serves none.
 *
 * Raises:
 *     Error: Where no card and no decision serves the seed a journey sheet (`ladderOf`).
 */
export async function servedIdsOf(seed: string): Promise<{ journeyId: string; acquisitionId: string; mediaId: string; ladder: string }> {
  const card = await servedCardOf(seed);
  return {
    journeyId: card?.journeyId ?? "",
    acquisitionId: card?.acquisitionId ?? "",
    mediaId: card?.mediaId ?? "",
    ladder: await ladderOf(seed),
  };
}

/**
 * The seed key of a drawn card — the name the harness's seeds give it, « Silo|S03 » — read off the served card
 * its body's address names. THE HARNESS NAMES ITS SEEDS BY KEY; the card carries the ids it serves, and this is
 * the one place the two meet.
 *
 * Args:
 *     element: The card drawn, `[data-part="card"]`.
 *
 * Returns:
 *     The seed key, else the outage the card stands for, else an empty string.
 */
export function seedKeyOf(element: Element): string {
  const card = element as HTMLElement;
  if (card.dataset.outage !== undefined) return card.dataset.outage;
  const address = card.querySelector<HTMLElement>('[data-part="card/body"]')?.dataset.panel ?? "";
  const at = address.indexOf(":");
  const kind = address.slice(0, at);
  const id = address.slice(at + 1);
  const which: ((one: QueueCard) => boolean) | null =
    kind === "journey" ? (one) => one.journeyId === id
      : kind === "acquisition" ? (one) => one.acquisitionId === id
        : kind === "dossier" ? (one) => one.mediaId === id
          : kind === "media" ? (one) => cardBodyAddress(one) === address
            : null;
  const held = <Result,>(key: readonly unknown[]) => sharedQueryClient?.getQueryData<Result>(key as unknown[]);
  const served = which === null ? undefined : heldCardWhere(held, which);
  return served === undefined ? "" : acquisitionKey(served);
}

/**
 * What a drawn panel's address names, by title where it names a medium.
 *
 * A MEDIUM'S PANEL IS ADDRESSED BY ITS IDENTITY, `media:<kind>:<provider>:<id>`, and the rules name their seeds by
 * title: the poster of the same card says it.
 *
 * Args:
 *     element: The element carrying `data-panel`.
 *
 * Returns:
 *     `media:<title>` for a medium's panel, the address as it is for any other, an empty string for none.
 */
function panelNames(element: Element): string {
  const address = (element as HTMLElement).dataset.panel ?? "";
  if (!address.startsWith("media:")) return address;
  const poster = element.matches("[data-mediasheet]") ? element
    : element.closest('[data-part="card"]')?.querySelector("[data-mediasheet]");
  return poster == null ? address : `media:${(poster as HTMLElement).dataset.mediasheet}`;
}

/**
 * Publishes the doors to the rules.
 */
export function installServedIds(): void {
  window.__ladderOf = ladderOf;
  window.__followKeyOf = followKeyOfSeed;
  window.__cardPanelOf = cardPanelOf;
  window.__servedIdsOf = servedIdsOf;
  window.__seedKeyOf = seedKeyOf;
  window.__panelNames = panelNames;
}

declare global {
  interface Window {
    /** The id a seed's journey sheet is addressed by (`ladder:<id>`), read off the served card or decision. */
    __ladderOf: (seed: string) => Promise<string>;
    /** The key of the served follow a title names (`follow:<key>`). */
    __followKeyOf: (title: string) => Promise<string>;
    /** The address of a seed card's own panel, as its body carries it. */
    __cardPanelOf: (seed: string) => Promise<string>;
    /** The ids a seed's served card carries, and its journey sheet's. */
    __servedIdsOf: (seed: string) => Promise<{ journeyId: string; acquisitionId: string; mediaId: string; ladder: string }>;
    /** The seed key of a drawn card, read off the served card its body names. */
    __seedKeyOf: (element: Element) => string;
    /** A drawn panel's address, a medium's written by its title. */
    __panelNames: (element: Element) => string;
  }
}
