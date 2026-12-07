import { api } from "./client";
import type { components, operations } from "./schema";
type Schemas = components["schemas"];
export type CommercialCatalog = Schemas["CommercialCatalogOut"];
export type CommercialSubscription = Schemas["SubscriptionOut"];
export type CommercialRights = Schemas["CommercialRightsOut"];
export type TestCheckout = Schemas["CheckoutOut"];
type CheckoutInput = operations["createTestCheckout"]["requestBody"]["content"]["application/json"];
const base = "/account/commercial";
const noStore = { cache: "no-store" as const };
export const commercialApi = {
  catalog: () => api<CommercialCatalog>("GET", `${base}/catalog`, noStore),
  subscription: () => api<CommercialSubscription>("GET", `${base}/subscription`, noStore),
  rights: () => api<CommercialRights>("GET", `${base}/rights`, noStore),
  checkout: (body: CheckoutInput, key: string) => api<TestCheckout>("POST", `${base}/checkout`, { ...noStore, body, headers: { "Idempotency-Key": key } }),
  readCheckout: (id: string) => api<TestCheckout>("GET", `${base}/checkout/${encodeURIComponent(id)}`, noStore),
  cancel: () => api<CommercialSubscription>("POST", `${base}/subscription/cancel`, noStore),
};
