// « Ce n'est pas un média » says held, refused and failed — for the filing and for its undo.
//
// WHAT MAKES THIS NON-VACUOUS. The filing and its « Annuler » each end four ways. A held filing is
// not offered an undo (the folder has not moved); a held, refused or failed undo says so instead of
// reading the lists again as if the folder were back. Each verb is RUN as the tap runs it.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../lib/unit-words";
import type { FolderPart } from "../../lib/staged-removal";

interface Choice {
  meta?: string;
  blocs?: { type: string; text?: string; actions?: { target: Record<string, string> }[] }[];
}

interface Shown {
  message: string;
  undo?: () => void;
}

const shown: Shown[] = [];
const producers = new Map<string, { produce: (subject?: string) => Choice | null }>();
// The cards the queue serves when the choice opens.
let queued: unknown[] = [];
// The journeys that share the folder, as the choice read them.
let parts: FolderPart[] = [];
// Whether the folder holds files of accounts this one does not see.
let others = false;
// What the account may do.
let rights = ["pipeline.control"];
/** What each write carried. */
const bodies: unknown[] = [];
const verbs = new Map<string, (value: string, element?: HTMLElement) => void>();
const invalidated: unknown[] = [];
const waiting: unknown[][] = [];
const HELD_ANSWER = Symbol.for("test-held");
const sends: unknown[] = [];
// Every write's method and address, in the order sent.
const addressed: string[] = [];

vi.mock("../../lib/query-client", () => ({
  HELD: Symbol.for("test-held"),
  send: async (method: string, path: string, body: unknown) => {
    bodies.push(body);
    addressed.push(`${method} ${path}`);
    const next = sends.shift();
    if (next instanceof Error || (typeof next === "object" && next !== null && "status" in next)) throw next;
    return next;
  },
  read: async () => [],
  isRequestFailure: (failure: unknown) => typeof failure === "object" && failure !== null && "status" in failure,
  sharedQueryClient: {
    invalidateQueries: async (filters: unknown) => void invalidated.push(filters),
    getQueryData: (key: string[]) => (key[2] === "shared" ? { label: "Owl", journeys: others ? [] : parts.map((one) => one.journeyId), parts, others } : [{ name: "Docs" }]),
    getQueriesData: () => [[[], { arrivals: queued }]],
  },
}));
vi.mock("../../lib/account", () => ({ heldRights: () => ({ holds: (right: string) => rights.includes(right) }) }));
vi.mock("../../lib/queued-acts", () => ({ sayQueued: (...said: unknown[]) => void waiting.push(said) }));
vi.mock("../../lib/shell-doors", () => ({
  toast: { show: (toast: Shown) => shown.push(toast) },
  panel: { close: () => undefined, isOpen: () => false, produce: () => undefined },
  bridge: { rewind: () => undefined },
  icons: {},
}));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string, element?: HTMLElement) => void) => void verbs.set(name, run),
}));
vi.mock("../../ui/panel/contract", () => ({
  CHOICES_STAND: "",
  registerProducer: (name: string, producer: { produce: (subject?: string) => Choice | null }) =>
    void producers.set(name, producer),
}));

await import("./not-media-verb");

const REFUSED = { status: 403, title: "no", code: "auth.forbidden" };
// The filing's answer: the medium's id where it was filed, which no folder name composes (row 106).
const FILED = { ok: true, destination: "Docs", mediaId: "5f1e0c3a9b2d4e67" };

// The tapped choice: it carries the staged medium it files, an id no folder name spells, so a verb
// that addressed the folder instead falls here (review of torrent-mate#989, finding 2).
const STAGED = "9c4d2e1f7a3b5c60";
const CHOICE = { dataset: { stagedMedium: STAGED } } as unknown as HTMLElement;

/** Files one folder as the tap does and lets the detached promise settle. */
async function reclassify(): Promise<void> {
  verbs.get("reclassify")?.("Folder|Docs", CHOICE);
  await settle();
}

/** Lets the detached promises settle. */
const settle = () => new Promise((done) => setTimeout(done, 20));

/**
 * Files one folder successfully and runs the undo the toast offers.
 *
 * @param ended How the undo's own write ends.
 */
async function undo(ended: unknown): Promise<void> {
  sends.push(FILED, ended);
  await reclassify();
  invalidated.length = 0;
  shown.pop()?.undo?.();
  await settle();
}

