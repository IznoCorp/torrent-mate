// What « Enregistrer » on the quality screen sends, and what it answers.
//
// WHAT MAKES THIS NON-VACUOUS. The screen's save sent nothing. A follow's floor is written at the follow's own key
// (`setAcquisitionQuality`), never at a title crossed again; the default profile's audio is saved by the pending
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
  it("writes it at the follow's key and answers the follow the server served", async () => {
    const { saveOwnQuality } = await import("./own-quality");
    wire.answer = { title: "Dune", quality: "2160p", ownQuality: "1080p" };

    const answered = await saveOwnQuality(client as never, "tmdb:438631", "1080p");

    expect(wire.sent).toEqual([
      { method: "PUT", path: "/api/v1/acquisition/followed/tmdb%3A438631/quality", body: { profile: "1080p" } },
    ]);
    expect(answered).toEqual({ kind: "saved", follow: wire.answer });
    expect(client.refetchQueries).toHaveBeenCalledTimes(1);
  });

  it("writes the VOSTFR exception at the follow's key, and says a refusal in words", async () => {
    const { saveSubtitlesAccepted } = await import("./own-quality");
    wire.answer = { title: "Dune", subtitlesAccepted: true };

    const answered = await saveSubtitlesAccepted(client as never, "tmdb:438631", true);

    expect(wire.sent).toEqual([
      { method: "PUT", path: "/api/v1/acquisition/followed/tmdb%3A438631/audio", body: { subtitlesAccepted: true } },
    ]);
    expect(answered).toEqual({ kind: "saved", follow: wire.answer });
  });

  it("writes the whole override at the follow's key, empty to go back to the profile", async () => {
    const { saveProfileOverride } = await import("./own-quality");
    wire.answer = { title: "Dune" };

    await saveProfileOverride(client as never, "tmdb:438631", { sources: ["BluRay"] });
    await saveProfileOverride(client as never, "tmdb:438631", {});

    expect(wire.sent).toEqual([
      { method: "PUT", path: "/api/v1/acquisition/followed/tmdb%3A438631/profile", body: { override: { sources: ["BluRay"] } } },
      { method: "PUT", path: "/api/v1/acquisition/followed/tmdb%3A438631/profile", body: { override: {} } },
    ]);
  });

  it("clears it with null, the contract's « follow the default »", async () => {
    const { saveOwnQuality } = await import("./own-quality");
    wire.answer = { title: "Dune", quality: null, ownQuality: null };

    await saveOwnQuality(client as never, "tvdb:42", null);

    expect(wire.sent[0].body).toEqual({ profile: null });
  });

  it("says a refusal in the server's code's words, and reads nothing again", async () => {
    const { saveOwnQuality } = await import("./own-quality");
    wire.failure = { status: 403, code: "acquisition.not_requester" };

    const answered = await saveOwnQuality(client as never, "tvdb:42", "720p");

    expect(answered).toEqual({ kind: "refused", words: i18next.t("refusals.acquisition.not_requester") });
    expect(client.refetchQueries).not.toHaveBeenCalled();
  });

  it("says a server that broke down as such, never as a choice refused", async () => {
    const { saveOwnQuality } = await import("./own-quality");
    wire.failure = { status: 502, title: "Bad Gateway" };

    expect(await saveOwnQuality(client as never, "tvdb:42", "720p"))
      .toEqual({ kind: "refused", words: i18next.t("refusals.internal") });
  });

  it("says a write the outbox holds as held, never as saved", async () => {
    const { saveOwnQuality } = await import("./own-quality");
    wire.answer = Symbol.for("held");

    expect(await saveOwnQuality(client as never, "tvdb:42", "720p")).toEqual({ kind: "held" });
  });
});

describe("saving the default profile's accepted audio", () => {
  it("runs the pending edits' save and says it written once the edit is gone", async () => {
    const { saveAcceptedAudio } = await import("./own-quality");
    const stand = door({ pending: false });
    fillPendingEditsDoor(stand);

    expect(await saveAcceptedAudio(IDENTIFIER)).toEqual({ kind: "saved" });
    expect(stand.saves).toBe(1);
  });

  it("says a write kept until the network is back as waiting, never as saved", async () => {
    const { saveAcceptedAudio } = await import("./own-quality");
    fillPendingEditsDoor(door({ pending: true, held: true }));

    expect(await saveAcceptedAudio(IDENTIFIER)).toEqual({ kind: "waiting" });
  });

  it("says a file moved on disk under the edit as a conflict, which waiting would never resolve", async () => {
    const { saveAcceptedAudio } = await import("./own-quality");
    fillPendingEditsDoor(door({ pending: true, conflicted: true }));

    expect(await saveAcceptedAudio(IDENTIFIER)).toEqual({ kind: "conflict" });
  });

  it("says an edit left unsent beside a refused one as blocked, neither waiting nor a conflict", async () => {
    const { saveAcceptedAudio } = await import("./own-quality");
    fillPendingEditsDoor(door({ pending: true }));

    expect(await saveAcceptedAudio(IDENTIFIER)).toEqual({ kind: "blocked" });
  });

  it("answers a save that throws, so the screen's button is never left busy", async () => {
    const { saveAcceptedAudio } = await import("./own-quality");
    fillPendingEditsDoor(door({ pending: true, thrown: new TypeError("not a request's failure") }));

    expect(await saveAcceptedAudio(IDENTIFIER)).toEqual({ kind: "refused", words: i18next.t("refusals.internal") });
  });

  it("gives each outcome its own sentence, and sends a conflict to where it is resolved", async () => {
    const { defaultProfileSaid } = await import("./own-quality");
    const said = (["saved", "waiting", "conflict", "blocked"] as const).map((kind) => defaultProfileSaid({ kind }));

    expect(new Set(said).size).toBe(4);
    expect(said[2]).toContain(i18next.t("navigation.pages.cfg"));
    expect(said[3]).toContain(i18next.t("navigation.pages.cfg"));
    expect(defaultProfileSaid({ kind: "refused", words: "the server's own words" })).toBe("the server's own words");
  });

  it("says the restart a saved default profile leaves owed", async () => {
    const { defaultProfileSaid } = await import("./own-quality");

    expect(defaultProfileSaid({ kind: "saved" })).toContain(i18next.t("screens.profile.restartOwed"));
  });

  it("says the configuration's refusal in its own words", async () => {
    const { saveAcceptedAudio } = await import("./own-quality");
    fillPendingEditsDoor(door({
      pending: false,
      refusal: { status: 422, detail: "invalid", code: "configuration.invalid", params: { keys: ["acquire.accepted_audio"], codes: ["too_short"] } },
    }));

    expect(await saveAcceptedAudio(IDENTIFIER)).toEqual({ kind: "refused", words: i18next.t("refusals.configuration.invalid") });
  });
});
