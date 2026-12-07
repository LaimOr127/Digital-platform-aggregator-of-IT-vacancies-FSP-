import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { myApplicationsApi } from "../../../api/endpoints";
import { ApiError } from "../../../api/errors";
import { useCursorList } from "../../../api/queries";
import type { ApplicationDirection, BoardFilters, ComplaintInput } from "../../../api/types";

const MINE = ["my-applications"] as const;
const BOARD = ["vacancy-board"] as const;

export const useMyApplications = (direction: ApplicationDirection) =>
  useCursorList([...MINE, direction], (cursor) => myApplicationsApi.list({ direction }, cursor));

export const useVacancyBoard = (filters: BoardFilters) =>
  useCursorList([...BOARD, filters], (cursor) => myApplicationsApi.vacancies(filters, cursor), { keepPrevious: true });

export const useVacancy = (id: string) => useQuery({
  queryKey: [...BOARD, id],
  queryFn: () => myApplicationsApi.vacancy(id),
  retry: (attempt, error) => attempt < 1 && !(error instanceof ApiError && error.status === 404),
});

/** Ответ или отклик меняет и список обращений, и отметки в ленте вакансий. */
function useMineMutation<A>(fn: (arg: A) => Promise<unknown>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSuccess: () => Promise.all([MINE, BOARD].map((queryKey) => client.invalidateQueries({ queryKey }))),
  });
}

export const useAcceptInvitation = () => useMineMutation(myApplicationsApi.accept);
export const useDeclineInvitation = () =>
  useMineMutation(({ id, reason }: { id: string; reason: string }) => myApplicationsApi.decline(id, reason));
export const useWithdrawResponse = () => useMineMutation(myApplicationsApi.withdraw);
export const useRespond = () =>
  useMineMutation(({ id, message }: { id: string; message: string }) => myApplicationsApi.respond(id, message));

export const useComplain = () =>
  useMutation({
    mutationFn: ({ id, body }: { id: string; body: ComplaintInput }) => myApplicationsApi.complain(id, body),
  });
