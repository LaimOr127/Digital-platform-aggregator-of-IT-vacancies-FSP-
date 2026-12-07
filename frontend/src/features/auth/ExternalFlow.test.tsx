import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { session } from "../../api/session";
import { AuthProvider } from "../../auth/AuthProvider";
import { json, renderWithApp } from "../../test/render";
import { LinkExternalButton } from "./ExternalActions";
import ExternalCallback from "./ExternalCallback";
import { configuredProviders, externalCallbackPath, readExternalCallback, type ExternalCallbackInput } from "./externalFlow";

const operation = "b97baea7-1a74-4769-a532-c26d0acd1dfd";
const batch = "/app/imports/87a473ef-a9cd-4ca8-9921-2251fa7d3dc9";
const stateKey = "itmatch.external.operation";
const provider = { id: "hh", origin: "https://hh.example" };
const user = { id: "worker", role: "candidate", email: "candidate@example.invalid" };
const token = `header.${btoa(JSON.stringify({ sub: user.id }))}.signature`;
const loginInput = (): ExternalCallbackInput => ({ purpose: "login", proof: { operation_id: operation, state: "state", code: "code" } });

beforeEach(() => {
  session.clear();
  sessionStorage.clear();
  window.history.replaceState(null, "", "/");
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.cookie = "csrf_token=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
});

function Destination() {
  const location = useLocation();
  return <output data-testid="destination">{location.pathname + location.search}{location.state?.externalDenied && " denied"}</output>;
}

function callback(input: ExternalCallbackInput | null) {
  render(<StrictMode><QueryClientProvider client={new QueryClient()}><AuthProvider>
    <MemoryRouter initialEntries={[externalCallbackPath]}>
      <Routes><Route path={externalCallbackPath} element={<ExternalCallback input={input} />} />
        <Route path="*" element={<Destination />} /></Routes>
    </MemoryRouter>
  </AuthProvider></QueryClientProvider></StrictMode>);
}

