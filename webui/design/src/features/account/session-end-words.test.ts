// « Mettre fin » in Profil (row 877): the confirmation named an unknown device as a person — « La session de
// Appareil inconnu » — and a session ended was answered by nothing.
//
// WHAT MAKES THIS NON-VACUOUS. The dialog's runs are read as the verb opens them, for a named and an unnamed
// device; the end is answered by the server, held, or refused, and only the answered end says it is done.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import "../../i18n";

type Run = { text: string; strong?: boolean };
type Opened = { body: { runs: Run[] }[]; actions: { run?: () => void }[] };

const shown = vi.hoisted(() => ({
  toasts: [] as string[],
  dialogs: [] as unknown[],
  answer: "done" as "done" | "held" | "refused",
  client: undefined as unknown,
}));
vi.mock("../../lib/shell-doors", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../lib/shell-doors")>()),
  toast: { show: ({ message }: { message: string }) => shown.toasts.push(message) },
  dialog: { open: (spec: unknown) => shown.dialogs.push(spec), close: () => undefined },
}));
vi.mock("../../lib/query-client", async (importOriginal) => {
  const real = await importOriginal<typeof import("../../lib/query-client")>();
  return {
    ...real,
    get sharedQueryClient() { return shown.client; },
    send: async () => {
      if (shown.answer === "held") return real.HELD;
      if (shown.answer === "refused") throw new Error("refused");
      return null;
    },
  };
});

const { openEndConfirm, WORDS } = await import("./session-end");
const { SESSIONS_KEY } = await import("../../lib/query-keys");

/** The sessions the list drew: the current one, one named device, one the server does not name. */
function seed(): void {
  const client = new QueryClient();
  client.setQueryData(SESSIONS_KEY, { sessions: [
    { id: 1, current: true, device: "Tablet One", lastSeenAt: 1 },
    { id: 2, current: false, device: "Reader One", lastSeenAt: 1 },
    { id: 3, current: false, device: null, lastSeenAt: 1 },
  ] });
  shown.client = client;
}

/** The text of the last dialog opened, its runs joined. */
function lastDialog(): { text: string; strong: string[]; opened: Opened } {
  const opened = shown.dialogs.at(-1) as Opened;
  const runs = opened.body.flatMap((paragraph) => paragraph.runs);
  return { text: runs.map((one) => one.text).join(""), strong: runs.filter((one) => one.strong).map((one) => one.text), opened };
}

describe("the confirmation of a session's end", () => {
  beforeEach(async () => {
    await i18next.changeLanguage("fr");
    shown.toasts.length = 0;
    shown.dialogs.length = 0;
    seed();
  });

  it("names the device after its caption, never as a person", () => {
    openEndConfirm(2);
    const { text, strong } = lastDialog();
    expect(strong).toEqual(["Reader One"]);
    expect(text.startsWith(`${i18next.t(`${WORDS}.confirm.device`)}Reader One`)).toBe(true);
    expect(text).toContain(i18next.t(`${WORDS}.confirm.body`));
  });

  it("says a device the server does not name is unnamed", () => {
    openEndConfirm(3);
    const { strong } = lastDialog();
    expect(strong).toEqual([i18next.t(`${WORDS}.confirm.unnamedDevice`)]);
    expect(strong).not.toEqual([i18next.t(`${WORDS}.unknownDevice`)]);
  });

  it("says the session ended once the server answered, and only then", async () => {
    for (const answer of ["held", "refused", "done"] as const) {
      shown.answer = answer;
      openEndConfirm(2);
      lastDialog().opened.actions[0].run?.();
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(shown.toasts).toEqual(answer === "done" ? [i18next.t(`${WORDS}.ended`)] : []);
    }
  });
});
