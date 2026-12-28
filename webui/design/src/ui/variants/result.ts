// What a command's result is drawn in, on its panel and on its run's page.
import { cva } from "../cva";

/** A command's result: the interface's own text, bounded in a panel so the button under a trial stays near. */
export const resultPlace = cva("result-place [overflow-wrap:anywhere] text-1 text-foreground bg-muted rounded-2 p-4", {
  variants: { onPage: { true: "", false: "mt-3 max-h-[42dvh] overflow-x-hidden overflow-y-auto" } },
  defaultVariants: { onPage: false },
});

/** One fact and the things it counts, set off from the fact before. */
export const resultBlock = cva("result-block mt-4 first:mt-0");

/** One fact of a result. */
export const resultFact = cva("result-fact m-0 font-medium");

/** The things a fact counts: the bar beside each marks it, so no bullet. */
export const resultList = cva("result-list list-none m-0 p-0");

/** One thing a fact counts, and what is said of it on lines of its own. */
export const resultEntry = cva("result-entry mt-2 pl-4 border-l border-border");

/** What is said of one thing. */
export const resultNote = cva("result-note block text-muted-foreground");

/** Lines a command wrote itself. */
export const resultText = cva("result-text whitespace-pre-wrap");
