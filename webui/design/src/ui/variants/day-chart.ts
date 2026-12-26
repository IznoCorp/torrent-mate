// THE DAY CHART — two volumes a day, one drawn up and the other down from one base line.
//
// ONE SCALE FOR BOTH HALVES, so a tall bar is a large volume whichever way it goes. The direction tells
// the two apart as well as the tone does, for a reader who does not see the tones.
import { cva } from "../cva";

/** The chart: its columns side by side, sharing the width whatever their number. */
export const dayChart = cva("daychart flex items-stretch h-[128px]");

/**
 * One day's column, a button: a finger or a key on it says the day's figures under the chart.
 *
 * The whole height answers, not the bar: a small day is as easy to reach as a large one.
 */
export const dayChartColumn = cva(
  "daycol flex-1 min-w-0 flex flex-col py-0 px-[1px] [border:0] rounded-1 cursor-pointer " +
    "focus-visible:outline-2 focus-visible:outline-primary",
  {
    variants: { selected: { true: "bg-muted", false: "bg-transparent" } },
    defaultVariants: { selected: false },
  },
);

/** Half a column: the bar stands on the base line the two halves share. */
export const dayChartHalf = cva("dayhalf flex-1 min-h-0 flex", {
  variants: { side: { up: "items-end border-b border-muted-foreground", down: "items-start" } },
  defaultVariants: { side: "up" },
});

/** A bar; its height is the data, set by who draws it. `faint`: its figure is a minimum. */
export const dayChartBar = cva("daybar block w-full", {
  variants: {
    tone: { info: "bg-info rounded-t-1", waiting: "bg-waiting rounded-b-1" },
    faint: { true: "opacity-50", false: "" },
  },
  defaultVariants: { tone: "info", faint: false },
});

/** A day nothing measures: a dashed ghost in the place of a bar, never an empty column that reads as zero. */
export const dayChartGhost = cva("dayghost block w-full h-[10px] rounded-1 [border:1px_dashed_var(--color-muted-foreground)]");

/** The two ends of the period, under the chart. */
export const dayChartEnds = cva("dayends flex justify-between gap-6 mt-2 text-2 text-muted-foreground");

/** The selected day's sentence, under the chart; two lines' room, so choosing another day moves nothing. */
export const dayChartReading = cva("dayread mt-4 mx-0 mb-5 min-h-[2.9em] text-3 leading-[1.45]");
