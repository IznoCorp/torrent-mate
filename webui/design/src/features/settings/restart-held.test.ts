// « Redémarrer maintenant » with no network: the restart is held, and the interface says so, never « Service redémarré ».
//
// WHAT MAKES THIS NON-VACUOUS. `send()` answers its HELD sentinel for a write kept in the outbox, and the verb said
// « Service redémarré — les réglages sont pris en compte. » over a restart nobody had asked the service yet
// (BUGS.md, old row 666).
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "i18next";
import "../../i18n";

const shown = vi.hoisted(() => ({ toasts: [] as string[], answer: undefined as unknown, marked: 0 }));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) },
  dialog: { open: () => undefined, close: () => undefined },
  panel: { close: () => undefined, redraw: () => undefined, produce: () => undefined },
  redraw: () => undefined,
}));
vi.mock("../../lib/query-client", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/query-client")>()),
  send: async () => shown.answer,
  // THE STATUS, once the service is back on its new process: it owes no restart.
  read: async () => ({ restartRequired: false }),
  sharedQueryClient: { invalidateQueries: async () => void (shown.marked += 1) },
}));

const { settingsVerbs } = await import("./panel-setting");
const { HELD } = await import("../../lib/query-client");
const { RESTART_ASK_EVERY } = await import("./restart");
const { onEditsWritten } = await import("../../lib/pending-edits-door");
// WHAT A PAGE GOVERNED BY A SETTING HEARS: the trackers' page reads its rows again on it.
let heard = 0;
onEditsWritten(() => { heard += 1; });

describe("a restart asked of the service", () => {
  beforeEach(async () => {
    await i18next.changeLanguage("fr");
    shown.toasts.length = 0;
    shown.marked = 0;
    heard = 0;
  });

  it("is said held, not done, when the network kept it", async () => {
    shown.answer = HELD;

    await settingsVerbs.restart();

    expect(shown.toasts).toEqual([i18next.t("screens.settings.restartHeld")]);
    expect(shown.toasts[0]).not.toBe(i18next.t("screens.settings.restartDone"));
    // THE RESTART STAYS OWED: the status is not asked again as though the service had answered.
    expect(shown.marked).toBe(0);
    expect(heard).toBe(0);
  });

  it("is said done once the service answered that it owes no restart", async () => {
    shown.answer = undefined;
    vi.useFakeTimers();

    const restarted = settingsVerbs.restart();
    await vi.advanceTimersByTimeAsync(RESTART_ASK_EVERY);
    await restarted;
    vi.useRealTimers();

    expect(shown.toasts).toEqual([i18next.t("screens.settings.restartDone")]);
    expect(shown.marked).toBe(1);
    // A TRACKER'S ROW said « it takes effect at the restart » after the restart: read from the old process, never again.
    expect(heard).toBe(1);
  });
});
