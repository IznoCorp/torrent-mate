// What the worker precaches (fcm-push DESIGN § 2.2's K5 note): the application, never the Firebase chunks a
// device loads only when it turns notifications on.
import { describe, expect, it } from "vitest";
import { shellBundles } from "../../worker-source.mjs";

const FIREBASE = "/repo/webui/design/node_modules/@firebase/messaging/dist/esm/index.esm.js";
const APPLICATION = "/repo/webui/design/src/app/shell.tsx";

/** One emitted chunk, as the bundler describes it. */
function chunk(fileName: string, moduleIds: string[], extra: { isEntry?: boolean; imports?: string[] } = {}) {
  return { type: "chunk" as const, fileName, moduleIds, isEntry: false, imports: [], ...extra };
}

describe("shellBundles", () => {
  it("holds the application's bundles and no Firebase chunk", () => {
    const bundle = {
      "vite/index.js": chunk("vite/index.js", [APPLICATION], { isEntry: true, imports: ["vite/shared.js"] }),
      "vite/shared.js": chunk("vite/shared.js", ["\0rolldown/runtime.js"]),
      "vite/index.esm.js": chunk("vite/index.esm.js", [FIREBASE]),
      "vite/idb.js": chunk("vite/idb.js", ["/repo/webui/design/node_modules/idb/build/index.js"]),
      "vite/index.css": { type: "asset" as const, fileName: "vite/index.css" },
    };
    expect(shellBundles(bundle)).toEqual(["/vite/index.css", "/vite/index.js", "/vite/shared.js"]);
  });

  it("stops the build when the application loads Firebase before a device asks", () => {
    const bundle = {
      "vite/index.js": chunk("vite/index.js", [APPLICATION], { isEntry: true, imports: ["vite/firebase.js"] }),
      "vite/firebase.js": chunk("vite/firebase.js", [FIREBASE]),
    };
    expect(() => shellBundles(bundle)).toThrow(/vite\/firebase\.js/);
  });
});
