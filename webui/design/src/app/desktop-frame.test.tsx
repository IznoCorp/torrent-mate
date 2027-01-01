// THE DESKTOP'S FRAME (choice 1A of 2027-01-01): the page's title, tabs and « Ajouter » in the top bar, one
// line of tools, the page at full width with its cards in columns, a screen under the bar.
//
// NOTHING IS LAID OUT HERE: what is held is what each part draws, and where it draws it.
import { createElement } from "react";
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import shell from "../../index.html?raw";
// @ts-expect-error -- this project types no Node module; vitest runs in Node, and a CSS import reads empty here.
import { readFileSync } from "node:fs";
import i18next from "../i18n";

const held = vi.hoisted(() => {
  // The deck listens to the window's size as it is imported.
  vi.stubGlobal("window", { addEventListener: () => undefined });
  return { desktop: true, message: false, state: {} as Record<string, unknown> };
});

vi.mock("react-dom", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-dom")>()),
  // A portal says where it was sent.
  createPortal: (children: ReactNode, target: { id: string }) => createElement("div", { "data-into": target.id }, children),
}));
vi.mock("../lib/desktop", () => ({ useDesktop: () => held.desktop }));
vi.mock("../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/store-access")>()),
  useUiState: () => held.state,
}));
vi.mock("../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/account")>()),
  useRights: () => ({ known: false, holds: () => true }),
  useAccount: () => ({ isError: false }),
}));
vi.mock("../lib/day-turn", () => ({ useDay: () => undefined }));
vi.mock("./not-found", () => ({ NotFoundPage: () => null }));
vi.mock("./ceiling-notice", () => ({ CeilingNotice: () => null }));
vi.mock("./message-presence", () => ({ useMessagePresent: () => held.message }));
vi.mock("@tanstack/react-query", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@tanstack/react-query")>()),
  useQuery: () => ({ data: [], isError: false }),
}));

const { PageHost } = await import("./page-host");
const { ActionButton } = await import("./action-button");
const { Tabs } = await import("../ui/tabs");
const { RulesRow } = await import("../features/acquisition/rules-row");
const { KindTabs } = await import("../features/explore/parts");
const { body, cardColumns, filterZone, screen } = await import("../ui/variants");
// After the imports: a module that finds a document there expects a whole one.
vi.stubGlobal("document", { getElementById: (id: string) => ({ id }) });

const drawn = (element: ReactElement): string => renderToStaticMarkup(element);
const tabs = () => drawn(createElement(Tabs, { tabs: [{ id: "a", label: "A" }], selected: "a", attribute: "data-lens" }));

beforeEach(async () => {
  held.desktop = true;
  held.message = false;
  held.state = { page: "acq" };
  await i18next.changeLanguage("fr");
});

describe("the top bar", () => {
  it("holds a place for the title, the tabs and « Ajouter », before the connection and the avatar", () => {
    const at = ['id="pagehead-title"', 'id="pagehead-tabs"', 'id="pagehead-action"', 'id="connection"']
      .map((name) => shell.indexOf(name));
    expect(at.every((place) => place > 0)).toBe(true);
    expect(at).toEqual([...at].sort((a, b) => a - b));
  });

  it("takes the tabs on a desktop, and leaves them over the list on a phone", () => {
    expect(tabs()).toContain('data-into="pagehead-tabs"');
    held.desktop = false;
    expect(tabs()).not.toContain("data-into");
  });

  it("leaves a screen its own tabs: it hides the bar's words while it is open", () => {
    // The shows of an actor had no door on a desktop.
    const kinds = drawn(createElement(KindTabs, { kind: "movie", movies: 3, shows: 2, onKind: () => undefined }));
    expect(kinds).toContain('data-explore-tab="show"');
    expect(kinds).not.toContain("data-into");
  });

  it("takes the page's title on a desktop; a phone keeps it read and not seen", () => {
    // A page that asks no right, so it is drawn without the account.
    held.state = { page: "404" };
    const heading = () => drawn(createElement(PageHost));
    expect(heading()).toContain('data-into="pagehead-title"');
    held.desktop = false;
    expect(heading()).not.toContain('data-into="pagehead-title"');
  });

  it("takes « Ajouter », written out, and keeps it under a message", () => {
    held.state = { page: "acq" };
    const word = i18next.t("navigation.actionButtonWord");
    expect(drawn(createElement(ActionButton))).toMatch(new RegExp(`data-into="pagehead-action".*>${word}<`));
    held.message = true;
    expect(drawn(createElement(ActionButton))).not.toContain('hidden=""');
    held.desktop = false;
    expect(drawn(createElement(ActionButton))).toContain('hidden=""');
  });
});

describe("the page on a desktop", () => {
  it("takes the whole width", () => {
    const view = /<div\s+id="view"[^>]*>/.exec(shell)?.[0] ?? "";
    expect(view).not.toBe("");
    expect(view).not.toContain("max-w-");
  });

  it("keeps an index and a form to a bounded width", () => {
    expect(body({ bounded: true })).toContain("desk:max-w-[var(--tm-column-w)]");
    expect(body()).not.toContain("max-w-");
  });

  it("draws its cards in as many columns as it holds, and its tools on one line", () => {
    expect(cardColumns()).toContain("desk:grid-cols-[repeat(auto-fill,minmax(430px,1fr))]");
    expect(filterZone()).toContain("desk:flex ");
  });

  it("leaves the suggestions' list to its columns", () => {
    // Unlayered, the base rule that stacks them beats every utility: it holds below the desktop threshold only.
    const base = readFileSync("src/styles/base.css", "utf8");
    expect(base).toMatch(/@media \(width < 64rem\) \{\s*#sugitems:not\(\.gallery\)/);
  });

  it("starts a screen under the top bar", () => {
    expect(screen({ open: true })).toContain("desk:top-[var(--tm-head-h)]");
  });

  it("draws the follow rules' door no wider than its words", () => {
    expect(drawn(createElement(RulesRow))).toContain("desk:w-max");
  });
});
