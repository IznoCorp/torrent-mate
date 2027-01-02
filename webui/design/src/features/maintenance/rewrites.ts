// The commands that REWRITE texts and delete nothing, among those the server classes destructive.
//
// THE CLASS GATES, THE WORDS SAY. Such a command overwrites files, so it keeps the class's forced trial and its
// rights; « supprime » would be false of it. The one list of them, read by the row, the count and the panel.
import type { MaintenanceAction } from "./types";

const REWRITES: ReadonlySet<string> = new Set(["library-fix-nfo-language"]);

/**
 * What a command is said to risk.
 *
 * @param action The command and its class.
 * @returns The class's key, or `rewrite` for a destructive command that only rewrites texts.
 */
export function saidRisk(action: Pick<MaintenanceAction, "id" | "risk">): string {
  return action.risk === "destructive" && REWRITES.has(action.id) ? "rewrite" : action.risk;
}

/**
 * How many of these commands are said to delete.
 *
 * @param actions The commands.
 * @returns The count.
 */
export function deletingIn(actions: readonly Pick<MaintenanceAction, "id" | "risk">[]): number {
  return actions.filter((action) => saidRisk(action) === "destructive").length;
}