describe("external authorization", () => {
  it("requires explicit HTTPS origins and permits HTTP only for a dev loopback", () => {
    expect(configuredProviders(undefined)).toEqual([]);
    expect(configuredProviders("hh=https://hh.example,broken=javascript:alert(0),test=http://127.0.0.1:8000", false)).toEqual([provider]);
    expect(configuredProviders("test=http://localhost:8000,unsafe=http://example.org,leak=https://u:p@host", true))
      .toEqual([{ id: "test", origin: "http://localhost:8000" }]);
  });

  it("cleans the callback URL before using the proof and consumes the tab binding", () => {
    sessionStorage.setItem(stateKey, JSON.stringify({ operation_id: operation, purpose: "login" }));
    window.history.pushState(null, "", `${externalCallbackPath}?state=private&error=untrusted&error_description=secret#fragment`);
    expect(readExternalCallback()).toEqual({ purpose: "login", proof: { operation_id: operation, state: "private", error: "provider_error" } });
    expect(window.location.pathname).toBe(externalCallbackPath);
    expect(window.location.search + window.location.hash).toBe("");
    expect(sessionStorage.length).toBe(0);
    expect(readExternalCallback()).toBeNull();
  });

  it("cleans ambiguous or cross-tab callbacks and does not use them", () => {
    for (const [stored, query] of [[true, "state=one&state=two&code=3"], [true, "state=one&code=two&error=access_denied"], [false, "state=ok&code=ok"]] as const) {
      if (stored) sessionStorage.setItem(stateKey, JSON.stringify({ operation_id: operation, purpose: "login" }));
      window.history.pushState(null, "", `${externalCallbackPath}?${query}`);
      expect(readExternalCallback()).toBeNull();
      expect(window.location.search).toBe("");
      expect(sessionStorage.length).toBe(0);
    }
  });

  it("posts the current password only for link start, clears it before the response, and does not retry a 401", async () => {
    session.set(token);
    document.cookie = "csrf_token=csrf; path=/";
    let respond!: (value: Response) => void;
    const fetchMock = vi.fn(() => new Promise<Response>((resolve) => { respond = resolve; }));
    vi.stubGlobal("fetch", fetchMock);
    renderWithApp(<LinkExternalButton provider={provider} next={batch} />);
    const inputUser = userEvent.setup();
    await inputUser.click(screen.getByRole("button", { name: "Привязать HeadHunter" }));
    const password = screen.getByLabelText("Текущий пароль IT Match");
    expect(password).toHaveFocus();
    await inputUser.type(password, "fake-reauth-pass");
    await inputUser.click(screen.getByRole("button", { name: "Продолжить" }));
    expect(password).toHaveValue("");
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(fetchMock.mock.calls[0]).toEqual(["/api/v1/account/identities/start", expect.objectContaining({
      body: JSON.stringify({ provider: "hh", next: batch, current_password: "fake-reauth-pass" }),
    })]);
    await act(async () => respond(json({ error: { code: "unauthorized" } }, 401)));
    expect(screen.getByRole("alert")).toHaveTextContent("Проверьте его");
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(password).toHaveValue("");
    expect(sessionStorage.length).toBe(0);
    expect(window.location.href).not.toContain("fake-reauth-pass");
  });

  it("completes login once under StrictMode then uses AuthProvider to return to the batch", async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith("/complete")) return json({ result: { access_token: token, expires_in: 900 }, next: batch });
      if (url.endsWith("/me")) return json(user);
      return json({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    const input = loginInput();
    callback(input);
    expect(await screen.findByTestId("destination")).toHaveTextContent(batch);
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(["/api/v1/auth/login/external/complete", "/api/v1/auth/me"]);
    expect(input.proof).toBeNull();
  });

  it("waits for the ordinary MFA step before opening the verified admin destination", async () => {
    const admin = { ...user, role: "admin" };
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith("/complete")) return json({ result: { mfa_token: "challenge", enrolled: true }, next: "/admin/audit" });
      if (url.endsWith("/2fa/verify")) return json({ access_token: token, expires_in: 900 });
      if (url.endsWith("/me")) return json(admin);
      return json({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    callback(loginInput());
    const field = await screen.findByLabelText("Код из приложения");
    expect(screen.queryByTestId("destination")).not.toBeInTheDocument();
    const inputUser = userEvent.setup();
    await inputUser.type(field, "123456");
    await inputUser.click(screen.getByRole("button", { name: "Войти" }));
    expect(await screen.findByTestId("destination")).toHaveTextContent("/admin/audit");
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith("/complete"))).toHaveLength(1);
  });

  it("awaits restoration for link complete and never retries a one-time proof on 401", async () => {
    document.cookie = "csrf_token=csrf; path=/";
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/refresh")) return json({ access_token: token });
      if (url.endsWith("/me")) return json(user);
      expect(init?.headers).toMatchObject({ Authorization: `Bearer ${token}` });
      expect(JSON.parse(String(init?.body))).toEqual({ operation_id: operation, state: "state", code: "code" });
      return json({ error: { code: "invalid_state" } }, 401);
    });
    vi.stubGlobal("fetch", fetchMock);
    callback({ ...loginInput(), purpose: "link" });
    expect(await screen.findByRole("alert")).toHaveTextContent("Начните её заново");
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith("/refresh"))).toHaveLength(1);
    expect(fetchMock.mock.calls.filter(([url]) => url.endsWith("/identities/complete"))).toHaveLength(1);
  });

  it("retains a verified denial's vacancy", async () => {
    const vacancy = "/app/vacancies/87a473ef-a9cd-4ca8-9921-2251fa7d3dc9";
    const fetchMock = vi.fn(async () => json({ error: { code: "external_authorization_denied", next: vacancy } }, 403));
    vi.stubGlobal("fetch", fetchMock);
    const first = loginInput();
    callback(first);
    expect(await screen.findByTestId("destination")).toHaveTextContent(`/login?next=${encodeURIComponent(vacancy)} denied`);
    await waitFor(() => expect(first.proof).toBeNull());
  });

  it("ignores a destination returned alongside an invalid state", async () => {
    const fetchMock = vi.fn(async () => json({ error: { code: "invalid_state", next: batch } }, 400));
    vi.stubGlobal("fetch", fetchMock);
    callback(loginInput());
    expect(await screen.findByRole("alert")).toHaveTextContent("Начните её заново");
    expect(screen.queryByTestId("destination")).not.toBeInTheDocument();
  });
});
