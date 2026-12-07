import { ApiError } from "../../../api/errors";
import type { ImportBatch, ImportGrant, ImportSelection, ImportSource } from "../../../api/imports";
import { uuidPattern } from "../../../lib/ids";
import { providerName } from "../../auth/externalFlow";

export const importsPath = "/app/imports";
export const newImportPath = `${importsPath}/new`;
export const batchPath = (id: string) => `${importsPath}/${id}`;
export const maxUploadBytes = 5 * 1024 * 1024;

export type MemoryFiles = Map<string, { file: File; attempt: string; started?: boolean }>;
export type ImportHistory = { importGrant?: ImportGrant; actorId?: string; externalDenied?: boolean };

export function currentGrant(state: ImportHistory | null, actorId: string): ImportGrant | undefined {
  const grant = state?.actorId === actorId ? state.importGrant : undefined;
  return grant?.scope === "import_profile" && uuidPattern.test(grant.grant_id) ? grant : undefined;
}

export function unknownOutcome(error: unknown): boolean {
  return !(error instanceof ApiError) || error.status >= 500 || error.status === 408;
}

export function validFile(file: File, max = maxUploadBytes, formats = ["pdf", "docx"]): boolean {
  return file.size > 0 && file.size <= Math.min(max, maxUploadBytes)
    && formats.includes(file.name.split(".").at(-1)?.toLowerCase() ?? "");
}

export function keepSelections(batch: ImportBatch, selected: Record<string, string>): ImportSelection[] {
  return batch.fields.flatMap(({ field, locked, variants }) => {
    const option = variants.find(({ option_id }) => option_id === selected[field]);
    return !locked && option ? [{ field, option_id: option.option_id }] : [];
  });
}

export function sourceLabel(kind: ImportSource, t: ReturnType<typeof import("../../../i18n/useScreenCopy").useScreenCopy>) {
  if (kind === "file") return t("Файл");
  if (kind === "fsp") return t("ФСП");
  return providerName(kind);
}
