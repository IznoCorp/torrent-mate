// Two accounts may ask the same act on the same medium: the reader who sees both must tell which one is his own.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
import i18next from "../i18n";
import type { QueuedAct } from "../lib/queued-acts";

const ACT: QueuedAct = {
  uid: "mine", verb: "delete_library", title: "Voyage", state: "queued", askedAt: 1, settledAt: null, waitReason: "items_held",
  outcome: null, reason: null, correctionBlock: null, owedUntil: null, tracker: null, foldersDeleted: 0, foldersPartlyDeleted: 0, plexFollows: false, ref: null,
  folder: null, entry: null, mediaId: null, journeyId: null, decisionId: null, cancellable: true, mine: true,
};

vi.mock("../lib/queued-acts", async (original) => ({
  ...(await original<object>()),
  useQueuedActs: () => ({ data: { acts: [ACT, { ...ACT, uid: "other", mine: false }] } }),
}));

const { QueuedActs } = await import("./queued-acts");

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

it("says which act another account asked, on its line and on its « Annuler »", () => {
  const [, own = "", other = ""] = renderToStaticMarkup(createElement(QueuedActs, {})).split("<li");
  const said = i18next.t("acts.byAnother");
  expect(own).toContain('data-queued-act-cancel="mine"');
  expect(own).not.toContain(said);
  expect(other).toContain(said);
  expect(other).toContain('data-queued-act-cancel="other"');
  expect(i18next.t("acts.cancelLabelOther", { title: "Voyage" })).not.toBe(i18next.t("acts.cancelLabel", { title: "Voyage" }));
});
