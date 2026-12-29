// Two accounts may ask the same act on the same medium: the reader who sees both must tell which one is his own.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
import i18next from "../i18n";
import type { QueuedAct } from "../lib/queued-acts";

const ACT: QueuedAct = {
  uid: "mine", verb: "delete_library", title: "Voyage", state: "queued", askedAt: 1, settledAt: null, waitReason: "items_held",
  outcome: null, reason: null, correctionBlock: null, owedUntil: null, tracker: null, foldersDeleted: 0, foldersPartlyDeleted: 0, plexFollows: false, ref: null,
  mediaId: null, journeyId: null, decisionId: null, cancellable: true, mine: true,
};

const answer = { failed: false };

vi.mock("../lib/queued-acts", async (original) => ({
  ...(await original<object>()),
  useQueuedActs: () => answer.failed ? { data: undefined, isError: true, error: null, refetch: () => undefined }
    : { data: { acts: [ACT, { ...ACT, uid: "other", mine: false }] } },
}));

const { QueuedActs } = await import("./queued-acts");

beforeEach(async () => {
  answer.failed = false;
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

it("says that the acts could not be read in the section that lists them, never that there are none", () => {
  answer.failed = true;
  const html = renderToStaticMarkup(createElement(QueuedActs, { heading: true, guidance: true, ended: "day" }));
  expect(html).toContain(i18next.t("acts.heading"));
  expect(html).toContain('data-part="surface-error/retry"');
  expect(renderToStaticMarkup(createElement(QueuedActs, {}))).toBe("");
});
