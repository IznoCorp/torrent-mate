// What a command's panel says once it was launched (row 536 D19): the run it asked, in what state, and
// what the run wrote — as text, with a way to the run's own screen.
//
// WHAT MAKES THIS NON-VACUOUS. The view is drawn over each state of a run; the sentence of one state
// is never found in another's, and no escape or object repr can reach the output.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";

const sent = vi.hoisted(() => ({ answer: { state: "queued", uid: "run-42" } as unknown }));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: vi.fn(async () => sent.answer),
}));
vi.mock("../../lib/shell-doors", () => ({ toast: { show: vi.fn() }, panel: { redraw: vi.fn() }, dialog: undefined }));

import { sendRun } from "./action-verbs";
import { CommandOutcomeView, launchedRunQuery } from "./panel-outcome";

await i18next.changeLanguage("fr");

type Run = Parameters<typeof CommandOutcomeView>[0]["run"];
const run = (extra: object): Run => ({
  runUid: "run-42", trigger: "web", dryRun: false, startedAt: "2026-12-21T17:50:00Z", endedAt: null, outcome: "running",
  durationS: null, kind: "maintenance", command: "library-status", steps: [], error: null, optionsJson: "{}",
  outputTail: null, ...extra,
}) as unknown as Run;
const drawn = (value: Run, uid = "run-42") =>
  renderToStaticMarkup(createElement(CommandOutcomeView, { uid, run: value })).replaceAll("&#x27;", "'");

describe("a launched command's outcome", () => {
  it("says nothing until a run was asked", () => {
    expect(renderToStaticMarkup(createElement(CommandOutcomeView, { uid: null, run: undefined }))).toBe("");
  });

  it("says the ask left while the run is not read yet", () => {
    expect(drawn(undefined)).toContain("Demande envoyée"); // french-ok: the rendered words
  });

  it.each([
    ["queued", "En attente dans la file"], // french-ok: the rendered words
    ["running", "En cours"], // french-ok: the rendered words
    ["success", "Terminée"], // french-ok: the rendered words
    ["error", "Échouée"], // french-ok: the rendered words
    ["killed", "Interrompue"], // french-ok: the rendered words
  ])("%s is said as «%s», and only that", (outcome, sentence) => {
    const html = drawn(run({ outcome }));
    expect(html).toContain(sentence);
    for (const other of ["En attente dans la file", "En cours", "Terminée", "Échouée", "Interrompue"]) { // french-ok: the words
      if (other !== sentence) expect(html).not.toContain(other);
    }
  });

  it("links the run's own screen, whatever its state", () => {
    expect(drawn(run({ outcome: "queued" }))).toContain('data-run="run-42"');
    expect(drawn(undefined)).toContain('data-run="run-42"');
  });

  it("shows what the run wrote, and the error of one that failed", () => {
    const html = drawn(run({ outcome: "error", error: "disk offline", outputTail: "scanned 12 files\nthen it stopped" }));
    expect(html).toContain("scanned 12 files");
    expect(html).toContain("disk offline");
  });

  it("says a blank run was blank", () => {
    expect(drawn(run({ outcome: "success", dryRun: true }))).toContain("à blanc"); // french-ok: the rendered words
  });

  it("says a run that wrote nothing wrote nothing", () => {
    // french-ok: the rendered words
    expect(drawn(run({ outcome: "success", outputTail: "" }))).toContain("n'a rien écrit");
  });
});

describe("the ask keeps the run it named", () => {
  it("stores the uid under the command, and returns it", async () => {
    const stored: Record<string, unknown> = {};
    const client = {
      setQueryData: (key: unknown[], value: unknown) => { stored[JSON.stringify(key)] = value; },
      refetchQueries: async () => {},
    };

    const uid = await sendRun(client as never, "library-status", false);

    expect(uid).toBe("run-42");
    expect(stored[JSON.stringify(launchedRunQuery("library-status"))]).toEqual({ uid: "run-42", dry: false });
  });

  it("stores nothing when the server held no run for the ask", async () => {
    sent.answer = { state: "queued", uid: null };
    const stored: unknown[] = [];
    const client = { setQueryData: (...args: unknown[]) => stored.push(args), refetchQueries: async () => {} };

    expect(await sendRun(client as never, "library-status", true)).toBeNull();
    expect(stored).toEqual([]);
  });
});
