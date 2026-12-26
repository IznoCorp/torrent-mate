// Why a command waits: what holds it, or that nothing does.
//
// WHAT MAKES THIS NON-VACUOUS. One sentence was said for every wait: « une autre commande tient le pipeline », over a
// free pipeline as over a held one (dev, 2026-12-26). Each state of the locks is read against its own words.
import { describe, expect, it } from "vitest";
import i18next from "../../lib/unit-words";

import { waitingWords } from "./waiting";

await i18next.changeLanguage("fr");

const free = { held: false, stale: false, runUid: null, holder: null, command: null };
const locks = (lock: object = {}, pause = false) =>
  ({ pipelineLock: { ...free, ...lock }, sentinels: { pause } }) as unknown as Parameters<typeof waitingWords>[2];
const say = (key: string, facts?: Record<string, string>) => i18next.t(`panels.maintenance.waiting.${key}`, facts);
const real = { runUid: "mine", dryRun: false };

describe("a command that writes", () => {
  it("names the command that holds the writer's place", () => {
    const words = waitingWords(real, true, locks({ held: true, runUid: "other", holder: "maintenance", command: "library-gc" }));
    expect(words).toBe(say("behindCommand", { command: i18next.t("screens.maintenance.actions.library-gc.title") }));
  });

  it("names a pipeline run that holds it", () => {
    expect(waitingWords(real, true, locks({ held: true, runUid: "other", holder: "pipeline" })))
      .toBe(say("behind", { holder: say("holder.pipeline") }));
  });

  it("says that nothing else writes when nothing does, its own lock and a stale one included", () => {
    for (const lock of [{}, { held: true, runUid: "mine", holder: "maintenance" }, { held: true, stale: true, holder: "pipeline" }])
      expect(waitingWords(real, true, locks(lock))).toBe(say("free"));
  });

  it("says the pause", () => {
    expect(waitingWords(real, true, locks({}, true))).toBe(say("paused"));
  });

  it("names no cause while the locks are not read", () => {
    expect(waitingWords(real, true, undefined)).toBe(say("turn"));
  });
});

describe("a command that writes nothing", () => {
  it("waits for a place and never for the pipeline, a blank run as a read", () => {
    const held = locks({ held: true, runUid: "other", holder: "pipeline" });
    expect(waitingWords({ runUid: "mine", dryRun: true }, true, held)).toBe(say("place"));
    expect(waitingWords(real, false, held)).toBe(say("place"));
  });
});
