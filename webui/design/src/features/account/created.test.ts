// A creation that succeeded is said, on the list that already holds it.
//
// WHAT MAKES THIS NON-VACUOUS. The order is read on one trace: the list read again, the page left, then the words. And
// both creation pages are read for the call, with no way left to give the button back before the page is left.
import { QueryClient } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";

import { fillBridgeDoor, fillToastDoor } from "../../lib/shell-doors";
import { leaveCreated } from "./created";

const PAGES = import.meta.glob<string>("./*-create-screen.tsx", { query: "?raw", import: "default", eager: true });

afterEach(() => vi.unstubAllGlobals());

describe("a creation of « Comptes » that succeeded", () => {
  it("reads the list again, leaves the page, and says what was created", async () => {
    const trace: string[] = [];
    const client = new QueryClient();
    client.refetchQueries = async () => void trace.push("read");
    fillBridgeDoor({ back: () => trace.push("left") } as never);
    fillToastDoor({ show: ({ message }: { message: string }) => trace.push(message) } as never);

    vi.stubGlobal("location", { pathname: "/accounts/new" });

    await leaveCreated(client, "/accounts/new", "the account");

    expect(trace).toEqual(["read", "left", "the account"]);

    // LEFT WHILE IT WAS CREATED: said where the reader is, who is not sent back from there.
    vi.stubGlobal("location", { pathname: "/library" });
    trace.length = 0;
    await leaveCreated(client, "/accounts/new", "the account");
    expect(trace).toEqual(["read", "the account"]);
  });

  it("asks nothing of the form it leaves: what was typed was created", async () => {
    const { draftSteppedOff, keepDraft, sayDrawn } = await import("../../lib/screen-draft");
    keepDraft("/accounts/new", { name: "Nina" });
    sayDrawn("/accounts/new", { nameKey: "screens.accounts.accountCreate.title", waiting: 1 });
    fillBridgeDoor({ back: () => undefined } as never);
    vi.stubGlobal("location", { pathname: "/accounts/new" });

    await leaveCreated(new QueryClient(), "/accounts/new", "the account");

    expect(draftSteppedOff("/accounts/new", "/accounts")).toBeNull();
  });

  it("is said by both pages, their button still busy until the page is left", () => {
    expect(Object.keys(PAGES)).toHaveLength(2);
    for (const [page, source] of Object.entries(PAGES)) {
      const create = source.slice(source.indexOf("async function create()"));
      const said = create.indexOf("leaveCreated(client, ADDRESS, t(");
      expect(said, page).toBeGreaterThan(0);
      expect(create.slice(0, said), page).not.toContain("setSending(false)");
    }
  });
});
