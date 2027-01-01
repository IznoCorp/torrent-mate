// SYSTÈME ON A DESKTOP (choice 5A of 2027-01-01): the index stays beside the section chosen, marked; choosing
// another replaces the address, so that Retour leaves the page.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { installSharedQueryClient } from "../../lib/query-client";

const held = vi.hoisted(() => ({
  beside: true, section: "", verbs: new Map<string, (value: string) => void>(),
  write: vi.fn(), replace: vi.fn(), record: vi.fn(),
}));
vi.mock("../../lib/beside", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/beside")>()),
  useBeside: () => held.beside, isBeside: () => held.beside,
}));
vi.mock("../../lib/query-client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../lib/query-client")>();
  return { ...real, get sharedQueryClient() { return real.sharedQueryClient; }, useServerStateVersion: () => 0 };
});
vi.mock("../../lib/store-access", () => ({
  useUiState: () => ({ phase: "ready", sysSection: held.section }), useStoreContent: () => 0,
  store: { read: () => ({ state: { page: "sys" } }), write: held.write },
}));
vi.mock("../../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/account")>()),
  useRights: () => ({ holds: () => true, holdsAny: () => true }),
}));
vi.mock("./attention", () => ({ AttentionBlock: () => "ATTENTION" }));
vi.mock("../../lib/verbs", () => ({
  registerVerb: (name: string, run: (value: string) => void) => void held.verbs.set(name, run),
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  replaceAddress: held.replace, redraw: () => undefined, fillLandingDoor: () => undefined,
  bridge: { record: held.record, back: vi.fn() },
}));

const { SystemPage } = await import("./page");
await import("./landing");

function drawn(): string {
  const client = new QueryClient();
  installSharedQueryClient(client);
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(SystemPage)));
}

const row = (html: string, section: string): string =>
  (html.match(/<button[^>]*data-part="topic"[^>]*>/g) ?? []).find((one) => one.includes(`data-system-section="${section}"`)) ?? "";

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  held.beside = true;
  held.section = "disks";
  vi.clearAllMocks();
  vi.stubGlobal("history", { state: { tm: "nav" } });
  vi.stubGlobal("location", { pathname: "/system" });
  vi.stubGlobal("document", { getElementById: () => null, activeElement: null });
});

describe("the index beside its section", () => {
  it("keeps the index, marks the section shown and says it, with no way back to the index", () => {
    const html = drawn();
    expect(html).toContain('data-section="disks"');
    expect(row(html, "disks")).toContain('aria-current="true"');
    expect(row(html, "services")).not.toContain("aria-current");
    expect(html).not.toContain("data-system-index");
    expect(html).not.toContain("ATTENTION");
  });

  it("says what is to be looked at above the section shown by default", () => {
    held.section = "services";
    const html = drawn();
    expect(html.indexOf("ATTENTION")).toBeGreaterThan(-1);
    expect(html.indexOf("ATTENTION")).toBeLessThan(html.indexOf('data-section="services"'));
  });

  it("replaces the address when another section is chosen, and stacks no arrival", () => {
    held.verbs.get("system-section")?.("index");
    expect(held.write).toHaveBeenCalledWith({ sysSection: "index" });
    expect(held.replace).toHaveBeenCalled();
    expect(held.record).not.toHaveBeenCalled();
  });

  it("leaves a panel's entry as it is", () => {
    vi.stubGlobal("history", { state: { layer: "sheet" } });
    held.verbs.get("system-section")?.("index");
    expect(held.replace).not.toHaveBeenCalled();
  });

  it("leaves a screen's address alone, the page under it choosing its section all the same", () => {
    vi.stubGlobal("location", { pathname: "/settings/ranking" });
    held.verbs.get("system-section")?.("index");
    expect(held.write).toHaveBeenCalledWith({ sysSection: "index" });
    expect(held.replace).not.toHaveBeenCalled();
  });

  it("stacks an arrival as before where the two do not stand side by side", () => {
    held.beside = false;
    held.verbs.get("system-section")?.("index");
    expect(held.record).toHaveBeenCalled();
  });
});
