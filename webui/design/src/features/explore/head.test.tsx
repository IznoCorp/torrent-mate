// The face of a studio or of a saga: white under a logo, the theme's own ground where there is none.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { Head } from "./parts";

/** The head as it is drawn, with a picture or none. */
function head(picture: string | null): string {
  return renderToStaticMarkup(createElement(Head, { name: "Grand Large", line: "", picture, shape: "studio" }));
}

describe("a studio's face", () => {
  it("stands on white under a logo, which is drawn dark on nothing", () => {
    expect(head("/logo.png")).toContain("bg-white");
  });

  it("is never a white block where no logo came", () => {
    const html = head(null);
    expect(html).toContain("GL");
    expect(html).not.toContain("bg-white");
  });
});
