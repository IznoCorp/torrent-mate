// What « Enregistrer » on the quality screen sends, and what it answers.
//
// WHAT MAKES THIS NON-VACUOUS. The screen's save sent nothing. A follow's floor is written at the follow's own key
// (`setAcquisitionProfile`), never at a title crossed again; the general profile is saved by the pending
// edits' own save, and the answer is read off the edit: written, still waiting, or refused in the server's words.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../i18n";
import { fillPendingEditsDoor, type PendingEditsDoor, type WriteRefusal } from "./pending-edits-door";

const wire = vi.hoisted(() => ({
  sent: [] as { method: string; path: string; body: unknown }[],
  answer: undefined as unknown,
  failure: undefined as unknown,
}));
vi.mock("./query-client", () => ({
  HELD: Symbol.for("held"),
  read: vi.fn(),
  send: (method: string, path: string, body: unknown) => {
    wire.sent.push({ method, path, body });
    return wire.failure === undefined ? Promise.resolve(wire.answer) : Promise.reject(wire.failure);
  },
}));
vi.mock("./store-access", () => ({ useUiState: () => ({ scen: "" }) }));

const client = { refetchQueries: vi.fn(() => Promise.resolve()) };
const IDENTIFIER = "acquire:acquire.accepted_audio";

/** A stand-in for the pending edits: one edit, and what its save does to it. */
function door(after: {
  pending: boolean; refusal?: WriteRefusal; conflicted?: boolean; held?: boolean; thrown?: unknown;
}): PendingEditsDoor & { saves: number } {
  const state = { saved: false };
  const stand = {
    saves: 0,
    pending: () => (!state.saved || after.pending ? { value: ["VF", "VO"] } : undefined),
    file: vi.fn(),
    refusal: () => (state.saved ? after.refusal : undefined),
    conflicted: () => state.saved && after.conflicted === true,
    held: () => state.saved && after.held === true,
    waiting: () => 1,
    save: async () => {
      stand.saves += 1;
      state.saved = true;
      if (after.thrown !== undefined) throw after.thrown;
    },
    drop: vi.fn(),
    written: async () => undefined,
  };
  return stand;
}

beforeEach(async () => {
  wire.sent.length = 0;
  wire.answer = undefined;
  wire.failure = undefined;
  client.refetchQueries.mockClear();
  await i18next.changeLanguage("fr");
});

describe("saving a follow's own floor", () => {
  it("writes everything changed in one request at the follow's key, and answers the follow the server served", async () => {
    const { saveProfile } = await import("./own-quality");
    wire.answer = { title: "Dune", quality: "2160p", ownQuality: "1080p" };

    const answered = await saveProfile(client as never, "tmdb:438631",
      { floor: "1080p", subtitlesAccepted: true, override: { sources: ["BluRay"] } });

    expect(wire.sent).toEqual([{
      method: "PUT", path: "/api/v1/acquisition/followed/tmdb%3A438631/profile",
      body: { floor: "1080p", subtitlesAccepted: true, override: { sources: ["BluRay"] } },
    }]);
    expect(answered).toEqual({ kind: "saved", follow: wire.answer });
    expect(client.refetchQueries).toHaveBeenCalledTimes(1);
  });

  it("clears a part with the contract's own word for it, and leaves out what did not change", async () => {
    const { saveProfile } = await import("./own-quality");
    wire.answer = { title: "Dune" };

    await saveProfile(client as never, "tvdb:42", { floor: null });
    await saveProfile(client as never, "tvdb:42", { override: {} });

    expect(wire.sent.map((one) => one.body)).toEqual([{ floor: null }, { override: {} }]);
  });

  it("says a refusal in the server's code's words, and reads nothing again", async () => {
    const { saveProfile } = await import("./own-quality");
    wire.failure = { status: 403, code: "acquisition.not_requester" };

    const answered = await saveProfile(client as never, "tvdb:42", { floor: "720p" });

    expect(answered).toEqual({ kind: "refused", words: i18next.t("refusals.acquisition.not_requester") });
    expect(client.refetchQueries).not.toHaveBeenCalled();
  });

  it("says a server that broke down as such, never as a choice refused", async () => {
    const { saveProfile } = await import("./own-quality");
    wire.failure = { status: 502, title: "Bad Gateway" };

    expect(await saveProfile(client as never, "tvdb:42", { floor: "720p" }))
      .toEqual({ kind: "refused", words: i18next.t("refusals.internal") });
  });

  it("says a write the outbox holds as held, never as saved", async () => {
    const { saveProfile } = await import("./own-quality");
    wire.answer = Symbol.for("held");

    expect(await saveProfile(client as never, "tvdb:42", { floor: "720p" })).toEqual({ kind: "held" });
  });
});

