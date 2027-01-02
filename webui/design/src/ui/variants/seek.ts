// The seek bar's drawing: a track, its fill and knob, the bubble of a slide, and the two times under it.
import { cva } from "../cva";

export const seekBar = cva("relative h-[50px] touch-none select-none rounded-3", {
  variants: { disabled: { true: "cursor-default opacity-40", false: "cursor-pointer" } },
});

export const seekTrack = cva("absolute left-0 right-0 rounded-full overflow-hidden [background:color-mix(in_oklab,var(--color-foreground)_18%,transparent)]", {
  variants: { dragging: { true: "top-[12px] h-[8px]", false: "top-[13px] h-[6px]" } },
});

export const seekFill = cva("absolute inset-y-0 left-0", { variants: { cancel: { true: "bg-muted-foreground", false: "bg-primary" } } });

export const seekKnob = cva("absolute rounded-full", {
  variants: {
    dragging: { true: "top-[4px] w-[24px] h-[24px] ml-[-12px]", false: "top-[8px] w-[16px] h-[16px] ml-[-8px]" },
    cancel: { true: "bg-muted-foreground", false: "bg-primary" },
  },
});

export const seekBubble = cva(
  "absolute bottom-[46px] -translate-x-1/2 px-6 py-3 rounded-3 bg-foreground text-background text-center whitespace-nowrap " +
    "shadow-lg pointer-events-none [&>b]:block [&>b]:text-7 [&>b]:leading-[1.15] [&>small]:block [&>small]:text-3",
);

export const seekTimes = cva("absolute bottom-[3px] text-3 text-muted-foreground tabular-nums", {
  variants: { end: { true: "right-0", false: "left-0" } },
  defaultVariants: { end: false },
});
