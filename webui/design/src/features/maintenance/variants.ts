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

/** The acts on a whole show of « Épisodes hors catalogue », one under the other, never touching. */
export const showActs = cva("flex flex-col gap-3 mt-3");
