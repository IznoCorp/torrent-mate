// What a server event refreshes on this feature.
//
// A SAVE MADE ELSEWHERE — another operator, another screen — moves what the
// settings read answers. The pending edits are not that read: they stay, and
// the save compares the version each was made on, so a refresh never lets an
// edit overwrite a change nobody saw.
import type { LiveRule } from "../../lib/live-rule";
import { GENERAL_PROFILE_KEY, RANKING_FILE_KEY, SECRETS_KEY, SETTINGS_KEY, SETTINGS_STATUS_KEY } from "../../lib/query-keys";

/** What a server event refreshes on the configuration. */
export const settingsLiveRules: readonly LiveRule[] = [
  {
    types: ["ConfigurationChanged"],
    keys: [SETTINGS_KEY, SETTINGS_STATUS_KEY, SECRETS_KEY, RANKING_FILE_KEY, GENERAL_PROFILE_KEY],
    because:
      "a save was written and committed (K8-G12), a secret was set, or a service started on what is on disk: the "
      + "settings, the ranking file's content, the general quality profile, which secrets are set and whether a restart is owed are read again",
  },
];
