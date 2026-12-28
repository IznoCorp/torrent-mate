// What a command says, drawn: one line per fact, and under it the things it counts, each with what is said of it.
//
// A TABLE DRAWN IN CHARACTERS COULD NOT BE READ AT 390 PX (the diagnosis' report, dev, 2026-12-27): every line here
// wraps on its own. WHAT IS LONG IS BOUNDED, AND THE REST IS ONE TAP AWAY, counted on its fold: nothing is dropped,
// since a trial's list is what a real deletion is confirmed on.
import type { ReactElement, ReactNode } from "react";
import i18next from "i18next";
import { Disclosure } from "./disclosure";
import { resultBlocks, type ResultBlock, type ResultEntry } from "../lib/command-result";
import { resultBlock, resultEntry, resultFact, resultList, resultNote, resultPlace, resultText } from "./variants/result";

/** How many things of one list, or lines of the command's own, are drawn before the fold. */
const SHOWN = 8;

/**
 * The first of a list, then the others under a fold that counts them.
 *
 * ONE OR TWO MORE ARE DRAWN IN PLACE: a fold as tall as what it hides hides it for nothing.
 *
 * @param props.items The items.
 * @param props.words The words of the fold, which take the count.
 * @param props.draw Draws some of them.
 * @returns The list.
 */
function Bounded<Item>({ items, words, draw }: {
  items: Item[];
  words: "seeOthers" | "seeLines";
  draw: (items: Item[]) => ReactNode;
}): ReactElement {
  if (items.length <= SHOWN + 2) return <>{draw(items)}</>;
  const rest = items.slice(SHOWN);
  return (
    <>
      {draw(items.slice(0, SHOWN))}
      <Disclosure summary={i18next.t(`panels.maintenance.result.${words}`, { count: rest.length })} data-part="maintenance/result-rest">
        {draw(rest)}
      </Disclosure>
    </>
  );
}

/** Draws the things a fact counts. */
const drawEntries = (entries: ResultEntry[]) => (
  <ul className={resultList()}>
    {entries.map((entry, at) => (
      <li key={at} className={resultEntry()} data-part="maintenance/result-entry">
        {entry.name}
        {entry.notes.map((note, line) => <span key={line} className={resultNote()}>{note}</span>)}
      </li>
    ))}
  </ul>
);

/** Draws lines the command wrote itself. */
const drawLines = (lines: string[]) => <p className={resultText()}>{lines.join("\n")}</p>;

/**
 * One block of a result.
 *
 * @param block The block.
 * @param at Its place.
 * @returns Its drawing.
 */
function drawBlock(block: ResultBlock, at: number): ReactElement {
  if (block.kind === "text") return <Bounded key={at} items={block.lines} words="seeLines" draw={drawLines} />;
  return (
    <div key={at} className={resultBlock()} data-part="maintenance/result-fact">
      <p className={resultFact()}>{block.text}</p>
      {block.entries.length === 0 ? null : <Bounded items={block.entries} words="seeOthers" draw={drawEntries} />}
    </div>
  );
}

/**
 * What a command wrote of its own, in the reader's words.
 *
 * @param props.output What it wrote, its log parted.
 * @param props.onPage Whether it is drawn on the run's page, which scrolls itself and holds the raw output below.
 * @param props.data-part The part, for the rules that read it.
 * @returns The result.
 */
export function ResultView({ output, onPage = false, "data-part": part }: {
  output: string;
  onPage?: boolean;
  "data-part": string;
}): ReactElement {
  return (
    <div className={resultPlace({ onPage })} data-part={part} tabIndex={onPage ? undefined : 0}>
      {resultBlocks(output, onPage).map(drawBlock)}
    </div>
  );
}
