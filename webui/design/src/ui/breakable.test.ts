// Where a release name may wrap (preprod reading, 2026-12-26).
//
// WHAT MAKES THIS NON-VACUOUS. The torrent panel's « Nom » broke after EVERY dot, so a line could end on
// « 5. » and the next start on « 1 »: the audio layout cut between its digits. The name is split here with
// the pattern the panel hands `Breakable`.
import { describe, expect, it } from "vitest";
import { AFTER_A_DOT } from "./breakable";

/** The pattern the panel breaks a dotted name at. */
const pattern = (): RegExp => AFTER_A_DOT;

describe("a dotted release name", () => {
  it("may wrap after a dot, never between two digits", () => {
    expect("Mandibules.2020.FRENCH.DTS-HD.5.1.x264-GRP".split(pattern())).toEqual([
      "Mandibules.", "2020.", "FRENCH.", "DTS-HD.", "5.1.", "x264-GRP",
    ]);
  });

  it("keeps a version figure whole", () => {
    expect("DDP5.1.H.264".split(pattern())).toEqual(["DDP5.1.", "H.", "264"]);
  });
});
