import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CommercialCatalog, CommercialSubscription, TestCheckout } from "../../api/commercial";
import { json, serveRoutes } from "../../test/render";
import { CommercialSession } from "./CommercialPage";

const base = "/account/commercial";
const subscription: CommercialSubscription = { scope: "candidate_account", scope_id: "user", plan: "free", version: 1, rights: ["profile"], status: "free", period_end: null, cancel_at_period_end: false, checkout_allowed: true, cancel_allowed: false, test_billing_enabled: true };
const catalog: CommercialCatalog = { purchase_mode: "test", candidate_contact_policy: { owner_permission_required: true, list_per_minute: 60, reveal_per_minute: 30 }, plans: [
  { scope: "candidate_account", plan: "free", version: 1, price_id: null, amount_minor: 0, currency: "RUB", period_days: null, rights: ["profile"] },
  { scope: "candidate_account", plan: "plus", version: 1, price_id: "price-1", amount_minor: 100, currency: "RUB", period_days: 30, rights: ["profile", "unlimited_recruiter_contacts"] },
] };
const checkout: TestCheckout = { id: "checkout", scope: "candidate_account", scope_id: "user", plan: "plus", version: 1, price_id: "price-1", amount_minor: 100, currency: "RUB", status: "pending" };
function routes(sub = () => subscription) { return {
  [`${base}/catalog`]: () => json(catalog), [`${base}/subscription`]: () => json(sub()), [`${base}/rights`]: () => json(sub()),
  [`${base}/checkout`]: () => json(checkout), [`${base}/checkout/checkout`]: () => json(checkout),
}; }
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); sessionStorage.clear(); });

