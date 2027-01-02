// What the device's line in Profil and the offer at the application's opening both read
// of the server about notifications.
import { useQuery } from "@tanstack/react-query";
import { read } from "../../lib/query-client";
import type { components } from "../../contract/types";
import type { Preferences } from "./preference-toggle";
import { PREFERENCES_KEY, PUSH_CONFIGURATION_KEY } from "../../lib/query-keys";

/**
 * The account's switches, read from the server.
 *
 * @param enabled Whether the surface needs them now.
 * @returns The query.
 */
export function usePreferences(enabled = true) {
  return useQuery({
    queryKey: PREFERENCES_KEY,
    queryFn: () => read<Preferences>("/api/v1/notifications/preferences"),
    enabled,
  });
}

/** The deployment's public Web push configuration: one read for the application's start and the page that shows it. */
export const pushConfigurationQuery = {
  queryKey: PUSH_CONFIGURATION_KEY,
  queryFn: () => read<components["schemas"]["PushConfiguration"]>("/api/v1/notifications/web-config"),
};

/**
 * The deployment's public Web push configuration, read from the server.
 *
 * @param enabled Whether the surface needs it now.
 * @returns The query.
 */
export function usePushConfiguration(enabled = true) {
  return useQuery({ ...pushConfigurationQuery, enabled });
}
