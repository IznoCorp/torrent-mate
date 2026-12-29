// « Retirer de qBittorrent ? » keeps the files unless the box is ticked, and says what ticking it deletes
// (journeys 2026-12-25).
//
// WHAT MAKES THIS NON-VACUOUS. The box « Supprimer les fichiers » opened TICKED over a body that named no
// file and no size, and said nothing of what the server keeps whatever the box reads: a confirmation deleted
// a download nobody had been shown. The dialog is read from what `dialog.open` is handed, and the removal
// from what the confirming action sends.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";
import "../../lib/unit-words";
import DOWNLOADS from "../../mocks/seeds/downloads.json";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { Download } from "./queries";
import { openRemoveConfirm } from "./remove-verb";

const [seeded] = DOWNLOADS as unknown as Download[];
const entry: Download = { ...seeded, name: "Yannick.2023.FRENCH.1080p.WEB.x264", sizeBytes: 8_200_000_000, crossSeed: null };

const shown = vi.hoisted(() => ({ dialogs: [] as unknown[], sent: [] as unknown[], downloads: [] as unknown[] }));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  dialog: { open: (descriptor: unknown) => shown.dialogs.push(descriptor) },
  toast: { show: () => undefined },
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async (_method: string, _address: string, body: unknown) => {
    shown.sent.push(body);
    return undefined;
  },
  sharedQueryClient: {
    ensureQueryData: ({ queryKey }: { queryKey: string[] }) => Promise.resolve(
      queryKey[0].endsWith("downloads") ? { downloads: shown.downloads } : { items: [] },
    ),
    invalidateQueries: () => undefined,
  },
}));

// THE SENTENCES, WRITTEN OUT: reading them from the catalogue would make the test agree with the code.
const SIZE = "7,6 Gio"; // french-ok: the entry's size, as the interface writes it
const KEPT_RULE = "le serveur garde les fichiers rangés dans la médiathèque"; // french-ok: what the server keeps

/** Opens the confirmation over an entry and hands it back. */
async function confirmation(over: Partial<Download> = {}): Promise<DialogDescriptor> {
  shown.downloads = [{ ...entry, ...over }];
  openRemoveConfirm(entry.infoHash, entry.tracker ?? "");
  await new Promise((done) => setTimeout(done, 0));
  return shown.dialogs[0] as DialogDescriptor;
}

describe("the removal's files box", () => {
  beforeEach(async () => {
    await i18next.changeLanguage("fr");
    shown.dialogs = [];
    shown.sent = [];
  });

  it("opens unticked", async () => {
    const box = (await confirmation()).body.find((block) => block.type === "check");

    expect(box).toMatchObject({ type: "check", checked: false });
  });

  it("names what ticking it deletes, with its size, and what the server keeps all the same", async () => {
    const dialog = await confirmation();
    const sentences = dialog.body.flatMap((block) =>
      block.type === "paragraph" ? [block.runs.map((run) => run.text).join("")] : []);

    expect(sentences).toContain(`${entry.name} — ${SIZE}`);
    expect(JSON.stringify(dialog.body)).toContain(KEPT_RULE);
  });

  it("says that the torrent is not the film asked for, and nothing of it otherwise", async () => {
    const other = i18next.t("screens.torrents.notAsked", { asked: "Avatar 5" });

    expect(JSON.stringify((await confirmation({ kind: "movie", askedFor: "Avatar 5" })).body)).toContain(other);
    shown.dialogs = [];
    expect(JSON.stringify((await confirmation()).body)).not.toContain(i18next.t("screens.torrents.notAsked", { asked: "" }).slice(0, 20));
  });

  it("names it in a paragraph, which wraps, never in a manifest row", async () => {
    // A release name is one long word (« Yannick.2023.FRENCH.1080p.WEB.x264 »): a manifest row holds a short
    // label on one line beside its figure, and the name ran past the dialog's edge at phone width
    // (`responsive.py` and the audit's horizontal overflow, torrent-mate#1538).
    const dialog = await confirmation();

    expect(dialog.body.filter((block) => block.type === "manifest")).toEqual([]);
  });

  it("keeps the files when confirmed as it opens, and deletes them only once the box is ticked", async () => {
    const untouched = await confirmation();
    untouched.actions[0].run?.();
    await new Promise((done) => setTimeout(done, 0));

    shown.dialogs = [];
    const ticked = await confirmation();
    const box = ticked.body.find((block) => block.type === "check");
    if (box?.type === "check") box.toggle(true);
    ticked.actions[0].run?.();
    await new Promise((done) => setTimeout(done, 0));

    expect(shown.sent).toEqual([{ deleteFiles: false }, { deleteFiles: true }]);
  });
});
