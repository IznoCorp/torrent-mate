// A poster's artwork: the picture when there is one, otherwise the fallback — an
// icon and the title's initial on a tinted ground.
//
// IT KNOWS NO MEDIUM (invariant 10): it takes a picture, an icon and a label.
// Which picture and which icon a title gets is resolved before it is drawn, in
// one place, so the card, the panel and the deck cannot disagree about it.
//
// TWO SPELLINGS OF ONE DRAWING. The component is for React surfaces; the markup
// is for the surfaces still composed as strings. They emit the same element,
// attribute for attribute — the fallback's icon is the one `ui/icon.tsx` draws.
//
// A PICTURE THAT CANNOT BE DRAWN DRAWS THE FALLBACK. A dead address, or a host the page's
// Content-Security-Policy does not list, makes the browser paint its broken-image mark; the
// fallback is what a poster with no address already shows, so a failed picture becomes it. The
// component does it with `onError`; the markup cannot carry a handler (the policy has no
// `'unsafe-inline'`), so one `error` listener on the document — the event does not bubble, hence
// the capture phase — swaps the failed `<img>` for the fallback its artwork was given.
//
// A FAILURE LASTS UNTIL THE LINK IS BACK (`lib/picture-rounds.ts`), for both spellings: each address that failed and is
// still drawn is then asked beside the page, and its picture takes the fallback's place once it is here. The fallback
// stays meanwhile, and for good where the address truly serves nothing: no blink, no loop.
import { useState, useSyncExternalStore, type ReactElement } from "react";
import { subscribeToPictureRounds } from "../lib/picture-rounds";
import { Icon } from "./icon";
import { escapeMarkup } from "./markup";
import { posterFallback } from "./variants";

/** What a poster shows: a picture if there is one, otherwise an icon and a label. */
export type Artwork = { source: string | undefined; icon: string; label: string };

/** The longest word a poster writes at its own size, and the longest at the size under it, in letters. */
const SHORT_WORD = 8;
const LONG_WORD = 12;

/**
 * How large a fallback writes its label, for its longest word to hold in the poster.
 *
 * @param label The label: initials, or a name.
 * @returns The class's variant.
 */
function wordOf(label: string): "short" | "long" | "longest" {
  // A line may end at a space, or after a hyphen.
  const letters = Math.max(...label.split(/\s+|(?<=-)/).map((word) => word.length));
  return letters <= SHORT_WORD ? "short" : letters <= LONG_WORD ? "long" : "longest";
}

/** How many times each failed address was found again: a component that saw it fail before draws it anew. */
const foundAgain = new Map<string, number>();
/** The addresses a component saw fail, and the components that draw one: told when theirs is found again. */
const failedInReact = new Set<string>();
const drawing = new Set<() => void>();

/**
 * Whether a picture a component draws failed, until its address is found again.
 *
 * @param source The picture's address.
 * @returns Whether to draw the fallback, and what to call when the picture fails.
 */
export function useFailedPicture(source: string | undefined): [boolean, () => void] {
  const [failed, setFailed] = useState<{ source: string; found: number } | undefined>(undefined);
  const found = () => (source === undefined ? 0 : foundAgain.get(source) ?? 0);
  const now = useSyncExternalStore(listenToFound, found, found);
  return [
    source !== undefined && failed?.source === source && failed.found === now,
    () => {
      if (source === undefined) return;
      failedInReact.add(source);
      setFailed({ source, found: found() });
    },
  ];
}

/**
 * Tells a component when an address is found again.
 *
 * @param listener What to call.
 * @returns The unsubscribe.
 */
function listenToFound(listener: () => void): () => void {
  drawing.add(listener);
  return () => {
    drawing.delete(listener);
  };
}

/**
 * A poster's artwork, as an element.
 *
 * @param properties The artwork.
 * @returns The picture, or the fallback.
 */
export function PosterArtwork({ artwork }: { artwork: Artwork }): ReactElement {
  const source = artwork.source;
  const [failed, fail] = useFailedPicture(source);
  if (source && !failed) {
    return <img src={source} alt="" loading="lazy" data-poster-owner="react" onError={fail} />;
  }
  return (
    <span className={posterFallback({ word: wordOf(artwork.label) })} data-part="card/poster-fallback">
      <Icon paths={artwork.icon} strokeWidth={1.25} />
      <b>{artwork.label}</b>
    </span>
  );
}

