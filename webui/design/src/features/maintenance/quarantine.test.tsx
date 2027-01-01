// The quarantine in Maintenance: every entry with its size and its origin, and the chosen ones deleted once confirmed.
//
// WHAT MAKES THIS NON-VACUOUS. The act runs over the mock layer's own routes, so what is read after it is what is left.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import type { DialogDescriptor } from "../../ui/dialog/contract";
import type { QuarantinedEntry } from "./quarantine-act";

const seen = vi.hoisted(() => ({
  opened: [] as unknown[], toasts: [] as string[], sent: [] as unknown[], answer: undefined as unknown, may: true, lacks: "",
}));

vi.mock("../../lib/shell-doors", () => ({
  icons: {}, redraw: () => undefined, bridge: { back: () => undefined },
  dialog: { open: (descriptor: unknown) => seen.opened.push(descriptor) },
  toast: { show: ({ message }: { message: string }) => seen.toasts.push(message.replace(/\u00a0/g, " ")), hide: () => undefined },
}));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: (right: string) => seen.may && right !== seen.lacks }) }));
vi.mock("../../lib/query-client", async (original) => ({
  ...(await original<typeof import("../../lib/query-client")>()),
  send: async (method: string, address: string, body: unknown) => {
    seen.sent.push([method, address, body]);
    if (seen.answer instanceof Error || (seen.answer as { status?: number } | undefined)?.status !== undefined) throw seen.answer;
    return seen.answer;
  },
}));

const { QuarantineSection } = await import("./quarantine");
const { askToEmpty, askToReturn } = await import("./quarantine-act");

const entry = (id: string, over: Partial<QuarantinedEntry> = {}): QuarantinedEntry => ({
  id, title: id, origin: `001-MOVIES/${id}`, setAsideAt: 1786190400, sizeBytes: 2 ** 30, files: 3, state: `state-${id}`, kept: null, deletionQueued: false, returnQueued: false, former: false, verticalTrailer: false, ...over,
});

/** The section as drawn over what the quarantine answered. */
function drawn(entries: QuarantinedEntry[], disksAway: string[] = []): string {
  const client = new QueryClient();
  client.setQueryData(["/api/v1/staging/quarantine"], { entries, disksAway });
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(QuarantineSection))).replace(/\u00a0/g, " ");
}

/** Asks for the entries, then confirms. */
async function empty(entries: QuarantinedEntry[]): Promise<void> {
  askToEmpty(entries);
  await (seen.opened[0] as DialogDescriptor).actions[0].run!();
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  seen.opened.length = seen.toasts.length = seen.sent.length = 0;
  [seen.answer, seen.may, seen.lacks] = [undefined, true, ""];
});

describe("what the quarantine holds", () => {
  it("lists each entry with its size, its files and where it came from, and nothing chosen", () => {
    const html = drawn([entry("Heat (1995)"), entry("Release", { origin: null, setAsideAt: null })]);

    expect(html).toContain("Heat (1995)");
    expect(html).toContain("1,0 Gio, 3 fichiers");
    expect(html).toContain("venait de 001-MOVIES/Heat (1995)");
    expect(html).toContain("origine inconnue");
    expect(html).not.toContain('aria-checked="true"');
    expect(html).toMatch(/data-part="quarantine\/delete"[^>]*disabled/);
  });

  it("says why an entry a torrent needs stays, and does not let it be chosen", () => {
    const html = drawn([entry("Seeding", { kept: "torrent_held" })]);

    expect(html).toContain("Un torrent du client a ses fichiers dans ce dossier"); // french-ok: the words of the catalogue
    expect(html).toMatch(/data-part="quarantine\/entry"[^>]*disabled/);
    expect(html).not.toContain("quarantine/delete");
  });

  it("says a deletion that waits its turn, and does not let the entry be chosen again", () => {
    const html = drawn([entry("Waiting", { deletionQueued: true }), entry("Heat (1995)")]);

    expect(html).toContain("Sa suppression est en file"); // french-ok: the words of the catalogue
    expect(html).toMatch(/data-fact="Waiting"[^>]*aria-checked="false"[^>]*disabled/);
    expect(html).not.toMatch(/data-fact="Heat \(1995\)"[^>]*disabled/);
    expect(drawn([entry("Waiting", { deletionQueued: true })])).not.toContain("quarantine/delete");
  });

  it("says it could not be read, never that it is empty", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retryOnMount: false } } });
    client.getQueryCache().build(client, { queryKey: ["/api/v1/staging/quarantine"] })
      .setState({ status: "error", error: { status: 503, code: "staging.quarantine_unreadable" } as unknown as Error });
    const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(QuarantineSection))).replace(/\u00a0/g, " ");

    expect(html).toMatch(/La quarantaine n(.|&#x27;)a pas pu être lue/); // french-ok: the words of the catalogue
    expect(html).not.toContain("est vide");
  });

  it("says it is empty, and offers no deletion to an account that may not", () => {
    expect(drawn([])).toContain("La quarantaine est vide");
    seen.may = false;
    const html = drawn([entry("Heat (1995)")]);
    expect(html).toContain("Heat (1995)");
    // NOTHING OF THE ACT: neither its button, nor its boxes, nor a sentence naming the missing right.
    expect(html).not.toMatch(/quarantine\/delete|role="checkbox"|Votre compte/); // french-ok: words no longer drawn
  });
});