describe("commercial API flow", () => {
  it("keeps pending Free and repeats the original payload and idempotency key even after remount", async () => {
    const fetch = serveRoutes(routes());
    const page = render(<CommercialSession accountKey="qa" />);
    await userEvent.click(await screen.findByRole("button", { name: "Начать тестовую оплату" }));
    await screen.findByText("Ожидает подтверждения");
    expect(screen.getByText("Plus не действует")).toBeInTheDocument();
    page.unmount();
    render(<CommercialSession accountKey="qa" />);
    await screen.findByText("Ожидает подтверждения");
    await userEvent.click(screen.getByRole("button", { name: "Повторить ту же попытку" }));
    await waitFor(() => expect(fetch.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(2));
    const requests = fetch.mock.calls.filter(([, init]) => init?.method === "POST").map(([, init]) => init!);
    expect(requests[0].body).toBe(JSON.stringify({ price_id: "price-1" }));
    expect(requests[0].headers).toMatchObject({ "Idempotency-Key": expect.any(String) });
    expect(requests[1]).toEqual(requests[0]);
  });

  it("updates server rights after confirmation, cancels in two steps and preserves access", async () => {
    let state = subscription;
    let confirmed = false;
    const fetch = serveRoutes({ ...routes(() => state), [`${base}/checkout/checkout`]: () => json({ ...checkout, status: confirmed ? "confirmed" : "pending" }),
      [`${base}/subscription/cancel`]: () => { state = { ...state, cancel_at_period_end: true, cancel_allowed: false }; return json(state); } });
    render(<CommercialSession accountKey="qa" />);
    await userEvent.click(await screen.findByRole("button", { name: "Начать тестовую оплату" }));
    await screen.findByText("Ожидает подтверждения");
    confirmed = true; state = { ...subscription, plan: "plus", status: "active", rights: ["unlimited_recruiter_contacts"], checkout_allowed: false, cancel_allowed: true, period_end: "2099-12-31T00:00:00Z" };
    await userEvent.click(screen.getByRole("button", { name: "Обновить" }));
    await screen.findByText("Подтверждена");
    expect(screen.getByText("Plus действует")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Отключить продление" }));
    expect(fetch.mock.calls.some(([url]) => url.endsWith("/cancel"))).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Подтвердить отключение" }));
    await screen.findByText("Продление отключено");
    expect(screen.getByText("Plus действует")).toBeInTheDocument();
    expect(screen.getByText(/UTC/)).toBeInTheDocument();
  });

  it("obeys separate server action flags for a read-only employee", async () => {
    serveRoutes(routes(() => ({ ...subscription, scope: "company_org", checkout_allowed: false, cancel_allowed: false })));
    render(<CommercialSession accountKey="employee" />);
    expect(await screen.findByRole("button", { name: "Начать тестовую оплату" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Отключить продление" })).not.toBeInTheDocument();
  });

  it("keeps a retry key after a lost response and refreshes stale-price conflicts", async () => {
    let calls = 0;
    const fetch = serveRoutes({ ...routes(), [`${base}/checkout`]: () => {
      if (++calls === 1) throw new TypeError("network lost");
      return json({ error: { code: "conflict", message: "checkout price changed" } }, 409);
    } });
    render(<CommercialSession accountKey="qa" />);
    await userEvent.click(await screen.findByRole("button", { name: "Начать тестовую оплату" }));
    await screen.findByRole("alert");
    await userEvent.click(screen.getByRole("button", { name: "Повторить ту же попытку" }));
    await screen.findByText(/Условия покупки изменились/);
    const posts = fetch.mock.calls.filter(([, init]) => init?.method === "POST");
    expect(posts[0][1]?.headers).toEqual(posts[1][1]?.headers);
    expect(fetch.mock.calls.filter(([url]) => url.endsWith("/catalog")).length).toBeGreaterThan(1);
    expect(screen.getByText("Plus не действует")).toBeInTheDocument();
  });

  it("does not expose stale Plus rights when the rights read fails", async () => {
    let failed = false;
    const state = { ...subscription, plan: "plus" as const, status: "active" as const };
    serveRoutes({ ...routes(() => state), [`${base}/rights`]: () => failed ? json({}, 503) : json(state) });
    render(<CommercialSession accountKey="qa" />);
    await screen.findByText("Plus действует");
    failed = true;
    await userEvent.click(screen.getByRole("button", { name: "Обновить" }));
    await screen.findByText(/Не удалось получить актуальные права/);
    expect(screen.queryByText("Plus действует")).not.toBeInTheDocument();
  });

  it("rereads the subscription and rights at period_end", async () => {
    vi.useFakeTimers();
    const end = Date.now() + 2000;
    serveRoutes(routes(() => Date.now() < end ? { ...subscription, plan: "plus", status: "active", period_end: new Date(end).toISOString() } : { ...subscription, status: "expired", period_end: new Date(end).toISOString() }));
    await act(async () => { render(<CommercialSession accountKey="qa" />); });
    expect(screen.getByText("Plus действует")).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(screen.getByText("Plus не действует")).toBeInTheDocument();
    expect(screen.getByText("Истекла")).toBeInTheDocument();
  });

  it("waits through the timer limit and refreshes rights at the end of a 30-day period", async () => {
    vi.useFakeTimers();
    const duration = 30 * 24 * 60 * 60 * 1000;
    const end = Date.now() + duration;
    const fetch = serveRoutes(routes(() => Date.now() < end ? { ...subscription, plan: "plus", status: "active", period_end: new Date(end).toISOString() } : { ...subscription, status: "expired", period_end: new Date(end).toISOString() }));
    const rightsReads = () => fetch.mock.calls.filter(([url]) => url.endsWith("/rights")).length;
    await act(async () => { render(<CommercialSession accountKey="qa" />); });
    await act(async () => { await vi.advanceTimersByTimeAsync(2_147_483_647); });
    expect(rightsReads()).toBe(1);
    expect(screen.getByText("Plus действует")).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(duration - 2_147_483_647 - 1); });
    expect(rightsReads()).toBe(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(rightsReads()).toBe(2);
    expect(screen.getByText("Plus не действует")).toBeInTheDocument();
    expect(screen.getByText("Истекла")).toBeInTheDocument();
  });

  it("refreshes after an in-flight pre-expiry response finishes past period_end", async () => {
    vi.useFakeTimers();
    const end = Date.now() + 2000;
    const fetch = serveRoutes(routes(() => Date.now() < end ? { ...subscription, plan: "plus", status: "active", period_end: new Date(end).toISOString() } : { ...subscription, status: "expired", period_end: new Date(end).toISOString() }));
    const respond = fetch.getMockImplementation()!;
    let finish!: () => void;
    const heldResponse = new Promise<void>((resolve) => { finish = resolve; });
    let rightsReads = 0;
    fetch.mockImplementation(async (url, init) => {
      const response = await respond(url, init);
      if (url.endsWith("/rights") && ++rightsReads === 2) await heldResponse;
      return response;
    });
    await act(async () => { render(<CommercialSession accountKey="qa" />); });
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); window.dispatchEvent(new Event("focus")); });
    expect(rightsReads).toBe(2);
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(rightsReads).toBe(2);
    await act(async () => { finish(); });
    await act(async () => { await vi.advanceTimersByTimeAsync(1000); });
    expect(rightsReads).toBe(3);
    expect(screen.getByText("Plus не действует")).toBeInTheDocument();
  });

  it("cancels the old deadline when the period changes and clears the next timer on unmount", async () => {
    vi.useFakeTimers();
    const duration = 30 * 24 * 60 * 60 * 1000;
    let end = Date.now() + duration;
    const fetch = serveRoutes(routes(() => ({ ...subscription, plan: "plus", status: "active", period_end: new Date(end).toISOString() })));
    let page!: ReturnType<typeof render>;
    await act(async () => { page = render(<CommercialSession accountKey="qa" />); });
    end += duration;
    await act(async () => { window.dispatchEvent(new Event("focus")); });
    const reads = fetch.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(duration); });
    expect(fetch.mock.calls).toHaveLength(reads);
    page.unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(duration); });
    expect(fetch.mock.calls).toHaveLength(reads);
  });
});
