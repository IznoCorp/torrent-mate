// What the app build leaves out (`app-bundle.mjs`), on the real sources.
//
// WHAT MAKES THIS NON-VACUOUS. The leak check is read against the mock layer's own
// seam, so a needle that stopped matching the layer it names fails here.
import { describe, expect, it } from "vitest";
import mockSeam from "../mocks/index.ts?raw";
import { findLeaks, isLeftOut, leftOutModules } from "../../app-bundle.mjs";

describe("findLeaks", () => {
  it("finds the mock layer in its own seam", () => {
    expect(findLeaks([{ name: "file", text: mockSeam }]).map((leak) => leak.what)).toEqual(["the mock layer's fetch seam"]);
  });

  it("names the file each leak is in", () => {
    const found = findLeaks([
      { name: "clean.js", text: "export const app = 1;" },
      { name: "leaky.js", text: "throw new Error(`no mock route`);" },
    ]);
    expect(found).toEqual([{ file: "leaky.js", needle: "no mock route", what: "the mock layer's fetch seam" }]);
  });
});

describe("leftOutModules", () => {
  it("keeps a left-out module only when it renders a byte", () => {
    const modules = {
      "/repo/webui/design/src/mocks/state.ts": { renderedLength: 0 },
      "/repo/webui/design/src/mocks/index.ts": { renderedLength: 12 },
      "/repo/webui/design/src/app/shell.tsx": { renderedLength: 900 },
    };
    expect(leftOutModules(modules)).toEqual(["/repo/webui/design/src/mocks/index.ts"]);
  });

  it("does not take a longer name for the left-out directory", () => {
    expect(isLeftOut("/repo/webui/design/src/lib/mocks-free.ts")).toBe(false);
    expect(isLeftOut("/repo/webui/design/src/mocks/index.ts")).toBe(true);
  });
});
