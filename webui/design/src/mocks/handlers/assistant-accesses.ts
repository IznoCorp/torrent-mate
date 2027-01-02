// « Accès pour un assistant »: the named accesses an account gives an assistant.
//
// THE MAQUETTE HOLDS NONE until one is created, and what it answers as a key opens nothing. A key is answered by
// the creation alone, never by the list, as the server's.
import { DELETE, GET, POST, field, route } from "./shared";
import { refused, type MockRoute } from "../router";
import { mockState } from "../state";
import type { components } from "../../contract/types";

type Access = components["schemas"]["AssistantAccess"];

const NOT_FOUND = 404;
const MILLISECONDS = 1000;
const SECONDS_PER_DAY = 86_400;
const DEFAULT_DAYS = 90;

const held = new WeakMap<object, { next: number; accesses: Access[] }>();

/**
 * The subject, empty once per layer state.
 *
 * @returns The accesses the layer holds now.
 */
function subject(): { next: number; accesses: Access[] } {
  const owner = mockState();
  let found = held.get(owner);
  if (!found) {
    found = { next: 1, accesses: [] };
    held.set(owner, found);
  }
  return found;
}

export function assistantAccessRoutes(): MockRoute[] {
  return [
    route("readAssistantAccesses", GET, "/auth/assistant-accesses", () =>
      ({ enabled: true, path: "/mcp", accesses: subject().accesses })),
    route("createAssistantAccess", POST, "/auth/assistant-accesses", (request) => {
      const state = subject();
      const now = Math.floor(Date.now() / MILLISECONDS);
      const days = Number(field(request.body, "days") ?? DEFAULT_DAYS);
      const access: Access = {
        id: state.next, name: String(field(request.body, "name")),
        reach: field(request.body, "reach") === "full" ? "full" : "read",
        createdAt: now, expiresAt: now + days * SECONDS_PER_DAY, expired: false,
      };
      state.next += 1;
      state.accesses = [access, ...state.accesses];
      return { key: `tma_mock_key_${access.id}_opens_nothing`, access };
    }),
    route("revokeAssistantAccess", DELETE, "/auth/assistant-accesses/{accessId}", (request) => {
      const state = subject();
      const kept = state.accesses.filter((one) => String(one.id) !== request.parameters.accessId);
      if (kept.length === state.accesses.length) return refused(NOT_FOUND, "no access answers this number", "access.unknown");
      state.accesses = kept;
      return { ok: true };
    }),
  ];
}
