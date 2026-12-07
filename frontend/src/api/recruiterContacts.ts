import { api } from "./client";
import type { components, operations } from "./schema";

type Schemas = components["schemas"];
export type RecipientKind = Schemas["RecipientKind"];
export type ContactChannelKind = Schemas["ContactChannelKind"];
export type ManagedRecipient = Schemas["ManagedRecipientOut"];
export type ContactDirectory = Schemas["ContactDirectoryOut"];
export type ContactQuota = Schemas["ContactQuotaOut"];
export type RevealedContact = Schemas["RevealedContactOut"];
type ConsentInput = operations["setRecruiterContactConsent"]["requestBody"]["content"]["application/json"];
type ChannelInput = operations["upsertRecruiterContactChannel"]["requestBody"]["content"]["application/json"];
type RevealInput = operations["revealRecruiterContact"]["requestBody"]["content"]["application/json"];

const management = (kind: RecipientKind) => `/employer/recruiter-contacts/${kind}`;
const directory = (vacancyId: string) => `/candidate/vacancies/${encodeURIComponent(vacancyId)}/recruiter-contacts`;
const noStore = { cache: "no-store" as const };

export const recruiterContactsApi = {
  get: (kind: RecipientKind) => api<ManagedRecipient>("GET", management(kind), noStore),
  consent: (kind: RecipientKind, body: ConsentInput) => api<ManagedRecipient>("PUT", `${management(kind)}/consent`, { ...noStore, body }),
  upsert: (kind: RecipientKind, channel: ContactChannelKind, body: ChannelInput) => api<ManagedRecipient>("PUT", `${management(kind)}/channels/${channel}`, { ...noStore, body }),
  remove: (kind: RecipientKind, channel: ContactChannelKind) => api<ManagedRecipient>("DELETE", `${management(kind)}/channels/${channel}`, noStore),
  list: (vacancyId: string) => api<ContactDirectory>("GET", directory(vacancyId), noStore),
  quota: () => api<ContactQuota>("GET", "/candidate/recruiter-contacts/quota", noStore),
  reveal: (vacancyId: string, recipientId: string, body: RevealInput) => api<RevealedContact>("POST", `${directory(vacancyId)}/${encodeURIComponent(recipientId)}/reveal`, { ...noStore, body }),
};
