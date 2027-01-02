// What is typed or changed in a panel stays in that panel, and leaves with it.
//
// WHAT MAKES THIS NON-VACUOUS. The REAL panel host is installed over the REAL producers of a secret and of a setting,
// and the verbs run are the ones their buttons carry. Played on dev at phone width (2026-12-26): a key typed under
// one secret stood in the next secret's field, and one tap wrote it there; « Fermer » after typing 7 filed the 7. There
// is no DOM in this suite: the fields are an element table the host and the verbs look up, and the reuse of a node is
// read off the key React reconciles by.
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import type { QueryClient } from "@tanstack/react-query";
import i18next from "../i18n";

/** One field of the panel, as the document answers it. */
type Field = { value: string; blur: () => void };

const page = vi.hoisted(() => ({
  fields: new Map<string, { value: string; blur: () => void }>(),
  toasts: [] as string[],
  verbs: new Map<string, (value: string, element: HTMLElement) => void>(),
  written: [] as unknown[],
  rows: [] as string[],
  answer: undefined as undefined | (() => void),
}));
const RETRIES = { file: "trailers", key: "trailers.ytdlp.retries", type: "number", raw: 3, required: true };
const MASTER = { file: "schedules", key: "schedules.enabled", type: "boolean", raw: true };
const CODECS = { file: "encoding", key: "library.video.rejected_codecs", type: "list", raw: ["mpeg2"] };
const RETRIES_ID = "trailers:trailers.ytdlp.retries";
const MASTER_ID = "schedules:schedules.enabled";
const CODECS_ID = "encoding:library.video.rejected_codecs";

vi.stubGlobal("window", { location: { pathname: "/settings", search: "" }, history: { state: null, length: 1 } });
vi.stubGlobal("location", { pathname: "/settings", search: "" });
vi.stubGlobal("CSS", { escape: (text: string) => text });
vi.stubGlobal("document", {
  querySelector: (selector: string) => {
    const subject = /data-(?:secret-key|field)="([^"]+)"/.exec(selector)?.[1] ?? "";
    return page.fields.get(subject) ?? null;
  },
  querySelectorAll: (selector: string) => !selector.includes("password") ? [] : [...page.fields.entries()].filter(([subject]) => !subject.includes(":")).map(([, field]) => field),
});
vi.mock("../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/query-client")>()),
  send: async (_method: string, _path: string, body: unknown) => {
    page.written.push(body);
    await new Promise<void>((resolve) => { page.answer = resolve; });
    return undefined;
  },
  sharedQueryClient: {
    getQueryData: (key: unknown[]) => cached(key),
    refetchQueries: async () => undefined,
    invalidateQueries: async () => undefined,
  },
}));
// THE KEY OF THE LIST'S OPEN ROW is read where the element is made: static markup carries none.
vi.mock("react/jsx-dev-runtime", async (importOriginal) => {
  const real = await importOriginal<{ jsxDEV: (...made: unknown[]) => unknown }>();
  return { ...real, jsxDEV: (...made: unknown[]) => {
    if ((made[1] as Record<string, unknown>)["data-part"] === "field/list-input") page.rows.push(String(made[2]));
    return real.jsxDEV(...made);
  } };
});
vi.mock("../lib/engine-drawing", () => ({ useEngineDrawing: () => ({ icons: {} }) }));
vi.mock("../ui/icon", () => ({ Icon: () => null }));
vi.mock("../lib/verbs", () => ({
  registerVerb: (name: string, act: (value: string, element: HTMLElement) => void) => page.verbs.set(name, act),
}));
vi.mock("../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/account")>()),
  heldRights: () => ({ known: true, forbidden: [], holds: () => true, holdsAny: () => true }),
}));
vi.mock("../lib/store-access", () => ({
  useUiState: () => ({}), useStoreContent: () => 0,
  store: { read: () => ({ state }), write: () => undefined, touch: () => undefined },
}));
vi.mock("./artwork-arrival", () => ({ installArtworkArrival: () => undefined }));
vi.mock("./layers", () => ({ registerLayer: () => undefined, unwindLayer: () => undefined, closeLayers: () => undefined }));
vi.mock("./page-switch", () => ({ walk: { driven: false } }));

/** What the host wrote of the panel. */
const state: Record<string, unknown> = { panelOpen: false };

/**
 * What the query cache holds.
 *
 * @param key The query's key.
 * @returns The secrets or the settings.
 */
function cached(key: readonly unknown[]): unknown {
  const path = String(key[0]);
  if (path.includes("secrets")) return ["TMDB_API_KEY", "TVDB_API_KEY"].map((one) => ({ key: one, defined: true }));
  if (path.includes("schema")) {
    return [{ id: "t", fileNames: ["trailers", "schedules", "encoding"], files: [], settings: [RETRIES, MASTER, CODECS] }];
  }
  return undefined;
}

