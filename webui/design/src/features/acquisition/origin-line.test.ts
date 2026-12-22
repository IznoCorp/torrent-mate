// The card's origin line words each requester by its OWN `via` (row 586, I-04 and I-13).
//
// A series one account requested once and another follows used to read « demandé par A et Iznogoud, pour
// cette saison »: the first asker's `via` over both, and the word « demandé » over a follow. Each is now said
// as what it is.
import { describe, expect, it } from "vitest";
import i18next from "../../i18n";
import { originLine } from "./card-markup";

describe("originLine", () => {
  it("names each requester with its own via, a follow never worded as a request", () => {
    const line = originLine({
      requester: { name: "A", via: "request" },
      requesters: [
        { id: "a", name: "A", via: "request" },
        { id: "b", name: "Iznogoud", via: "follow" },
      ],
      ladder: [],
      droppedByHand: false,
    });

    expect(line).toBe(`${i18next.t("surfaces.card.requester.request", { name: "A" })} · ${i18next.t("surfaces.card.requester.follow", { name: "Iznogoud" })}`);
    expect(line).toBe("demandé par A, pour cette saison · suivi par Iznogoud"); // french-ok: the rendered line the test asserts, from fr.json's words
  });

  it("words a lone follower as a follow", () => {
    expect(originLine({
      requester: { name: "Iznogoud", via: "follow" },
      requesters: [{ id: "b", name: "Iznogoud", via: "follow" }],
    })).toBe("suivi par Iznogoud");
  });

  it("says a follow its last requester removed was removed, never followed by the owner who holds it (row 627)", () => {
    expect(originLine({
      requester: { name: "Iznogoud", via: "followRemoved" },
      requesters: [{ id: "o", name: "Iznogoud", via: "followRemoved" }],
    })).toBe("suivi retiré"); // french-ok: the rendered line the test asserts, from fr.json's words
  });

  it("says a one-off request removed was removed, never asked now (row 627)", () => {
    expect(originLine({
      requester: { name: "Lena", via: "requestRemoved" },
      requesters: [{ id: "a", name: "Lena", via: "requestRemoved" }],
      season: 1,
    })).toBe("demande retirée"); // french-ok: the rendered line the test asserts, from fr.json's words
  });

  it("groups the names that share a via", () => {
    expect(originLine({
      requesters: [
        { id: "a", name: "Lena", via: "follow" },
        { id: "b", name: "Noah", via: "follow" },
      ],
    })).toBe("suivi par Lena et Noah");
  });

  it("keeps the first asker's wording where the answer carries no via per requester", () => {
    expect(originLine({
      requester: { name: "Lena", via: "request" },
      requesters: [{ id: "a", name: "Lena" }],
    })).toBe("demandé par Lena, pour cette saison"); // french-ok: the rendered line the test asserts, from fr.json's words
  });
});
