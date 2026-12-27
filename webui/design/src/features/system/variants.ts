// What the machine's page draws with, where the shared primitives do not fit.
//
// A passage's row is the shared fact row (`ui/fact-rows.tsx`): its outcome is
// the chip at the row's end, and the row is the control that opens the passage.
import { cva } from "../../ui/cva";

/** The name of what the watch block checks, above its sentences. */
export const watchSubject = cva("wsubject m-0 text-3 font-bold");

/** What a tap on the watch block's button does, above it. */
export const watchEffect = cva("weffect mx-0 mt-3 mb-0 text-3 leading-[1.45] text-muted-foreground");

/** A passage's head: how it ended, what started it, how long it took. */
export const runSummary = cva("flex flex-wrap items-baseline gap-3 text-3 text-muted-foreground");

/**
 * The head's facts, in one line of text beside the outcome, or on the line below it when the two do not fit.
 *
 * A FLOOR, NOT ZERO: a passage's late outcome is a sentence (row 904), and at phone width a facts column allowed to
 * shrink to nothing was squeezed beside it until its words ran off the screen. With a floor the row wraps instead,
 * the outcome alone on its line and the facts below; on a desktop the two still share one line.
 */
export const runFacts = cva("flex-1 min-w-[192px]");

/** A fact that is a time or a measure: it wraps whole. */
export const runFact = cva("whitespace-nowrap");

/** The medium a passage is about: a release's name has no space to break at, so it breaks anywhere. */
export const runSubject = cva("h2 text-3 font-bold m-0 text-foreground [overflow-wrap:anywhere]");

/** One step of a passage: its name and status, then its counts and its reasons. */
export const runStep = cva("flex flex-col gap-2 py-4 px-5 border-b border-border last:border-b-0 bg-card");

/** A step's name beside its status. */
export const runStepHead = cva("flex items-baseline justify-between gap-3 text-3 text-foreground");

/** A step's counts, composed in words. */
export const runStepCounts = cva("text-2 text-foreground");

/** The copy a passage makes, under the step that makes it: its lines and its bar, one under the other. */
export const runFilingBlock = cva("flex flex-col gap-2 text-2 text-foreground");

/** One line of the copy a passage makes; a folder's name has no space to break at, so it breaks anywhere. */
export const runFiling = cva("block tabular-nums [overflow-wrap:anywhere]");

/** One recorded reason — data shown as it was written, and allowed to break. */
// A LINE BREAKS BETWEEN WORDS; only a word longer than the line — a file name, a path — breaks inside.
export const runReason = cva("text-1 font-mono text-muted-foreground wrap-anywhere");

/** The error a failed passage recorded, drawn whole. */
export const runError = cva("text-2 font-mono text-danger-text wrap-anywhere");

/**
 * A heading with what it heads, inside one section of a page: the page's body
 * spaces its own children, and a section that wraps several keeps that rhythm.
 */
export const headedGroup = cva("flex flex-col gap-7");
