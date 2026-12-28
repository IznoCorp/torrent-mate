// The panel of a schedule offers choices, says what they mean, and gives « Valider » the code (rehearsal, 2026-12-27).
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";
import { settingInWords } from "../../lib/setting-words";

vi.mock("../../lib/shell-doors", () => ({ toast: undefined }));
vi.mock("../../lib/store-access", () => ({ store: { touch: vi.fn() }, useStoreContent: () => 0 }));
const { ScheduleField } = await import("./schedule-field");

/** The field over one code. */
const drawn = (held: string, fallback?: string) => renderToStaticMarkup(
  createElement(ScheduleField, { id: "schedules:one", label: "one", held, fallback, onKeyDown: () => undefined }));

beforeEach(async () => void (await i18next.changeLanguage("fr")));

describe("a schedule's field", () => {
  it("offers the day and the time, and keeps the code where « Valider » reads it", () => {
    const html = drawn("0 1 * * 3");

    expect(html).toContain('data-part="field/schedule-weekday"');
    expect(html).toMatch(/type="time"[^>]*value="01:00"/);
    expect(html).toMatch(/<input type="hidden" data-part="field\/input" data-field="schedules:one"[^>]*value="0 1 \* \* 3"/);
    expect(html).toContain("le mercredi à 01 h 00"); // french-ok: the app's rendered output
  });

  it("opens on the code itself when no choice says it, with its meaning in words", () => {
    const html = drawn("0 3 1 * *");

    expect(html).toMatch(/data-part="field\/input"[^>]*type="text"[^>]*value="0 3 1 \* \*"/);
    expect(html).not.toContain('type="time"');
    expect(html).toContain("à 03 h 00, le 1er du mois"); // french-ok: the app's rendered output
  });

  // Preprod reading, 2026-12-27: the row then read « non défini », as if the job ran no more.
  it("says, once emptied, that the default schedule applies, and which", () => {
    expect(drawn("", "20 * * * *")).toContain("la tâche garde son horaire par défaut, toutes les heures, à la 20ᵉ minute"); // french-ok: rendered
  });

  // An emptied schedule is saved as none, and the job then runs at the catalogue's: « aucun passage » was untrue.
  it("says that a schedule left empty is the default one, as the saved value does", () => {
    const html = drawn("");

    expect(html).toContain("la tâche garde son horaire par défaut"); // french-ok: the app's rendered output
    expect(settingInWords("schedule", null)).toBe("horaire par défaut"); // french-ok: the app's rendered output
  });

  it("says a code that gives no run", () => {
    expect(drawn("61 25 * * *")).toContain(i18next.t("settings.field.schedule.unread"));
  });
});
