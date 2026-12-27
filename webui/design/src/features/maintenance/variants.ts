// What a command's panel draws of its own: the place its outcome stands in.
import { cva } from "../../ui/cva";

/**
 * The outcome's place: ONE HEIGHT, before an ask, while it runs and once it ended, so the buttons above it stand still
 * in a panel anchored at the bottom. What a command wrote scrolls inside it.
 */
export const outcomePlace = cva("outcome-place flex flex-col h-[196px] mt-4");

/** What the outcome says and what the command wrote: it takes what the link to the run's page leaves, and scrolls. */
export const outcomeText = cva("outcome-text flex-1 min-h-0 overflow-y-auto overscroll-contain");

/** The errors a command logged, as they came: plain lines in the alert, bounded so the command's own text stays near. */
export const loggedErrors = cva(
  "logged-errors mt-2 mb-0 max-h-[20dvh] overflow-y-auto whitespace-pre-wrap [overflow-wrap:anywhere] font-mono text-1",
);

/** A command's result: the interface's own text, bounded so the button under a trial stays near. */
export const resultPlace = cva(
  "result-place mt-3 max-h-[42dvh] overflow-x-hidden overflow-y-auto [overflow-wrap:anywhere] text-1 " +
    "text-foreground bg-muted rounded-2 p-4",
);

/** One fact of a result. */
export const resultFact = cva("result-fact mt-2 first:mt-0 font-medium");

/** The things a fact counts: the bar beside each marks it, so no bullet. */
export const resultList = cva("result-list list-none m-0 p-0");

/** One thing a fact counts, and what is said of it on lines of its own. */
export const resultEntry = cva("result-entry mt-2 pl-4 border-l border-border");

/** What is said of one thing. */
export const resultNote = cva("result-note block text-muted-foreground");

/** Lines a command wrote itself. */
export const resultText = cva("result-text whitespace-pre-wrap");
