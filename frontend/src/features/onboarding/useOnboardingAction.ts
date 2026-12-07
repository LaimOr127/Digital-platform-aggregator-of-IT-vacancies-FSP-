import { useMutation, useQueryClient } from "@tanstack/react-query";
import { tokenSubject } from "../../api/client";
import { accountApi } from "../../api/endpoints";
import { session } from "../../api/session";
import type { OnboardingAction, OnboardingProgress } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";

type Role = OnboardingProgress["role"];

export const onboardingQueryKey = (userId: string, role: Role) => ["account-onboarding", userId, role] as const;

export function useOnboardingAction(role: Role, action: OnboardingAction["action"]) {
  const { user } = useAuth();
  const userId = user?.role === role ? user.id : undefined;
  const client = useQueryClient();
  const queryKey = onboardingQueryKey(userId ?? "", role);
  const mutation = useMutation({
    scope: { id: queryKey.join(":") },
    mutationFn: ({ sourceId, owner }: { sourceId: OnboardingAction["source_id"]; owner: string }) =>
      accountApi.recordOnboardingAction({ action, source_id: sourceId }, owner),
    onSuccess: async (progress, { owner }) => {
      if (progress.role !== role || tokenSubject(session.get()) !== owner) return;
      const key = onboardingQueryKey(owner, role);
      await client.cancelQueries({ queryKey: key, exact: true });
      if (tokenSubject(session.get()) === owner) client.setQueryData(key, progress);
    },
  });

  function report(sourceId: OnboardingAction["source_id"]) {
    if (!sourceId || !userId || mutation.isPending || tokenSubject(session.get()) !== userId) return;
    mutation.mutate({ sourceId, owner: userId });
  }

  return {
    report,
    failed: mutation.isError && mutation.variables.owner === userId,
    retry: () => {
      const request = mutation.variables;
      if (request && request.owner === userId) report(request.sourceId);
    },
  };
}
