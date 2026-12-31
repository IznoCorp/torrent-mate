// A panel's address the account has no right to is answered as one whose subject does not exist.
//
// WHAT MAKES THIS NON-VACUOUS. The read a typed `?panel=` asks for is refused 403, and the refusal was said as a server
// in trouble, or as a right the account lacks: either told that something stands at that address (operator, « no right,
// not visible »). An outage is still said as one.
import { QueryClient } from "@tanstack/react-query";
import i18next from "i18next";
import { describe, expect, it } from "vitest";
import "../lib/unit-words";
import { registerProducer } from "../ui/panel/contract";
import { notOpenedWords, notReopenedWords } from "./panel-readers";

const READ = ["/api/v1/invented"];
registerProducer("invented", { produce: () => null, needs: [{ queryKey: READ }] as never, followsEvents: true });

/** What is said once the panel's read failed with a status. */
async function said(status: number, code?: string): Promise<[string, string]> {
  const client = new QueryClient();
  const queryFn = () => Promise.reject({ status, title: "", detail: "", code, params: { rights: ["accounts.manage"] } });
  await client.fetchQuery({ queryKey: READ, queryFn, retry: false }).catch(() => undefined);
  return [notOpenedWords(client, "invented", "x"), notReopenedWords(client, "invented", "x")];
}

describe("a panel's address whose read failed", () => {
  it("is answered as an unknown one where the right is missing", async () => {
    const [words, unknown] = await said(403, "right.missing");
    expect(words).toBe(unknown);
  });

  it("is said as an outage where the server failed", async () => {
    const [words, unknown] = await said(503);
    expect(words).not.toBe(unknown);
  });
});

describe("the address of a journey no read serves any more", () => {
  it.each(["journey", "acquisition"])("says a late tap on a notification (%s) that it is over, and sends to no card", (kind) => {
    const words = notReopenedWords(new QueryClient(), kind, "4b1d");
    expect(words).toBe(i18next.t("navigation.journeyOver"));
    expect(words).not.toBe(i18next.t("navigation.panelNotReopened"));
  });
});
