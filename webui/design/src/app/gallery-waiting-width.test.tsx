// The page that waits for the account is as wide as the page it waits for: a gallery's widened under the eye on a
// desktop, from the reading column to the whole port.
import { createElement } from "react";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import shell from "../../index.html?raw";
import "../i18n";

const ui = vi.hoisted(() => {
  // The deck listens to the window's size as it is imported.
  vi.stubGlobal("window", { addEventListener: () => undefined });
  return { state: {} as Record<string, unknown> };
});

vi.mock("react-dom", async (importOriginal) => ({
  ...(await importOriginal<typeof import("react-dom")>()),
  createPortal: (children: ReactNode) => children,
}));
vi.mock("../lib/store-access", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/store-access")>()),
  useUiState: () => ui.state,
}));
vi.mock("../lib/account", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../lib/account")>()),
  useRights: () => ({ known: false, holds: () => false }),
  useAccount: () => ({ isError: false }),
}));
vi.mock("../lib/day-turn", () => ({ useDay: () => undefined }));

const { PageHost } = await import("./page-host");
// After the import: a module that finds a document there expects a whole one.
vi.stubGlobal("document", { getElementById: () => ({}) });

/** The page drawn while the account is read. */
const waiting = (state: Record<string, unknown>) => {
  ui.state = state;
  return renderToStaticMarkup(createElement(PageHost));
};

describe("the page that waits for the account", () => {
  beforeEach(() => { ui.state = {}; });

  it("is as wide as the gallery it waits for, and in the column for a list", () => {
    const gallery = waiting({ page: "lib", libMode: "grid" });
    expect(gallery).toContain('data-part="page/opening"');
    expect(gallery).toContain("data-wide");
    expect(waiting({ page: "lib", libMode: "list" })).toMatch(/^(?!.*data-wide).*page\/opening/s);
  });

  it("is let out of the column by the shell", () => {
    expect(shell).toContain("desk:has-[[data-wide]]:max-w-none");
  });
});