describe("deleting what was chosen", () => {
  it("names each before anything is sent, then sends each in the state it was shown in", async () => {
    seen.answer = { entries: [{ id: "Heat (1995)", outcome: "deleted", reason: null, act: null }] };
    askToEmpty([entry("Heat (1995)")]);
    expect(seen.sent).toEqual([]);
    expect(JSON.stringify(seen.opened[0])).toContain("Heat (1995)");

    seen.opened.length = 0;
    await empty([entry("Heat (1995)")]);

    expect(seen.sent).toEqual([["DELETE", "/api/v1/staging/quarantine", { entries: [{ id: "Heat (1995)", state: "state-Heat (1995)" }] }]]);
    expect(seen.toasts.at(-1)).toBe("« Heat (1995) » supprimé de la quarantaine : 1,0 Gio libérés."); // french-ok: the words of the catalogue
  });

  it("never sends twice what is on its way", async () => {
    let land: () => void = () => undefined;
    seen.answer = new Promise((resolve) => { land = () => resolve({ entries: [] }); });
    const first = empty([entry("Heat (1995)")]);
    askToEmpty([entry("Heat (1995)")]);
    await (seen.opened[0] as DialogDescriptor).actions[0].run!();
    expect([seen.opened.length, seen.sent.length]).toEqual([1, 1]);
    land();
    await first;
  });

  it("says what stayed and why, beside what went", async () => {
    seen.answer = { entries: [
      { id: "Gone", outcome: "deleted", reason: null, act: null }, { id: "Held", outcome: "kept", reason: "torrent_held", act: null },
    ] };
    await empty([entry("Gone"), entry("Held")]);

    const said = JSON.stringify(seen.opened[1]).replace(/\u00a0/g, " ");
    expect(said).toContain("« Held » reste dans la quarantaine"); // french-ok: the words of the catalogue
    expect(said).toContain("« Gone » supprimé de la quarantaine"); // french-ok: the words of the catalogue
    expect(said).toContain("retirez d'abord ce torrent");
  });

  it("says what went and what was not touched when the request stopped on the way", async () => {
    seen.answer = { entries: [
      { id: "One", outcome: "deleted", reason: null, act: null, refusal: null }, { id: "Two", outcome: "deleted", reason: null, act: null, refusal: null },
      { id: "Three", outcome: "not_tried", reason: null, act: null, refusal: "library.unavailable" },
    ] };
    await empty([entry("One"), entry("Two"), entry("Three")]);

    const said = JSON.stringify(seen.opened[1]).replace(/\u00a0/g, " ");
    expect(said).toContain("2 dossiers supprimés de la quarantaine"); // french-ok: the words of the catalogue
    expect(said).toMatch(/« Three » n.a pas été touché/); // french-ok: the words of the catalogue
    expect(said).toContain(i18next.t("refusals.library.unavailable").replace(/\u00a0/g, " "));
    expect(JSON.stringify([seen.toasts, said])).not.toMatch(/ien n.a été supprimé/); // french-ok: the words of the catalogue
  });

  it("says that one waits its turn, and that a refusal deleted nothing", async () => {
    seen.answer = { entries: [{ id: "Heat (1995)", outcome: "queued", reason: null, act: "act-1" }] };
    await empty([entry("Heat (1995)")]);
    expect(seen.toasts.at(-1)).toContain("En file : suppression de la quarantaine de « Heat (1995) »");

    seen.opened.length = 0;
    seen.answer = { status: 409, code: "nothing.known" };
    await empty([entry("Heat (1995)")]);
    expect(seen.toasts.at(-1)).toMatch(/rien n.a été supprimé/); // french-ok: the words of the catalogue
  });
});

describe("a library disk that is away", () => {
  it("is named, and the list is never said empty", () => {
    const html = drawn([], ["Disk2"]);
    expect(html).toContain("Disk2");
    expect(html).not.toContain(i18next.t("screens.maintenance.quarantine.empty").replace(/\u00a0/g, " "));
    expect(drawn([entry("Release")], ["Disk2"])).toContain("quarantine/away");
    expect(drawn([])).not.toContain("quarantine/away");
  });
});

