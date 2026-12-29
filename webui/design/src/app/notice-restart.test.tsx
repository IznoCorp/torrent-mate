// The notice of a lost connection leaves the word to the restart its reader asked.
//
// WHAT THIS HOLDS. « Cet écran ne se met plus à jour : la connexion au serveur est perdue » stood in red over a restart
// just confirmed (played on dev, 2026-12-26). A connection lost for any other reason, and a session refused, are said.
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import { sayRestartUnderWay } from "../lib/restart-under-way";

const link = vi.hoisted(() => ({ condition: "lost", signedOut: false }));
vi.mock("../lib/relay-condition", () => {
  const read = () => link;
  return { readCondition: read, subscribeToCondition: () => () => undefined, reportCondition: vi.fn() };
});
vi.mock("../lib/relay", () => ({ reconnectNow: vi.fn() }));
vi.mock("../lib/navigate", () => ({ go: vi.fn() }));
vi.mock("react", async (importOriginal) => {
  const react = await importOriginal<typeof import("react")>();
  // THE SERVER PASS asks for a server snapshot the app never needs: the client's stands for it.
  return { ...react, useSyncExternalStore: (_subscribe: unknown, read: () => unknown) => read() };
});

/** The notice as drawn now. */
async function notice(): Promise<string> {
  const { ConnectionNotice } = await import("./connection-notice");
  return renderToStaticMarkup(createElement(ConnectionNotice));
}

beforeEach(() => {
  link.condition = "lost";
  link.signedOut = false;
});
afterEach(() => sayRestartUnderWay(false));

describe("the connection's notice", () => {
  it("is silent about the connection the restart asked here has cut, and speaks again after it", async () => {
    expect(await notice()).not.toBe("");
    sayRestartUnderWay(true);
    expect(await notice()).toBe("");
    sayRestartUnderWay(false);
    expect(await notice()).not.toBe("");
  });

  it("is silent about the session the person has just closed, never about one that ended by itself", async () => {
    link.condition = "refused";
    expect(await notice()).not.toBe("");
    link.signedOut = true;
    expect(await notice()).toBe("");
  });

  it("still says a session refused while a restart runs", async () => {
    link.condition = "refused";
    sayRestartUnderWay(true);
    expect(await notice()).not.toBe("");
  });
});