describe("« ce n'est pas un média »", () => {
  beforeEach(() => {
    shown.length = 0;
    invalidated.length = 0;
    sends.length = 0;
    addressed.length = 0;
    bodies.length = 0;
    parts = [];
    others = false;
    waiting.length = 0;
  });

  it("says a filing a run holds waits its turn, and offers no undo of what is not done", async () => {
    sends.push({ act: "a1" });
    await reclassify();
    expect(waiting).toEqual([["reclassify_staged", "Folder", "a1"]]);
    expect(shown).toEqual([]);
  });

  it("says an undo a run holds waits its turn, never that the folder is back", async () => {
    await undo({ act: "a2" });
    expect(waiting).toEqual([["restore_reclassified", "Folder", "a2"]]);
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("message.undoUnderWay")]);
    expect(invalidated).toEqual([]);
  });

  it("says a held filing is held and offers no undo", async () => {
    sends.push(HELD_ANSWER);
    await reclassify();
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("verbs.acquisition.held")]);
    expect(shown[0].undo).toBeUndefined();
    expect(invalidated).toEqual([]);
  });

  it("says another release is searched when a follow asked for the folder's, and only then", () => {
    const further = i18next.t("verbs.acquisition.abandon.bodyFollow").trim();
    const meta = () => producers.get("not-media")?.produce(`${STAGED}|Folder`)?.meta;
    queued = [{ mediaId: STAGED, requester: { via: "follow" } }];
    expect(meta()).toContain(further);
    queued = [{ mediaId: STAGED, requester: { via: "follow" }, replacing: true }];
    expect(meta()).not.toContain(further);
    queued = [{ mediaId: "another", requester: { via: "follow" } }, { mediaId: STAGED, requester: null }];
    expect(meta()).not.toContain(further);
  });

  it("says a refused filing is refused", async () => {
    sends.push(REFUSED);
    await reclassify();
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("verbs.acquisition.refused")]);
    expect(invalidated).toEqual([]);
  });

  // ANOTHER PERSON DEALT WITH THE FOLDER FIRST: « ce média est inconnu » spoke of a provider, and the card stayed.
  // The answer does not say whether it was set aside or identified and filed, so neither is claimed.
  it("says a folder already dealt with is, and reads the lists again", async () => {
    sends.push({ status: 404, title: "gone", code: "media.not_found" });
    await reclassify();
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("acts.alreadyDone.sorted")]);
    expect(invalidated).toHaveLength(4);
  });

  it("says an undo already done is, and reads the lists again", async () => {
    await undo({ status: 404, title: "gone", code: "media.not_found" });
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("message.undoUnderWay"), i18next.t("acts.alreadyDone.restored")]);
    // Nothing is left to undo: no button.
    expect(shown.at(-1)?.undo).toBeUndefined();
    expect(invalidated).toHaveLength(4);
  });

  it("words a network error on the filing as failed", async () => {
    sends.push(new TypeError("network down"));
    await reclassify();
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("verbs.acquisition.failed")]);
  });

  it("reads the lists again once the filing is done, and its undo is offered", async () => {
    sends.push({ destination: "Docs" });
    await reclassify();
    expect(shown[0].undo).toBeTypeOf("function");
    // Its question is one of them: left as read, the screen would ask it again.
    expect(invalidated).toHaveLength(4);
    expect(invalidated).toContainEqual({ queryKey: ["/api/v1/decisions/"] });
  });

  it("says a held undo is held and reads nothing again", async () => {
    await undo(HELD_ANSWER);
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("message.undoUnderWay"), i18next.t("verbs.acquisition.held")]);
    expect(invalidated).toEqual([]);
  });

  it("says a refused undo is refused and reads nothing again", async () => {
    await undo(REFUSED);
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("message.undoUnderWay"), i18next.t("verbs.acquisition.refused")]);
    // The folder is still filed: the undo is offered again.
    expect(shown.at(-1)?.undo).toBeTypeOf("function");
    expect(invalidated).toEqual([]);
  });

  it("words a network error on the undo as failed and reads nothing again", async () => {
    await undo(new TypeError("network down"));
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("message.undoUnderWay"), i18next.t("verbs.acquisition.failed")]);
    expect(invalidated).toEqual([]);
  });

  it("reads the lists again once the undo is done", async () => {
    await undo({});
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("message.undoUnderWay"), i18next.t("verbs.acquisition.reclassifyUndone", { title: "Folder" })]);
    expect(invalidated).toHaveLength(4);
  });

  it("undoes the filing at the address its answer named, never the folder's old one", async () => {
    await undo({});
    expect(addressed).toEqual([
      `POST /api/v1/staging/media/${STAGED}/reclassify`,
      `DELETE /api/v1/staging/media/${FILED.mediaId}/reclassify`,
    ]);
  });

  it("sends no undo when the filing named no medium, and says it failed", async () => {
    sends.push({ ok: true, destination: "Docs" });
    await reclassify();
    invalidated.length = 0;
    shown.pop()?.undo?.();
    await settle();
    expect(addressed).toEqual([`POST /api/v1/staging/media/${STAGED}/reclassify`]);
    expect(shown.map((toast) => toast.message)).toEqual([i18next.t("message.undoUnderWay"), i18next.t("verbs.acquisition.failed")]);
    expect(invalidated).toEqual([]);
  });

  it("offers each season that shares the folder its own destinations, and says what stays in doubt", () => {
    parts = [
      { journeyId: "j4", label: "Owl · S04E01", staying: ["Season 04/Bonus.srt"] },
      { journeyId: "j5", label: "Owl · S05E01", staying: [] },
    ];
    const choice = producers.get("not-media")?.produce(`${STAGED}|Folder`);

    expect(choice?.meta).toContain(i18next.t("panels.notMedia.metaShared", { folder: "Folder" }));
    const words = choice?.blocs?.map((one) => one.text ?? one.actions?.map((act) => act.target["journey-id"]).join());
    expect(words).toEqual(["Owl · S04E01", expect.stringContaining("Bonus.srt"), "j4", "Owl · S05E01", "j5",
      i18next.t("panels.notMedia.whole", { label: "Owl" }), ""]);
  });

  it.each([[1, "metaOthers"], [0, "metaOthersOnly"]] as const)(
    "offers %i season of this account's, never the whole, of a folder that holds files of others",
    (mine, meta) => {
      others = true;
      parts = [{ journeyId: "j4", label: "Owl · S04E01", staying: [] }].slice(0, mine);
      const choice = producers.get("not-media")?.produce(`${STAGED}|Folder`);

      expect(choice?.meta).toBe(i18next.t(`panels.notMedia.${meta}`, { folder: "Folder" }));
      const carried = choice?.blocs?.flatMap((one) => one.actions ?? []).map((act) => act.target["journey-id"]);
      expect(carried).toEqual(["j4"].slice(0, mine));
    },
  );

  it("files the season chosen, named, and says it by what it is", async () => {
    parts = [{ journeyId: "j4", label: "Owl · S04E01", staying: [] }];
    sends.push(FILED);
    verbs.get("reclassify")?.("Folder|Docs", { dataset: { ...CHOICE.dataset, journeyId: "j4" } } as unknown as HTMLElement);
    await settle();

    expect(bodies).toEqual([{ destination: "Docs", journeyId: "j4" }]);
    expect(shown[0].message).toContain("Owl · S04E01");
  });

  it("files the whole of a shared folder with every season it was shown to hold", async () => {
    parts = [{ journeyId: "j4", label: "Owl · S04E01", staying: [] }, { journeyId: "j5", label: "Owl · S05E01", staying: [] }];
    sends.push(FILED);
    await reclassify();
    expect(bodies).toEqual([{ destination: "Docs", journeys: ["j4", "j5"] }]);
  });

  it("names no season where the folder is one journey's", async () => {
    sends.push(FILED);
    await reclassify();
    expect(bodies).toEqual([{ destination: "Docs" }]);
  });

  it("says what an undo could not bring back, and offers it again", async () => {
    await undo({ ok: true, left: ["a.srt", "b.srt"] });
    expect(shown.at(-1)?.message).toBe(i18next.t("verbs.acquisition.reclassifyPartUndone", { title: "Folder", count: 2 }));
    expect(shown.at(-1)?.undo).toBeTypeOf("function");
    expect(invalidated).toHaveLength(4);
  });
});

describe("the choice left open", () => {
  it("has nothing left to offer once the right to decide for the pipeline is gone", () => {
    // ITS PANEL CLOSES ON NOTHING TO DRAW: it went on offering destinations the server refused.
    const choice = () => producers.get("not-media")?.produce(`${STAGED}|Folder`);
    expect(choice()).not.toBeNull();
    rights = [];
    expect(choice()).toBeNull();
    rights = ["pipeline.control"];
  });
});
