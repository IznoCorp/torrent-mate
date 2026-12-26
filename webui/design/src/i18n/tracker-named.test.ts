// A tracker is written one way, the roster's (preprod reading, 2026-12-26): the roster said « C411 » and
// « DigitalCore » while the torrent's panel, the removal and the deletion dialogs said « c411 » and
// « digitalcore », the configuration key. A sentence handed the key writes the name.
import { describe, expect, it } from "vitest";
import i18next from "./index";
import "./suite-language";

describe("a tracker named in a sentence", () => {
  it("is written as the roster writes it, whatever key the caller holds", () => {
    const owed = i18next.t("verbs.library.delete.owedLead", { title: "Mandibules", trackers: "c411, digitalcore" });
    expect(owed).toContain("C411, DigitalCore");
    expect(owed).not.toContain("c411");
    expect(i18next.t("verbs.trackers.remove.obligation", { tracker: "digitalcore" })).toContain("DigitalCore");
  });

  it("keeps a name no subject records as it came", () => {
    expect(i18next.t("verbs.trackers.remove.obligation", { tracker: "rivertrack" })).toContain("rivertrack");
  });
});
