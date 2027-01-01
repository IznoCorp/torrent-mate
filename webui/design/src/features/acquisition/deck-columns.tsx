// The right half of Découvrir's deck card on a desktop: what the medium's sheet says, then why it is suggested and the
// acts (ruling 6A, 2027-01-01).
//
// PORTALS INTO THE CARD'S OWN PLACE. The pile is markup the feed writes and animates (`discover-feed.ts`); each card
// holds an empty element, and React draws the column into it, so the column leaves with its card.
//
// THE SHEET IS READ FOR THE CARD ON TOP AND THE NEXT ONE ONLY, through the sheet's own query and cache
// (`lib/media-sheet.ts`): the next card is whole before it comes up, and opening a sheet asks nothing again. Nothing
// is read where no column is drawn: a phone asks what it asked before.
import { useEffect, useState, type ReactElement, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useQueries, useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { ratingOf } from "../../lib/byte-size";
import type { Schemas } from "../../lib/contract-schemas";
import { identityAttributes, providerAddress } from "../../lib/held-identity";
import { catalogueWords, knownCatalogue, mediaSheetQuery } from "../../lib/media-sheet";
import { icons } from "../../lib/shell-doors";
import { useStoreContent } from "../../lib/store-access";
import { useDesk } from "../../lib/use-desk";
import { Icon } from "../../ui/icon";
import { SkeletonLine, SurfaceError } from "../../ui/state-surfaces";
import { actionButton } from "../../ui/variants";
import { theirsWords } from "./discover-cards";
import { followAct } from "./panel-suggestion";
import { suggestions, suggestionsQuery } from "./queries";
import { factsLine, reasonPieces } from "./suggestion-words";
import {
  deckColumn, deckColumnFoot, deckColumnHead, deckColumnOpener, deckColumnRead, deckColumnSwipes, deckMeta, deckReason,
  deckTitle,
} from "./variants";

type Suggestion = Schemas["Suggestion"];
type Sheet = Schemas["MediaSheet"];

/** Draws what the medium's sheet says below its title and facts. */
export type AboutSheet = (sheet: Sheet, retry: () => void) => ReactNode;

/** One card's place for its column, and how deep in the pile the card sits. */
export type Slot = { node: HTMLElement; id: string; depth: string };

// THE TOP CARD, THE NEXT ONE, AND THE ONE FLYING OUT, which keeps what it showed: it was the top a moment ago.
const READ_DEPTHS = new Set(["0", "1", "sortie"]);

/**
 * The sheets the pile's columns need, one query per card drawn with one.
 *
 * @param slots The places the pile holds.
 * @param reserve The suggestions held.
 * @returns Each card to draw, with its sheet's query; a medium nobody identified asks nothing.
 */
export function sheetReads(slots: readonly Slot[], reserve: readonly Suggestion[]) {
  // THE TOP CARD IS ASKED FOR FIRST: the pile lists its cards from the back.
  const drawn = slots.filter((slot) => READ_DEPTHS.has(slot.depth)).sort((one, other) => one.depth.localeCompare(other.depth));
  return drawn.flatMap((slot) => {
    const suggestion = reserve.find((one) => one.id === slot.id);
    if (suggestion === undefined) return [];
    const address = providerAddress(suggestion.ids, suggestion.kind);
    const query = {
      ...mediaSheetQuery(address?.provider ?? "", address?.id ?? "", address?.kind),
      enabled: address !== null,
    };
    return [{ slot, suggestion, query }];
  });
}

/**
 * The places the pile holds for the columns, followed as the feed rewrites and animates it.
 *
 * @param wanted Whether columns are drawn at all.
 * @returns The places, none where they are not wanted.
 */
function useSlots(wanted: boolean): Slot[] {
  const [slots, setSlots] = useState<Slot[]>([]);
  useEffect(() => {
    // THE PAGE'S CONTAINER IS WATCHED, not the pile: the pile comes after the read, and goes with the deck's mode.
    const page = document.querySelector("#view");
    if (!wanted || page === null) {
      setSlots([]);
      return undefined;
    }
    const look = () => {
      const found = [...page.querySelectorAll<HTMLElement>("[data-deck-facts]")].map((node) => ({
        node,
        id: node.dataset.deckFacts ?? "",
        depth: node.closest<HTMLElement>("[data-depth]")?.dataset.depth ?? "",
      }));
      // UNCHANGED, THE SAME LIST: the columns drawn into the pile are mutations of it too.
      setSlots((held) => held.length === found.length
        && held.every((one, at) => one.node === found[at].node && one.depth === found[at].depth) ? held : found);
    };
    const observer = new MutationObserver(look);
    observer.observe(page, { subtree: true, childList: true, attributes: true, attributeFilter: ["data-depth"] });
    look();
    return () => observer.disconnect();
  }, [wanted]);
  return slots;
}

/**
 * The attributes an act carries on its button.
 *
 * @param target The act's target.
 * @returns Them.
 */
const dataOf = (target: Record<string, unknown>): Record<`data-${string}`, string> =>
  Object.fromEntries(Object.entries(target).map(([name, value]) => [`data-${name}`, String(value)]));

/**
 * One card's column. Nothing unknown is drawn: no empty label, no « inconnu ».
 *
 * @param props.suggestion The card's suggestion.
 * @param props.sheet Its sheet, once read.
 * @param props.pending Whether the sheet is being read.
 * @param props.error Why it could not be read, or null.
 * @param props.retry Reads it again.
 * @param props.depth How deep the card sits; only the top one is reachable.
 * @param props.about Draws the sheet's own parts.
 * @returns The column.
 */
export function DeckColumn({ suggestion, sheet, pending, error, retry, depth, about }: {
  suggestion: Suggestion;
  sheet: Sheet | null | undefined;
  pending: boolean;
  error: Error | null;
  retry: () => void;
  depth: string;
  about: AboutSheet;
}): ReactElement {
  const { t } = useTranslation();
  const known = knownCatalogue(sheet?.seasons);
  const facts = [
    factsLine(suggestion),
    sheet?.runtime ? `${sheet.runtime} ${t("screens.media.minutesShort")}` : "",
    known === null ? "" : catalogueWords(known),
    suggestion.rating === null ? "" : `${ratingOf(suggestion.rating)}${t("discover.onTmdb")}`,
    theirsWords(suggestion) ?? "",
  ].filter(Boolean).join(" · ");
  const addressed = providerAddress(suggestion.ids, suggestion.kind) !== null;
  const take = followAct(suggestion);
  const swipes = [
    ["deck-pass", t("discover.skip"), icons.right, "plain"],
    ["deck-drop", t("discover.notInterested"), icons.x, "danger"],
  ] as const;
  return (
    <div className={deckColumn()} data-part="deck/column" inert={depth !== "0"}>
      <div className={deckColumnHead()}>
        <h2 className="m-0">
          {addressed ? (
            <button
              className={`${deckColumnOpener()} ${deckTitle()}`}
              data-part="deck/column-title"
              data-mediasheet={suggestion.title}
              {...identityAttributes(suggestion.ids, suggestion.kind)}
            >
              {suggestion.title}
            </button>
          ) : (
            <span className={deckTitle()} data-part="deck/column-title">{suggestion.title}</span>
          )}
        </h2>
        <p className={`${deckMeta()} mb-0`}>{facts}</p>
        {sheet?.genres?.length ? (
          <p className={`${deckMeta()} mb-0`}>
            {sheet.genres.map((genre) => t(`screens.media.genreNames.${genre}`)).join(" · ")}
          </p>
        ) : pending ? (
          <p className={`${deckMeta()} mb-0`}><SkeletonLine width="short" /></p>
        ) : null}
      </div>
      {/* FOCUSABLE, so a keyboard reads what is below the fold: the arrows scroll it once it is reached, and only then. */}
      <div className={deckColumnRead()} data-part="deck/column-read" tabIndex={0} role="group" aria-label={suggestion.title}>
        {error !== null ? (
          <SurfaceError subject={t("screens.media.sheetSubject")} failure={error} onRetry={retry} />
        ) : pending ? (
          <div><SkeletonLine width="full" /><SkeletonLine width="wide" /><SkeletonLine width="half" /></div>
        ) : sheet ? about(sheet, retry) : null}
      </div>
      <div className={deckColumnFoot()} data-part="deck/column-foot">
        <p className={`${deckReason()} mb-0`}>
          {reasonPieces(suggestion.why).map((piece, at) => (typeof piece === "string" ? piece : <b key={at}>{piece.emphasis}</b>))}
        </p>
        {take === null ? null : (
          <button className={actionButton({ kind: "panelAction", tone: "primary" })} {...dataOf(take.target ?? {})}>
            <Icon paths={take.icone ?? ""} />
            {take.text}
          </button>
        )}
        <div className={deckColumnSwipes()}>
          {swipes.map(([verb, words, paths, tone]) => (
            <button key={verb} className={actionButton({ kind: "panelAction", tone })} {...{ [`data-${verb}`]: suggestion.id }}>
              <Icon paths={paths} />
              {words}
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}

/**
 * The columns of the pile's cards, on a desktop.
 *
 * @param props.about Draws the sheet's own parts.
 * @returns The columns, drawn into the cards.
 */
export function DeckColumns({ about }: { about: AboutSheet }): ReactElement {
  const slots = useSlots(useDesk());
  // A FOLLOW OR A REJECTION IS A STORE BUMP, and a further page a read: both change what a column says.
  useStoreContent((content) => content.version);
  useQuery(suggestionsQuery);
  const cards = sheetReads(slots, (suggestions?.() ?? []) as Suggestion[]);
  const sheets = useQueries({ queries: cards.map((card) => card.query) });
  return (
    <>
      {cards.map(({ slot, suggestion, query }, at) => {
        const read = sheets[at];
        return createPortal(
          <DeckColumn
            suggestion={suggestion}
            sheet={read.data as Sheet | null | undefined}
            pending={query.enabled && read.isPending}
            error={read.data === undefined ? read.error : null}
            retry={() => void read.refetch()}
            depth={slot.depth}
            about={about}
          />,
          slot.node,
          suggestion.id,
        );
      })}
    </>
  );
}
