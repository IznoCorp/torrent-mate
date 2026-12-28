// The rules' screens' own drawing: what the shared parts do not say.
import { cva } from "../../ui/cva";

/** A group of facts or controls of a rule, under its heading. */
export const ruleGroup = cva("rule-group flex flex-col gap-4");

/** The figures of what a rule proposes, over their act. */
export const ruleSummary = cva("rule-summary flex flex-col gap-4 rounded-3 border border-border bg-card p-6 text-4");

/** A title's two answers, side by side, each at the touch floor. */
export const matchFoot = cva("rule-match-foot mt-auto pt-3 flex flex-wrap gap-4 [&>*]:flex-1 [&>*]:min-h-[44px] [&>*]:mt-0");

/** A control beside its sentence: the switch never leaves the line it answers. */
export const ruleSwitchRow = cva("rule-switch flex items-center justify-between gap-6 text-4 [&>span]:min-w-0");

/** What was typed, and the button that asks for it: on one line while it fits. */
export const askRow = cva("rule-ask flex flex-wrap gap-4 [&>input]:flex-1 [&>input]:min-w-[180px] [&>button]:min-h-[44px]");