/**
 * A poster's artwork, as markup.
 *
 * @param artwork The artwork.
 * @returns The picture, or the fallback, as a string.
 */
export function posterArtworkMarkup(artwork: Artwork): string {
  if (artwork.source) {
    fallbackBySource.set(artwork.source, fallbackMarkup(artwork));
    listenForFailedPosters();
    return pictureMarkup(artwork.source);
  }
  return fallbackMarkup(artwork);
}

/**
 * The picture, as markup.
 *
 * @param source Its address.
 * @returns The `<img>`.
 */
function pictureMarkup(source: string): string {
  return `<img src="${escapeMarkup(source)}" alt="" loading="lazy">`;
}

/** What a fallback drawn in a failed picture's place carries: the address, to be asked again. */
const FAILED_SOURCE = "data-failed-source";

/**
 * The fallback, as markup.
 *
 * @param artwork The artwork.
 * @returns The icon and the label on their tinted ground.
 */
function fallbackMarkup(artwork: Artwork): string {
  return (
    `<span class="${posterFallback({ word: wordOf(artwork.label) })}" data-part="card/poster-fallback">` +
    `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.25" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${artwork.icon}</svg>` +
    `<b>${escapeMarkup(artwork.label)}</b></span>`
  );
}

/**
 * The fallback each markup poster was given, by the address it was drawn with. The listener
 * below finds it again from the failed picture alone, and ignores a picture that is not here
 * (an avatar, a portrait).
 */
const fallbackBySource = new Map<string, string>();

/**
 * The attribute `PosterArtwork`'s picture carries: React owns that node and handles its failure with
 * `onError`, so the listener below leaves it. The string spelling cannot be the marked one: its
 * markup is pinned byte for byte, and a node swapped behind React's back is a node React fails to remove.
 */
const REACT_OWNER = "data-poster-owner";

/** The members of an `<img>` the listener reads and writes (the suite has no DOM). */
type FailedImage = { tagName: string; outerHTML: string; getAttribute(name: string): string | null };

/**
 * Replace a failed markup poster by its fallback.
 *
 * @param target The element an `error` event came from.
 */
export function replaceFailedPoster(target: FailedImage | null): void {
  if (target?.tagName !== "IMG" || target.getAttribute(REACT_OWNER) !== null) return;
  const source = target.getAttribute("src");
  const fallback = source === null ? undefined : fallbackBySource.get(source);
  if (source === null || fallback === undefined) return;
  target.outerHTML = fallback.replace("<span ", `<span ${FAILED_SOURCE}="${escapeMarkup(source)}" `);
}

/** The addresses being asked again: a round that opens meanwhile waits for their answer. */
const asked = new Set<string>();

/** Asks again each address that failed and is still drawn, and draws those found. */
function askFailedPostersAgain(): void {
  const swapped = [...document.querySelectorAll(`[${FAILED_SOURCE}]`)].map((node) => node.getAttribute(FAILED_SOURCE));
  for (const source of new Set([...swapped, ...failedInReact])) {
    if (source === null || asked.has(source)) continue;
    asked.add(source);
    const image = new Image();
    image.onload = () => {
      asked.delete(source);
      drawFound(source);
    };
    image.onerror = () => void asked.delete(source);
    image.src = source;
  }
}

/**
 * Draws a picture found again wherever its fallback stands.
 *
 * @param source Its address.
 */
function drawFound(source: string): void {
  for (const node of document.querySelectorAll(`[${FAILED_SOURCE}]`)) {
    if (node.getAttribute(FAILED_SOURCE) === source) node.outerHTML = pictureMarkup(source);
  }
  failedInReact.delete(source);
  foundAgain.set(source, (foundAgain.get(source) ?? 0) + 1);
  for (const listener of [...drawing]) listener();
}

subscribeToPictureRounds(askFailedPostersAgain);

let listening = false;

/** Listen, once, for the pictures of the document that fail to load. */
function listenForFailedPosters(): void {
  if (listening || typeof document === "undefined") return;
  listening = true;
  document.addEventListener("error", (event) => replaceFailedPoster(event.target as FailedImage | null), true);
}
