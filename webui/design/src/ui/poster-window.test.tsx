// A gallery of any length draws only what is near the screen.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { PosterWindow } from "./poster-window";

describe("a gallery of four hundred titles", () => {
  it("draws the head of the list, not the four hundred", () => {
    const html = renderToStaticMarkup(createElement(PosterWindow, {
      count: 400, question: "q", tileKey: String, tile: (index: number) => createElement("i", { "data-tile": index }),
    }));
    const drawn = html.match(/data-tile=/g)?.length ?? 0;
    expect(drawn).toBeGreaterThan(0);
    expect(drawn).toBeLessThan(40);
  });
});
