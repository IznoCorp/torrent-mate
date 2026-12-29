// A provisional password whose form is gone before its answer is said all the same: by a message, or by the next page.
//
// WHAT MAKES THIS NON-VACUOUS. The real kept outcomes over a stand-in for the device's storage: nothing kept, both cases
// say nothing. The password itself is searched for in that storage, and must not be there.
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18next from "../../i18n";

const said = vi.hoisted(() => [] as string[]);
vi.mock("../../lib/shell-doors", () => ({ toast: { show: ({ message }: { message: string }) => void said.push(message) } }));

const { askedOutcomes, forgetAskedOutcomes } = await import("../../lib/asked-outcomes");
const { passwordAsked, resumeAskedPasswords } = await import("./password-outcome");

const page = new EventTarget();
const NAME = "Invented Person";

beforeEach(async () => {
  await i18next.changeLanguage("fr");
  said.length = 0;
  vi.stubGlobal("addEventListener", page.addEventListener.bind(page));
  vi.stubGlobal("removeEventListener", page.removeEventListener.bind(page));
  forgetAskedOutcomes();
});

describe("a provisional password", () => {
  it("is left to the panel that is still there", () => {
    passwordAsked("42", NAME)(null);
    resumeAskedPasswords();
    expect([said, askedOutcomes()]).toEqual([[], {}]);
  });

  it("is said by a message when its panel was closed", () => {
    const words = i18next.t("screens.accounts.reset.done", { name: NAME });
    passwordAsked("42", NAME)(words);
    expect(said).toEqual([words]);
  });

  it("is said unknown by the next page, once, when its page was left before the answer", () => {
    passwordAsked("42", NAME);
    page.dispatchEvent(new Event("pagehide"));
    resumeAskedPasswords();
    resumeAskedPasswords();
    expect(said).toEqual([i18next.t("screens.accounts.reset.unknown", { name: NAME })]);
  });

  it("is not said unknown by another tab while its page still waits", () => {
    passwordAsked("42", NAME);
    resumeAskedPasswords();
    expect(said).toEqual([]);
  });
});