const doors = await import("../lib/shell-doors");
const { installPanelHost } = await import("./panel-host");
const { closePanelOf, currentPanel } = await import("../lib/panel-opening");
const { openedContent } = await import("../ui/sheet");
const { rendererFor } = await import("../ui/panel/contract");
const { SETTINGS_STATE } = await import("../features/settings/state");
const { drawnValue } = await import("../features/settings/pending-edits");
await import("../features/settings/panel-secret");
await import("../features/settings/panel-secret-field");
await import("../features/settings/secret-verbs");
await import("../features/settings/panel-setting");
await import("../features/settings/panel-field");
await import("../features/settings/verbs");

/** The key React reconciles the open row of the list by, as its field would draw it now. */
function rowKey(): string | undefined {
  page.rows.length = 0;
  renderToStaticMarkup(rendererFor("field")!({ type: "field", setting: CODECS } as never) as ReactElement);
  return page.rows.at(-1);
}

/** The key React reconciles the panel's content by, as the sheet would draw it now. */
function contentKey(): string | null {
  return openedContent(state.panelDescriptor as never).key;
}

/**
 * Puts a field in the page, as its panel draws it.
 *
 * @param subject The secret's key, or the setting's identifier.
 * @param value What it holds.
 * @returns The field.
 */
function field(subject: string, value: string): Field {
  const drawn = { value, blur: () => undefined };
  page.fields.set(subject, drawn);
  return drawn;
}

/** Lets what was answered run. */
async function settle(): Promise<void> {
  for (let turn = 0; turn < 10; turn += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  installPanelHost(
    {
      read: () => ({ state }),
      write: (written: Record<string, unknown>) => void Object.assign(state, written),
      store: { subscribe: () => () => undefined },
    } as never,
    { getQueryData: cached, prefetchQuery: async () => undefined, getQueryState: () => undefined,
      getQueryCache: () => ({ subscribe: () => () => undefined }) } as unknown as QueryClient,
  );
  doors.fillBridgeDoor({ pushLayer: () => undefined } as never);
  doors.fillToastDoor({ show: ({ message }: { message: string }) => void page.toasts.push(message), hide: () => undefined } as never);
  doors.panel.close();
  page.fields.clear();
  page.toasts.length = 0;
  page.written.length = 0;
  SETTINGS_STATE.modifs.clear();
  SETTINGS_STATE.writingSecrets.clear();
  SETTINGS_STATE.draft = null;
  SETTINGS_STATE.adding = null;
});

describe("a value typed for one secret", () => {
  it("is never in another secret's field: another panel is another field, one drawn again the same", () => {
    page.verbs.get("secret")!("TMDB_API_KEY", {} as HTMLElement);
    const first = contentKey();
    doors.panel.redraw();
    expect(contentKey()).toBe(first);

    page.verbs.get("secret")!("TVDB_API_KEY", {} as HTMLElement);
    expect(contentKey()).not.toBe(first);

    const drawn = (key: string) => (rendererFor("secretKey")!({ type: "secretKey", key } as never) as ReactElement).key;
    expect(drawn("TMDB_API_KEY")).not.toBe(drawn("TVDB_API_KEY"));
  });

  it("is not in its own field either once the panel was closed, and leaves the page at the close", () => {
    page.verbs.get("secret")!("TMDB_API_KEY", {} as HTMLElement);
    const first = contentKey();
    const typed = field("TMDB_API_KEY", "typed-and-not-written");

    doors.panel.close();
    expect(typed.value).toBe("");
    page.verbs.get("secret")!("TMDB_API_KEY", {} as HTMLElement);

    expect(contentKey()).not.toBe(first);
  });

  it("leaves the page when another panel takes its place, and once it is written", async () => {
    page.verbs.get("secret")!("TMDB_API_KEY", {} as HTMLElement);
    const typed = field("TMDB_API_KEY", "typed-then-left");
    page.verbs.get("setting")!(RETRIES_ID, {} as HTMLElement);
    expect(typed.value).toBe("");

    page.verbs.get("secret")!("TMDB_API_KEY", {} as HTMLElement);
    typed.value = "typed-then-written";
    page.verbs.get("replacesecret")!("TMDB_API_KEY", {} as HTMLElement);
    page.answer!();
    await settle();

    expect(page.written).toEqual([{ TMDB_API_KEY: "typed-then-written" }]);
    expect(typed.value).toBe("");
    expect(state.panelOpen).toBe(false);
  });

  it("is written while another secret's panel is open: the answer neither closes that one nor empties it", async () => {
    page.verbs.get("secret")!("TMDB_API_KEY", {} as HTMLElement);
    field("TMDB_API_KEY", "first");
    page.verbs.get("replacesecret")!("TMDB_API_KEY", {} as HTMLElement);
    page.verbs.get("secret")!("TVDB_API_KEY", {} as HTMLElement);
    const second = field("TVDB_API_KEY", "second, being typed");

    page.answer!();
    await settle();

    expect(state.panelOpen).toBe(true);
    expect(second.value).toBe("second, being typed");
    expect(page.toasts).toEqual([i18next.t("verbs.secret.replaceDone")]);
  });
});

