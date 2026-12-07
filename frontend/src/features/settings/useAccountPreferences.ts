import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { accountApi } from "../../api/endpoints";
import type { AccountPreferences, PreferencesPatch } from "../../api/types";

export function timeZoneName(value: string): string | undefined {
  if (!/^[a-z][a-z\d_+./-]*$/i.test(value)) return undefined;
  try {
    return new Intl.DateTimeFormat("en", { timeZone: value }).resolvedOptions().timeZone;
  } catch {
    return undefined;
  }
}

async function loadPreferences(guest: AccountPreferences["locale"], signal: AbortSignal) {
  const value = await accountApi.preferences();
  signal.throwIfAborted();
  const timezone = timeZoneName(Intl.DateTimeFormat().resolvedOptions().timeZone) ?? "UTC";
  try {
    const initialized = await accountApi.updatePreferences({
      initialize: { timezone, ...(value.locale === null && guest ? { locale: guest } : {}) },
    });
    return { value: initialized, initializationFailed: false };
  } catch {
    // The GET still gives the authoritative locale on devices with a saved choice.
    return { value, initializationFailed: true };
  }
}

export function useAccountPreferences(userId: string | undefined, guest: AccountPreferences["locale"]) {
  const client = useQueryClient();
  const queryKey = ["account-preferences", userId];
  const read = useQuery({
    queryKey,
    enabled: Boolean(userId),
    queryFn: ({ signal }) => loadPreferences(guest, signal),
    staleTime: Infinity,
    retry: false,
  });
  const write = useMutation({
    mutationFn: (patch: PreferencesPatch) => accountApi.updatePreferences(patch),
    onSuccess: (value, _patch, { queryKey: requestKey }) => {
      if (client.getQueryData(requestKey)) client.setQueryData(requestKey, { value, initializationFailed: false });
    },
    onMutate: () => ({ queryKey }),
  });
  const pending = Boolean(userId) && (read.isFetching || write.isPending);
  return {
    value: read.data?.value,
    waiting: Boolean(userId) && read.isPending && read.isFetching,
    readFailed: read.isError || Boolean(read.data?.initializationFailed),
    writeFailed: write.isError,
    saved: write.isSuccess,
    pending,
    retry: () => write.isError ? write.mutate(write.variables) : void read.refetch(),
    update: (patch: PreferencesPatch) => write.mutate(patch),
  };
}
