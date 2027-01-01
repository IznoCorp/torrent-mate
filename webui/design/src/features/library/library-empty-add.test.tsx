// A search the library answers with nothing offers to look for the title and add it: the act opens the « + » screen on
// the text searched. « ajoutez-le » was drawn like a link, and a tap on it did nothing.
import { isValidElement, type ReactElement, type ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const ui = vi.hoisted(() => ({ q: "", libCat: "all", mayAsk: true, opened: [] as string[][] }));

vi.mock("react-i18next", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-i18next")>()),
  useTranslation: () => ({ t: i18next.t.bind(i18next) }),
}));
vi.mock("../../lib/store-access", () => ({ useUiState: () => ui }));
vi.mock("./queries", () => ({
  useLibraryCategories: () => ({ data: [
    { id: "all", label: "All", count: 3, includes: null },
    { id: "anim", label: "Animation", count: 2, includes: ["movies_animation"] },
  ] }),
}));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => ui.mayAsk }) }));
vi.mock("../../lib/shell-doors", () => ({ screens: { add: (...asked: string[]) => void ui.opened.push(asked) } }));

const { EmptyLibrary } = await import("./library-empty");

/** The buttons a tree draws, wherever they stand. */
function buttonsOf(node: ReactNode): ReactElement<{ onClick: () => void; children: ReactNode }>[] {
  if (Array.isArray(node)) return node.flatMap(buttonsOf);
  if (!isValidElement<{ onClick: () => void; children: ReactNode }>(node)) return [];
  return node.type === "button" ? [node] : buttonsOf(node.props.children);
}

/** The text a tree draws. */
function textOf(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  return isValidElement<{ children?: ReactNode }>(node) ? textOf(node.props.children) : "";
}

describe("a library with nothing in it", () => {
  beforeEach(() => {
    Object.assign(ui, { q: "", libCat: "all", mayAsk: true, opened: [] });
  });

  it("says it is empty, and offers to add to who may", () => {
    expect(textOf(EmptyLibrary())).toContain(i18next.t("screens.library.emptyWholeLead"));
    const [add] = buttonsOf(EmptyLibrary());
    add.props.onClick();
    expect(ui.opened).toEqual([["", "follow"]]);
  });

  it("offers no act to an account that may not add, and never says « réservé »", () => {
    ui.mayAsk = false;
    expect(textOf(EmptyLibrary())).toContain(i18next.t("screens.library.emptyWholeLead"));
    expect(textOf(EmptyLibrary())).not.toMatch(/réserv/i); // french-ok: the word that must not be said
    expect(buttonsOf(EmptyLibrary())).toEqual([]);
  });

  it("keeps the category's own sentence under a category", () => {
    ui.libCat = "anim";
    expect(textOf(EmptyLibrary())).not.toContain(i18next.t("screens.library.emptyWholeLead"));
  });
});

describe("the library's search that found nothing", () => {
  beforeEach(() => {
    Object.assign(ui, { q: " Paper Moon ", libCat: "all", mayAsk: true, opened: [] });
  });

  it("opens the « + » screen on the text searched", () => {
    const [add] = buttonsOf(EmptyLibrary());
    add.props.onClick();
    expect(ui.opened).toEqual([["Paper Moon", "follow"]]);
  });

  it("offers nothing to an account that may not ask, nor under a category that may be too narrow", () => {
    ui.mayAsk = false;
    expect(buttonsOf(EmptyLibrary())).toEqual([]);
    Object.assign(ui, { mayAsk: true, libCat: "anim" });
    expect(buttonsOf(EmptyLibrary())).toEqual([]);
  });
});
