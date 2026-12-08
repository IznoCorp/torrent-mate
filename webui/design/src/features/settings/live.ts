// What a server event refreshes on this feature.
//
// A SAVE MADE ELSEWHERE — another operator, another screen — moves what the
// settings read answers. The pending edits are not that read: they stay, and
// the save compares the version each was made on, so a refresh never lets an
// edit overwrite a change nobody saw.
import type { LiveExemptions, LiveRule } from "../../lib/live-rule";

/** What a server event refreshes on the configuration. */
export const settingsLiveRules: readonly LiveRule[] = [
  {
    types: ["ConfigurationChanged"],
    keys: [
      ["/api/v1/config/schema"],
      ["/api/v1/config/status"],
      ["/api/v1/config/files/ranking.json5"],
    ],
    because:
      "a save was written and committed (K8-G12): the settings, the ranking file's content and "
      + "whether a restart is owed are read again",
  },
];

/** What no event refreshes, and why. */
export const settingsLiveExemptions: LiveExemptions = {
  types: [],
  keys: ["/api/v1/config/secrets"],
  because:
    "a secret's write emits no event (K8 § 2.9: after a SAVE commits), and the interface that "
    + "wrote it reads the list again where it wrote",
};
