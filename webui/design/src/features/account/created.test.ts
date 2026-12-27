// A creation that succeeded is said, on the list that already holds it.
//
// WHAT MAKES THIS NON-VACUOUS. The order is read on one trace: the list read again, the page left, then the words. And
// both creation pages are read for the call, with no way left to give the button back before the page is left.
import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";

import { fillBridgeDoor, fillToastDoor } from "../../lib/shell-doors";
import { leaveCreated } from "./created";

const PAGES = import.meta.glob<string>("./*-create-screen.tsx", { query: "?raw", import: "default", eager: true });

describe("a creation of « Comptes » that succeeded", () => {
  it("reads the list again, leaves the page, and says what was created", async () => {
    const trace: string[] = [];
    const client = new QueryClient();
    client.refetchQueries = async () => void trace.push("read");
    fillBridgeDoor({ back: () => trace.push("left") } as never);
    fillToastDoor({ show: ({ message }: { message: string }) => trace.push(message) } as never);

    await leaveCreated(client, "the account");

    expect(trace).toEqual(["read", "left", "the account"]);
  });

  it("is said by both pages, their button still busy until the page is left", () => {
    expect(Object.keys(PAGES)).toHaveLength(2);
    for (const [page, source] of Object.entries(PAGES)) {
      const create = source.slice(source.indexOf("async function create()"));
      const said = create.indexOf("leaveCreated(client, t(");
      expect(said, page).toBeGreaterThan(0);
      expect(create.slice(0, said), page).not.toContain("setSending(false)");
    }
  });
});
