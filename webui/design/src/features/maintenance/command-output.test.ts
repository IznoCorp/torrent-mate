// What a run's output is parted into, over text as the real logger writes it (`personalscraper/logger.py`, escapes stripped).
import { describe, expect, it, vi } from "vitest";

vi.mock("../../lib/engine-drawing", () => ({ posterArtwork: () => null, useEngineDrawing: () => ({ icons: {} }) }));
const { splitOutput } = await import("./command-output");

const RULE = "─".repeat(21);
/** One exception as the logger draws it, its closing blank line included. */
const traceback = (...named: string[]) => [
  `╭${RULE} Traceback (most recent call last) ${RULE}─╮`,
  "│ /app/personalscraper/indexer/repair.py:9 in walk                             │",
  "│                                                                              │",
  "│ ❱  9 │   1 / 0                                                               │",
  `╰${"─".repeat(78)}╯`,
  ...named, "",
];
const WARNING = "2026-12-27T10:00:45.420025 [warning  ] item_failed                    path='x'";
const ERROR = "2026-12-27T10:00:45.456197 [error    ] boom                          ";
const split = (...lines: string[]) => splitOutput(lines.join("\n"));

describe("splitOutput", () => {
  it("keeps a warning's traceback with its line, and the summary alone in the command's text", () => {
    const { written, errors, log } = split(WARNING, ...traceback("ZeroDivisionError: division by zero"), "12 indexed");

    expect(written).toBe("12 indexed");
    expect(errors).toEqual([]);
    expect(log).toHaveLength(1);
    expect(log[0]).toMatch(/^2026.*item_failed[^]*Traceback[^]*ZeroDivisionError: division by zero$/);
  });

  it("names the error and its exception, without the traceback's box", () => {
    const { written, errors, log } = split(ERROR, ...traceback("OSError: cannot read the folder /a very long", "name"), "12 indexed");

    expect(written).toBe("12 indexed");
    expect(errors).toEqual(["boom\nOSError: cannot read the folder /a very long\nname"]);
    expect(log).toEqual([]);
  });

  it("follows a traceback through its cause and through a group's exceptions", () => {
    const { written, log } = split(
      WARNING, ...traceback("ZeroDivisionError: division by zero"),
      "The above exception was the direct cause of the following exception:", "", ...traceback("ExceptionGroup: two"),
      `╭${RULE} Sub-exception #1 ${RULE}╮`, "│ ValueError: a │", "╰──╯", "",
      WARNING, "12 indexed",
    );

    expect(written).toBe("12 indexed");
    expect(log).toHaveLength(2);
    expect(log[0]).toContain("ValueError: a");
  });

  it("leaves a traceback no log line announces in the command's text", () => {
    expect(split(WARNING, "", ...traceback("KeyError")).written).toContain("KeyError");
    expect(split(...traceback("KeyError")).written).toContain("KeyError");
  });

  it("keeps a table the command prints after a warning", () => {
    expect(split(WARNING, "╭──── Disks ────╮", "│ one │", "╰──╯").written).toContain("Disks");
  });
});
