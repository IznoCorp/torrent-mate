// « Sans identité » told a guest to say what the folders are, and where: an account that may not identify has neither.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const account = vi.hoisted(() => ({ may: false }));
vi.mock("../../lib/account", () => ({ useRights: () => ({ holds: () => account.may }) }));
vi.mock("../../lib/queued-acts", async (original) => ({ ...(await original<object>()), useQueuedActs: () => ({ data: undefined }) }));

const { UnidentifiedFolders } = await import("./unidentified-folders");
const words = () => renderToStaticMarkup(createElement(UnidentifiedFolders, {
  folders: [{ title: "Home.Video.2020", kind: "movie", path: null }] as never,
})).replaceAll("&#x27;", "'");

describe("the note over the folders with no identity", () => {
  it("asks for what they are of the one who may say it alone", () => {
    account.may = true;
    expect(words()).toContain(i18next.t("screens.library.unidentifiedNote"));
    account.may = false;
    expect(words()).toContain(i18next.t("screens.library.unidentifiedNoteRead"));
    expect(words()).not.toContain(i18next.t("screens.library.unidentifiedNote"));
  });
});
