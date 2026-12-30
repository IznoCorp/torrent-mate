// A copy onto a disk says what it does, how much of it is done and how long it still takes — and never an estimate
// nothing founds, nor a bar over a filing that has not begun.
import { beforeEach, describe, expect, it } from "vitest";
import i18next from "../i18n";
import { momentOf } from "./clock";
import { filingCardLine, filingDetails, filingLine, filingShare, type FilingProgress } from "./filing-progress";

const GIB = 1024 ** 3;
const NOW = 1790000000000;
const COPY: FilingProgress = {
  item: "An Invented Title (2024)", disk: "Disk1", folder: "movies/An Invented Title (2024)", state: "copying",
  since: NOW / 1000 - 600, bytesDone: 5 * GIB, bytesTotal: 12 * GIB, etaSeconds: 480, position: null, queueLength: null,
};

/** The sentence of a copy, its unbreakable spaces read as spaces. */
const said = (over: Partial<FilingProgress> = {}): string => filingLine({ ...COPY, ...over }, NOW).replace(/ /g, " ");

beforeEach(async () => {
  await i18next.changeLanguage("en");
});

describe("a copy under way, in its sentence", () => {
  it("says the bytes over the total, the share, the disk and the time left", () => {
    expect(said()).toBe("Copying to Disk1: 5.0 GiB of 12 GiB (41%), about 8 min left");
  });

  it("says a long time in hours and a short one in words", () => {
    expect(said({ etaSeconds: 3900 })).toContain("about 1 h 05 left");
    expect(said({ etaSeconds: 12 })).toMatch(/, less than a minute left$/);
  });

  it("says no time is known yet, never a guess, while the server founded none", () => {
    expect(said({ etaSeconds: null })).toBe("Copying to Disk1: 5.0 GiB of 12 GiB (41%), time left not known yet");
  });

  it("says a copy that no longer moves, and at what time it stopped: a page left open stays true", () => {
    const since = NOW / 1000 - 240;
    const stalled = { ...COPY, state: "stalled" as const, since, etaSeconds: null };
    const line = said(stalled);
    expect(line).toBe(`Copy to Disk1 stopped at 5.0 GiB of 12 GiB (41%): nothing copied since ${momentOf(since, new Date(NOW))}`);
    expect(line).toMatch(/since \d\d:\d\d$/);
    expect(filingLine(stalled, NOW + 60_000)).toBe(filingLine(stalled, NOW));
  });

  it("names the day of a stop the reader finds another day", () => {
    const line = said({ state: "stalled", since: NOW / 1000 - 3 * 86_400, etaSeconds: null });
    expect(line).toMatch(/since .+ at \d\d:\d\d$/);
  });

  it("says its place while it waits for its disk, and none where the server names none", () => {
    expect(said({ state: "waiting", bytesDone: 0, position: 2, queueLength: 3 }))
      .toBe("Waiting for Disk1 to be free: place 2 of 3 in that disk's queue");
    expect(said({ state: "waiting", bytesDone: 0 })).toBe("Waiting for Disk1 to be free before copying");
  });

  it("says the bytes cannot be measured where the copy cannot say them", () => {
    expect(said({ bytesDone: null, etaSeconds: null })).toBe("Copying to Disk1: 12 GiB to copy, progress cannot be measured");
  });

  it("says a copy taken up again, and one being put in place", () => {
    expect(said({ state: "resuming" })).toContain("checking what is already copied");
    expect(said({ state: "finishing", bytesDone: 12 * GIB })).toBe("Copy to Disk1 done (12 GiB), being put in place");
  });
});

describe("the bar of a copy", () => {
  it("never reads whole before its last byte", () => {
    expect(filingShare({ ...COPY, bytesDone: 12 * GIB - 1 })?.label).toBe("99%");
    expect(filingShare({ ...COPY, bytesDone: 12 * GIB })?.label).toBe("100%");
  });

  it("is not drawn for a filing that waits, nor for bytes nobody can count", () => {
    expect(filingShare({ ...COPY, state: "waiting", bytesDone: 0 })).toBeUndefined();
    expect(filingShare({ ...COPY, bytesDone: null })).toBeUndefined();
    expect(filingShare({ ...COPY, bytesTotal: 0, bytesDone: 0 })).toBeUndefined();
  });
});

describe("what the pages add under it", () => {
  it("is the turn of a run that files several media, then the folder", () => {
    expect(filingDetails({ ...COPY, position: 3, queueLength: 12 })).toEqual([
      "“An Invented Title (2024)”, medium 3 of 12 in this run",
      "Destination: Disk1, folder movies/An Invented Title (2024)",
    ]);
  });

  it("is the folder alone for a medium filed by itself, and for one whose sentence says its place already", () => {
    expect(filingDetails(COPY)).toHaveLength(1);
    expect(filingDetails({ ...COPY, state: "waiting", position: 2, queueLength: 3 })).toHaveLength(1);
  });
});

describe("the one line of a card", () => {
  const line = (over: Partial<FilingProgress>) => filingCardLine({ ...COPY, ...over }, NOW).replace(/[\u00a0\u202f]/g, " ");

  it("counts what is done in the total's unit, and leaves the disk's name to the journey", () => {
    const begun = { bytesTotal: 39 * GIB, bytesDone: 1021 * (GIB / 1024), etaSeconds: 72 * 60 };
    expect(line(begun)).toBe("1.0 of 39 GiB (2%), about 1 h 12 left");
    expect(line({ ...begun, bytesTotal: 1021 * (GIB / 1024), bytesDone: GIB / 2, etaSeconds: 20 }))
      .toBe("0.5 of 1.0 GiB (50%), nearly done");
  });

  it("invents no figure of a copy it cannot count, and no time it was not given", () => {
    expect(line({ bytesDone: null })).not.toMatch(/\d/);
    expect(line({ etaSeconds: null })).not.toContain("about");
  });
});
