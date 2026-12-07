import { externalApi, type ExternalChallenge, type ExternalProof } from "../../api/imports";
import { internalPortalNext } from "../../auth/portal";
import { uuidPattern } from "../../lib/ids";

export const externalCallbackPath = "/auth/external/callback";
const storageKey = "itmatch.external.operation";
const purposes = ["login", "link", "import_profile"] as const;
type Purpose = typeof purposes[number];
type Operation = { operation_id: string; purpose: Purpose };
export type ExternalCallbackInput = { purpose: Purpose; proof: ExternalProof | null };
export type ExternalProvider = { id: string; origin: string };

function authorizationOrigin(value: URL, allowLoopback: boolean): string | null {
  if (value.username || value.password) return null;
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(value.hostname);
  return value.protocol === "https:" || (allowLoopback && loopback && value.protocol === "http:")
    ? value.origin
    : null;
}

// Each purpose has its own allowlist of provider=origin entries. HTTP is limited to local Vite development.
export function configuredProviders(input: string | undefined, allowLoopback = import.meta.env.DEV): ExternalProvider[] {
  const providers = new Map<string, ExternalProvider>();
  for (const entry of input?.split(",") ?? []) {
    const [rawId, rawOrigin, extra] = entry.split("=");
    const id = rawId.trim();
    if (!/^[a-z0-9][a-z0-9_-]{0,39}$/.test(id) || !rawOrigin || extra !== undefined) continue;
    try {
      const url = new URL(rawOrigin.trim());
      const origin = authorizationOrigin(url, allowLoopback);
      if (origin && url.pathname === "/" && !url.search && !url.hash) providers.set(id, { id, origin });
    } catch {
      // An invalid configuration entry does not enable a provider.
    }
  }
  return [...providers.values()];
}

export const externalProviders = {
  login: configuredProviders(import.meta.env.VITE_EXTERNAL_LOGIN_PROVIDERS),
  link: configuredProviders(import.meta.env.VITE_EXTERNAL_LINK_PROVIDERS),
  import_profile: configuredProviders(import.meta.env.VITE_EXTERNAL_IMPORT_PROVIDERS),
};

export function providerName(id: string): string {
  const names = new Map([
    ["hh", "HeadHunter"], ["linkedin", "LinkedIn"], ["indeed", "Indeed"],
    ["boss_zhipin", "BOSS Zhipin"], ["zhaopin", "Zhaopin"], ["51job", "51job"],
  ]);
  return names.get(id) ?? id;
}

function redirect(purpose: Purpose, provider: ExternalProvider, challenge: ExternalChallenge) {
  const url = new URL(challenge.authorization_url);
  if (!uuidPattern.test(challenge.operation_id) || authorizationOrigin(url, import.meta.env.DEV) !== provider.origin) {
    throw new Error("Unexpected external authorization origin");
  }
  const operation: Operation = { operation_id: challenge.operation_id, purpose };
  sessionStorage.setItem(storageKey, JSON.stringify(operation));
  window.location.assign(url.href);
}

export async function startExternal(purpose: "login" | "import_profile", provider: ExternalProvider, next: string | null) {
  const body = { provider: provider.id, next: internalPortalNext(next) };
  const challenge = await (purpose === "login" ? externalApi.login(body) : externalApi.grant(body));
  redirect(purpose, provider, challenge);
}

export async function startLink(provider: ExternalProvider, next: string, currentPassword: string) {
  const response = externalApi.link({ provider: provider.id, next: internalPortalNext(next), current_password: currentPassword });
  currentPassword = "";
  redirect("link", provider, await response);
}

// Run before rendering the router so callback credentials cannot reach links or component state.
export function readExternalCallback(): ExternalCallbackInput | null {
  if (window.location.pathname !== externalCallbackPath) return null;
  const query = new URLSearchParams(window.location.search);
  if (window.location.search || window.location.hash) window.history.replaceState(window.history.state, "", externalCallbackPath);
  try {
    const raw = sessionStorage.getItem(storageKey);
    sessionStorage.removeItem(storageKey);
    if (!raw) return null;
    const operation = JSON.parse(raw) as Partial<Operation> | null;
    if (!operation?.operation_id || !uuidPattern.test(operation.operation_id)
        || !operation.purpose || !purposes.includes(operation.purpose)) return null;
    if (["state", "code", "error"].some((key) => query.getAll(key).length > 1)) return null;
    const state = query.get("state");
    const code = query.get("code");
    const error = query.get("error");
    if (!state || state.length > 2048 || (code !== null) === (error !== null)) return null;
    const proof = { operation_id: operation.operation_id, state };
    if (code !== null) return code && code.length <= 4096 ? { purpose: operation.purpose, proof: { ...proof, code } } : null;
    return error ? {
      purpose: operation.purpose,
      proof: { ...proof, error: error === "access_denied" ? "access_denied" : "provider_error" },
    } : null;
  } catch {
    return null;
  }
}
