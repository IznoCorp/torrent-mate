// A copy's line carries its bytes, and the size is written by the interface's one formatter.
//
// WHAT MAKES THIS NON-VACUOUS. The copy is a few bytes long: any figure rounded on the way to a tenth of a gigabyte
// reads « 0,0 Go ».
import i18next from "i18next";
import { describe, expect, it } from "vitest";
import "../i18n";
import { sizeOf } from "./byte-size";
import { resultBlocks } from "./command-result";

describe("a size inside a command's sentence", () => {
  it("is written from the exact bytes, where the sentence says", async () => {
    await i18next.changeLanguage("fr");
    const notes = [{ text: "Gardée : Disk1 (1080p, %size%)", size_bytes: 3_145_728 }, "Pourquoi"];

    const said = JSON.stringify(resultBlocks(JSON.stringify({ copy_groups: [{ title: "Film", notes }] })));

    expect(said).toContain(`Gardée : Disk1 (1080p, ${sizeOf(3_145_728)})`);
    expect(said).toContain("Pourquoi");
    expect(said).not.toContain("%size%");
  });
});
