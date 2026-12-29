// Whether the state a notice tells of has ended since.
//
// A notice stays in « Avis » once its cause is gone. « Le superviseur n'a pas démarré […] et il reste arrêté » stood
// there two weeks after the engine had started again, while Système said « joignable ». The facts Système draws are
// read here, by who may see them, and a state read as over after the notice was raised is said over. What no read
// establishes is not claimed: such a notice is only told in the past.
import { useQueries } from "@tanstack/react-query";
import i18next from "i18next";
import type { Schemas } from "../../lib/contract-schemas";
import { read } from "../../lib/query-client";
import { useRights } from "./queries";

type Notice = Pick<Schemas["Notice"], "code" | "params" | "createdAt">;
type Component = Pick<Schemas["ServiceFact"] | Schemas["DependencyFact"], "id" | "state" | "checkedAt">;

/** What the application reads of the machine now. */
export type StateFacts = {
  /** The services and the dependencies, each with when it was last looked at. */
  components: readonly { id: string; state: Component["state"]; checkedAt: Component["checkedAt"] }[];
  /** The disks. */
  disks: readonly Pick<Schemas["DiskFact"], "id" | "state">[];
  /** When the disks were read, epoch seconds. */
  disksReadAt: number;
};

const SUPERVISOR = "supervisor";
const MILLISECONDS = 1000;

/** The addresses Système reads the same facts at: one cached answer for both. */
const ADDRESSES = ["/api/v1/system/services", "/api/v1/system/dependencies", "/api/v1/maintenance/disks"] as const;

/** Whether a notice tells of a state of the machine. */
const ofAState = (notice: Notice) => /^system\.(supervisor|disk_full|service_down)/.test(notice.code);

/**
 * The machine's state, read while a notice may be answered by it and the account may see it.
 *
 * @param notices The notices drawn.
 * @returns What was read, nothing before the reads answer nor without the right; and whether one is still awaited.
 */
export function useStateFacts(notices: readonly Notice[]): StateFacts & { awaited: boolean } {
  const enabled = useRights().holds("system.view") && notices.some(ofAState);
  const [services, dependencies, disks] = useQueries({
    queries: ADDRESSES.map((address) => ({ queryKey: [address], queryFn: () => read<unknown>(address), enabled })),
  });
  const listed = <Fact>(answer: { data?: unknown; isError: boolean }): Fact[] =>
    enabled && !answer.isError && Array.isArray(answer.data) ? (answer.data as Fact[]) : [];
  return {
    components: [...listed<Component>(services!), ...listed<Component>(dependencies!)],
    disks: listed<Schemas["DiskFact"]>(disks!),
    disksReadAt: disks!.dataUpdatedAt / MILLISECONDS,
    awaited: enabled && [services!, dependencies!, disks!].some((answer) => answer.isPending),
  };
}

/**
 * What a notice's row says of a state that ended since.
 *
 * @param notice The notice.
 * @param facts What the application reads of the machine now.
 * @returns The sentence, or null where nothing read says that it ended.
 */
export function endedSince(notice: Notice, facts: StateFacts): string | null {
  const answers = (id: string | undefined) => facts.components.some(
    (one) => one.id === id && one.state === "reachable" && (one.checkedAt ?? 0) > notice.createdAt,
  );
  const disks = (notice.params.disk ?? "").split(/,\s*/);
  const stand = (states: readonly string[]) => facts.disksReadAt > notice.createdAt
    && disks.every((id) => facts.disks.some((one) => one.id === id && states.includes(one.state)));
  const over: Readonly<Record<string, () => boolean>> = {
    "system.supervisor.boot_refused": () => answers(SUPERVISOR),
    "system.supervisor_down": () => answers(SUPERVISOR),
    "system.service_down": () => answers(notice.params.service),
    "system.service_down.key_refused": () => answers(notice.params.service),
    // THE FLOOR A FOLLOWED DOWNLOAD NEEDS is its own: a disk with room for the rest says nothing of it.
    "system.disk_full": () => stand(["room"]),
    "system.service_down.disk_unmounted": () => stand(["room", "nearly_full"]),
    "system.service_down.disks_unmounted": () => stand(["room", "nearly_full"]),
  };
  if (!over[notice.code]?.()) return null;
  return i18next.t(`noticeEnded.${notice.code.replaceAll(".", "_")}`);
}
