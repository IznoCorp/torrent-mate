// A right removed while a television's remote is open says so, in one sentence; an address opened without the right
// still answers as one nobody serves.
import { createElement, type ComponentType } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

import i18next from "../i18n";

/** What each read of the account's rights answers, in turn; the last one stays. */
const account = vi.hoisted(() => ({ answers: [] as boolean[] }));

vi.mock("../lib/account", () => ({
  useRights: () => {
    const held = account.answers.length > 1 ? account.answers.shift()! : account.answers[0]!;
    return { known: true, holds: () => held, holdsAny: () => held };
  },
}));
vi.mock("../app/screen-gate", () => ({ gatedScreen: () => () => createElement("p", { "data-part": "gated" }) }));
vi.mock("../features/playback/device-screen", () => ({ DeviceScreen: () => null }));
vi.mock("../app/root-route", async () => {
  const { createRootRoute } = await import("@tanstack/react-router");
  return { rootRoute: createRootRoute() };
});

const { playbackDeviceRoute } = await import("./playback");
const drawn = () => renderToStaticMarkup(createElement(playbackDeviceRoute.options.component as ComponentType));

beforeEach(async () => {
  await i18next.changeLanguage("fr");
});

describe("a television's remote", () => {
  it("says the right was removed, where it was open", () => {
    // Held as the screen is first drawn, removed at the next reading.
    account.answers = [true, false];
    const html = drawn();
    expect(html).toContain('data-part="remote/withdrawn"');
    expect(html).toContain("La télécommande n&#x27;est plus ouverte à votre compte"); // french-ok: rendered copy
    expect(html).not.toContain('data-part="gated"');
  });

  it("never says it to an account that arrives without the right", () => {
    account.answers = [false];
    expect(drawn()).toContain('data-part="gated"');
  });

  it("is drawn as usual while the right is held", () => {
    account.answers = [true];
    expect(drawn()).toContain('data-part="gated"');
  });
});