// A CORRECTION MOVED THEM without knowing whose they were: what is a person's goes back to its folder.
describe("giving a corrected folder its files back", () => {
  const kept = entry("Heat (1995)", { former: true, origin: "Disk1:films/Heat (1995)" });

  it("is offered on what a correction moved alone, to an account that may, and says where it came from", () => {
    const html = drawn([kept, entry("Release")]);
    expect(html.match(/data-part="quarantine\/return"/g)).toHaveLength(1);
    expect(html).toContain("venaient de Disk1:films/Heat (1995)");
    expect(drawn([{ ...kept, deletionQueued: true }])).not.toContain("quarantine/return");
    seen.may = false;
    expect(drawn([kept])).not.toContain("quarantine/return");
  });

  it("says a vertical trailer was taken out, not that an identity was corrected", () => {
    const html = drawn([{ ...kept, verticalTrailer: true }]);
    expect(html).toContain("bande-annonce verticale retirée, venait de Disk1:films/Heat (1995)"); // french-ok: rendered
    expect(html).not.toContain("corrigée"); // french-ok: rendered
  });

  it("says of a vertical trailer that the one in place does not change", () => {
    askToReturn({ ...kept, verticalTrailer: true });
    const text = JSON.stringify((seen.opened.at(-1) as DialogDescriptor).body);
    expect(text).toContain("Les fichiers en place ne changent pas"); // french-ok: rendered
    expect(text).not.toContain("supprimée"); // french-ok: rendered
  });

  it("asks first, then says how many are back and why the others are not", async () => {
    seen.answer = { back: ["poster.jpg", "fanart.jpg"], kept: [{ name: "movie.nfo", reason: "names_another" }], act: null };
    askToReturn(kept);
    expect(seen.sent).toEqual([]);
    await (seen.opened[0] as DialogDescriptor).actions[0].run!();

    expect(seen.sent).toEqual([["POST", "/api/v1/staging/quarantine/return", { id: "Heat (1995)", state: "state-Heat (1995)" }]]);
    expect(seen.toasts.at(-1)).toContain("2 fichiers de « Heat (1995) » sont de retour"); // french-ok: the words of the catalogue
    expect(seen.toasts.at(-1)).toContain("1 fichier reste gardé"); // french-ok: the words of the catalogue
  });

  it("says apart a file its disk refused and one that names another medium", async () => {
    seen.answer = {
      back: ["poster.jpg"], act: null,
      kept: [
        { name: "movie.nfo", reason: "names_another" }, { name: "trailer.mp4", reason: "not_moved" },
        ...["1", "2"].map((one) => ({ name: `Saison 01/S01E0${one}-thumb.jpg`, reason: "episode_gone" })),
        { name: "Saison 00/S00E02 - A-thumb.jpg", reason: "episode_unsure" },
      ],
    };
    askToReturn(kept);
    await (seen.opened[0] as DialogDescriptor).actions[0].run!();
    expect(seen.toasts.at(-1)).toContain("1 fichier de « Heat (1995) » est de retour"); // french-ok: the words of the catalogue
    expect(seen.toasts.at(-1)).toContain("1 fichier n'a pas pu être déplacé"); // french-ok: the words of the catalogue
    // french-ok: the words of the catalogue
    expect(seen.toasts.at(-1)?.replace(/\u00a0/g, " ")).toContain("2 fichiers restent gardés : leurs épisodes ne sont plus dans le dossier");
    // french-ok: the words of the catalogue
    expect(seen.toasts.at(-1)?.replace(/\u00a0/g, " ")).toContain("1 fichier reste gardé : rien ne dit de quelle vidéo de son numéro il est");
    expect(seen.toasts.at(-1)).toContain("1 fichier reste gardé"); // french-ok: the words of the catalogue
  });

  it("waits its turn behind a run: said so, shown so, and not asked twice", async () => {
    seen.answer = { back: [], kept: [], act: "act-7" };
    askToReturn(kept);
    await (seen.opened[0] as DialogDescriptor).actions[0].run!();
    expect(seen.toasts.at(-1)).toBe(i18next.t("acts.taken", { what: i18next.t("acts.what.return_quarantined"), title: "Heat (1995)" })
      .replace(/\u00a0/g, " "));
    const html = drawn([{ ...kept, returnQueued: true }]);
    expect(html).toContain("quarantine/queued");
    expect(html).not.toContain("quarantine/return");
    expect(html).toContain("disabled");
  });

  it("can be asked by who may not delete the library's files, who cannot choose them", () => {
    seen.lacks = "library.delete";
    const html = drawn([kept]);
    expect(html).toContain("quarantine/return");
    expect(html).toContain("quarantine/kept");
    expect(html).not.toContain("quarantine/delete");
  });

  it("is not offered where nothing says which folder they came from", () => {
    expect(drawn([{ ...kept, origin: null }])).not.toContain("quarantine/return");
  });

  it("says an entry someone else took out first is gone from the quarantine, never that a medium is unknown", async () => {
    seen.answer = { status: 404, code: "media.not_found" };
    askToReturn(kept);
    await (seen.opened[0] as DialogDescriptor).actions[0].run!();
    expect(seen.toasts.at(-1)).toBe(i18next.t("acts.alreadyDone.quarantine").replace(/\u00a0/g, " "));
  });

  it("says a refusal, and that they are still kept", async () => {
    seen.answer = { status: 409, code: "quarantine.folder_gone" };
    askToReturn(kept);
    await (seen.opened[0] as DialogDescriptor).actions[0].run!();
    expect(seen.toasts.at(-1)).toBe(i18next.t("refusals.quarantine.folder_gone").replace(/\u00a0/g, " "));
  });
});
