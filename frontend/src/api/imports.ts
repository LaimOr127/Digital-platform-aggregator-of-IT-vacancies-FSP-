import { api } from "./client";
import type { components } from "./import-schema";

type Schemas = components["schemas"];
export type ImportBatch = Schemas["ImportBatchOut"];
export type ImportBatchIn = Schemas["ImportBatchIn"];
export type ImportItem = Schemas["ImportItemOut"];
export type ImportSource = ImportItem["kind"];
export type ImportField = Schemas["ImportFieldOut"];
export type ImportSelection = Schemas["ImportSelection"];
export type ImportApplyIn = Schemas["ImportApplyIn"];
export type AppliedFields = Schemas["ImportApplyOut"]["changed_fields"];
export type ImportCapability = Schemas["ImportSourceCapability"];
export type ImportGrant = Schemas["ImportGrantOut"];
export type ExternalProof = Schemas["ExternalProofIn"];
export type ExternalChallenge = Schemas["ExternalChallengeOut"];

const batches = "/candidate/import/batches";
const login = "/auth/login/external";
const link = "/account/identities";
const grants = `${batches}/grants`;
const listBatch = (id: string) => `${batches}/${encodeURIComponent(id)}`;
const itemPath = (batch: string, item: string) => `${listBatch(batch)}/items/${encodeURIComponent(item)}`;
const idempotency = (key: string) => ({ "Idempotency-Key": key });

export const importApi = {
  capabilities: () => api<Schemas["ImportCapabilities"]>("GET", `${batches}/capabilities`),
  create: (body: ImportBatchIn, key: string) =>
    api<ImportBatch>("POST", batches, { body, headers: idempotency(key), auth: "once" }),
  get: (batch: string, signal?: AbortSignal) => api<ImportBatch>("GET", listBatch(batch), { signal }),
  upload: (batch: string, item: string, attempt: string, file: File) => {
    const body = new FormData();
    body.set("file", file);
    body.set("expected_attempt_id", attempt);
    return api<ImportBatch>("PUT", `${itemPath(batch, item)}/file`, { body, auth: "once" });
  },
  retry: (batch: string, item: string, body: Schemas["ImportRetryIn"], key: string) =>
    api<ImportBatch>("POST", `${itemPath(batch, item)}/retry`, { body, headers: idempotency(key), auth: "once" }),
  apply: (batch: string, body: ImportApplyIn, key: string) =>
    api<Schemas["ImportApplyOut"]>("POST", `${listBatch(batch)}/apply`, { body, headers: idempotency(key), auth: "once" }),
  listGrants: () => api<ImportGrant[]>("GET", grants),
  grantLocal: (body: Schemas["LocalImportGrantIn"]) => api<ImportGrant>("POST", grants, { body, auth: "once" }),
  revokeGrant: (id: string) => api<void>("DELETE", `${grants}/${encodeURIComponent(id)}`, { auth: "once" }),
};

export const externalApi = {
  login: (body: Schemas["ExternalLoginIn"]) => api<ExternalChallenge>("POST", `${login}/start`, { body, auth: "anonymous" }),
  completeLogin: (body: ExternalProof) => api<Schemas["ExternalLoginOut"]>("POST", `${login}/complete`, { body, auth: "anonymous" }),
  listIdentities: () => api<Schemas["ExternalIdentityOut"][]>("GET", link),
  link: (body: Schemas["ExternalLinkStartIn"]) =>
    api<ExternalChallenge>("POST", `${link}/start`, { body, auth: "once" }),
  completeLink: (body: ExternalProof) => api<Schemas["ExternalLinkCompleteOut"]>("POST", `${link}/complete`, { body, auth: "once" }),
  unlink: (id: string) => api<void>("DELETE", `${link}/${encodeURIComponent(id)}`, { auth: "once" }),
  grant: (body: Schemas["ExternalStartIn"]) => api<ExternalChallenge>("POST", `${grants}/start`, { body, auth: "once" }),
  completeGrant: (body: ExternalProof) => api<Schemas["ImportGrantCompleteOut"]>("POST", `${grants}/complete`, { body, auth: "once" }),
};