describe("saving the general profile", () => {
  it("runs the pending edits' save and says it written once the edit is gone", async () => {
    const { saveGeneralProfile } = await import("./own-quality");
    const stand = door({ pending: false });
    fillPendingEditsDoor(stand);

    expect(await saveGeneralProfile([IDENTIFIER])).toEqual({ kind: "saved" });
    expect(stand.saves).toBe(1);
  });

  it("says a write kept until the network is back as waiting, never as saved", async () => {
    const { saveGeneralProfile } = await import("./own-quality");
    fillPendingEditsDoor(door({ pending: true, held: true }));

    expect(await saveGeneralProfile([IDENTIFIER])).toEqual({ kind: "waiting" });
  });

  it("says a file moved on disk under the edit as a conflict, which waiting would never resolve", async () => {
    const { saveGeneralProfile } = await import("./own-quality");
    fillPendingEditsDoor(door({ pending: true, conflicted: true }));

    expect(await saveGeneralProfile([IDENTIFIER])).toEqual({ kind: "conflict" });
  });

  it("says an edit left unsent beside a refused one as blocked, neither waiting nor a conflict", async () => {
    const { saveGeneralProfile } = await import("./own-quality");
    fillPendingEditsDoor(door({ pending: true }));

    expect(await saveGeneralProfile([IDENTIFIER])).toEqual({ kind: "blocked" });
  });

  it("answers a save that throws, so the screen's button is never left busy", async () => {
    const { saveGeneralProfile } = await import("./own-quality");
    fillPendingEditsDoor(door({ pending: true, thrown: new TypeError("not a request's failure") }));

    expect(await saveGeneralProfile([IDENTIFIER])).toEqual({ kind: "refused", words: i18next.t("refusals.internal") });
  });

  it("gives each outcome its own sentence, and sends a conflict to where it is resolved", async () => {
    const { generalProfileSaid } = await import("./own-quality");
    const said = (["saved", "waiting", "conflict", "blocked"] as const).map((kind) => generalProfileSaid({ kind }, false));

    expect(new Set(said).size).toBe(4);
    expect(said[2]).toContain(i18next.t("navigation.pages.cfg"));
    expect(said[3]).toContain(i18next.t("navigation.pages.cfg"));
    expect(generalProfileSaid({ kind: "refused", words: "the server's own words" }, true)).toBe("the server's own words");
  });

  it("says the restart the accepted audio alone leaves owed", async () => {
    const { generalProfileSaid } = await import("./own-quality");

    expect(generalProfileSaid({ kind: "saved" }, true)).toContain(i18next.t("screens.profile.restartOwed"));
    // THE REST IS READ AGAIN AT EACH PASS: no restart is asked for it.
    expect(generalProfileSaid({ kind: "saved" }, false)).not.toContain(i18next.t("screens.profile.restartOwed"));
  });

  it("says the configuration's refusal in its own words", async () => {
    const { saveGeneralProfile } = await import("./own-quality");
    fillPendingEditsDoor(door({
      pending: false,
      refusal: { status: 422, detail: "invalid", code: "configuration.invalid", params: { keys: ["acquire.accepted_audio"], codes: ["too_short"] } },
    }));

    expect(await saveGeneralProfile([IDENTIFIER])).toEqual({ kind: "refused", words: i18next.t("settings.invalidReasons.required") });
  });
});
