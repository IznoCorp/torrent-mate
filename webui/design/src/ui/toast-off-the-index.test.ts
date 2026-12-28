// A message is never drawn over the scroll index: « Trié par A → Z » covered its last letters.
//
// NOTHING IS LAID OUT HERE, so what is held is the arithmetic: the message ends further in than the rail reaches,
// under the very name the rail is drawn with.
import { describe, expect, it } from "vitest";
import railSource from "./scroll-index.tsx?raw";
import { indexTrack, messageHost } from "./variants";

const INDEXED = "[:root:has([data-part=scroll-index])_&]:";

describe("a message over a list with a scroll index", () => {
  it.each(["bottom", "top"] as const)("ends before the rail's band, placed at the %s", (edge) => {
    const band = Number(/w-\[(\d+)px\]/.exec(indexTrack())?.[1]);
    const classes = messageHost({ edge, shown: true }).split(" ");
    const end = classes.find((one) => one.startsWith(`${INDEXED}right-`));
    expect(Number(/(\d+)px/.exec(end ?? "")?.[1])).toBeGreaterThan(band);
    // ON A DESKTOP the message is centred on the column: it gives up the band at both ends.
    const wide = classes.find((one) => one.startsWith(`desk:${INDEXED}max-w-`));
    expect(Number(/-(\d+)px\)/.exec(wide ?? "")?.[1])).toBeGreaterThan(2 * band);
  });

  it("knows the rail by the name it is drawn with", () => {
    expect(railSource).toContain('data-part="scroll-index"');
  });
});