describe("what is changed in a setting's panel and not validated", () => {
  it("is dropped by « Fermer » for a typed number, and by a tap outside", () => {
    page.verbs.get("setting")!(RETRIES_ID, {} as HTMLElement);
    field(RETRIES_ID, "7");
    page.verbs.get("closesetting")!(RETRIES_ID, {} as HTMLElement);

    expect(state.panelOpen).toBe(false);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);
  });

  it.each([
    ["a switch", MASTER_ID, MASTER, () => page.verbs.get("to")!("non", { dataset: { field: MASTER_ID } } as never), false],
    ["a list", CODECS_ID, CODECS, () => page.verbs.get("deletefield")!(CODECS_ID, { dataset: { index: "0" } } as never), []],
  ])("is drawn, then dropped when the panel is left, for %s; « Valider » alone files it", (_kind, identifier, setting, change, value) => {
    page.verbs.get("setting")!(identifier, {} as HTMLElement);
    change();
    expect(drawnValue(setting as never)).toEqual(value);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);
    // A TAP OUTSIDE closes by the panel's own verb, as Back does.
    doors.panel.close();
    expect(drawnValue(setting as never)).toEqual(setting.raw);
    expect([...SETTINGS_STATE.modifs]).toEqual([]);

    page.verbs.get("setting")!(identifier, {} as HTMLElement);
    change();
    page.verbs.get("commitsetting")!(identifier, {} as HTMLElement);
    expect(SETTINGS_STATE.modifs.get(identifier)).toEqual(value);
    expect(state.panelOpen).toBe(false);
  });

  it("takes several rows of a list by « Ajouter », and files them together by « Valider »", () => {
    page.verbs.get("setting")!(CODECS_ID, {} as HTMLElement);
    page.verbs.get("addfield")!(CODECS_ID, {} as HTMLElement);
    field(CODECS_ID, "vc1");
    page.verbs.get("addfield")!(CODECS_ID, {} as HTMLElement);
    field(CODECS_ID, "wmv3");
    page.verbs.get("commitsetting")!(CODECS_ID, {} as HTMLElement);

    expect(SETTINGS_STATE.modifs.get(CODECS_ID)).toEqual(["mpeg2", "vc1", "wmv3"]);
    expect(state.panelOpen).toBe(false);
  });

  it("keeps what is being typed in a list's open row when another item is removed", () => {
    page.verbs.get("setting")!(CODECS_ID, {} as HTMLElement);
    page.verbs.get("addfield")!(CODECS_ID, {} as HTMLElement);
    const first = rowKey();
    expect(first).toBeDefined();
    page.verbs.get("deletefield")!(CODECS_ID, { dataset: { index: "0" } } as never);
    expect(rowKey()).toBe(first);

    // A ROW TAKEN is another matter: the next one is empty.
    field(CODECS_ID, "vc1");
    page.verbs.get("addfield")!(CODECS_ID, {} as HTMLElement);
    expect(rowKey()).toBeDefined();
    expect(rowKey()).not.toBe(first);
  });

  it("files a list changed when its open row was left empty", () => {
    page.verbs.get("setting")!(CODECS_ID, {} as HTMLElement);
    page.verbs.get("deletefield")!(CODECS_ID, { dataset: { index: "0" } } as never);
    page.verbs.get("addfield")!(CODECS_ID, {} as HTMLElement);
    field(CODECS_ID, " ");
    page.verbs.get("commitsetting")!(CODECS_ID, {} as HTMLElement);

    expect(SETTINGS_STATE.modifs.get(CODECS_ID)).toEqual([]);
  });
});

describe("the panel an act was tapped in", () => {
  it("is none when none was open: a panel opened since stays, with what is typed in it", () => {
    const tappedIn = currentPanel();
    page.verbs.get("secret")!("TMDB_API_KEY", {} as HTMLElement);
    const typed = field("TMDB_API_KEY", "being typed");

    closePanelOf(tappedIn);

    expect(state.panelOpen).toBe(true);
    expect(typed.value).toBe("being typed");
  });

  it("closes, and nothing does once it was left", () => {
    page.verbs.get("secret")!("TMDB_API_KEY", {} as HTMLElement);
    const left = currentPanel();
    doors.panel.close();
    page.verbs.get("secret")!("TMDB_API_KEY", {} as HTMLElement);
    closePanelOf(left);
    expect(state.panelOpen).toBe(true);

    closePanelOf(currentPanel());
    expect(state.panelOpen).toBe(false);
  });
});
