import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { ComponentProps } from "react";
import { ContactQuota, type QuotaDisplay } from "./ContactQuota";
import { RecruiterContactsView } from "./RecruiterContactsView";
import { RecruiterContactSettingsView } from "./RecruiterContactSettingsView";
import { CommercialView, type CommercialDisplay } from "./CommercialView";

// Presentation fixtures only. API fixtures will be generated against the service contract.
const quota: QuotaDisplay = { limit: 3, remaining: 0, resetAt: "2026-12-08T00:00:00Z", windowTimezone: "Europe/Moscow", unlimited: false };
const contactProps = (): ComponentProps<typeof RecruiterContactsView> => ({
  recipients: [{ id: "new", kind: "recruiter", name: "New recruiter", previouslyOpened: false, channels: ["email"] },
    { id: "old", kind: "company_inbox", name: "Known recruiter", previouslyOpened: true, channels: ["telegram"] }],
  quota, loading: false, busy: false, disclosed: null,
  onReveal: vi.fn(), onHide: vi.fn(), onRefresh: vi.fn(),
});
const subscription: CommercialDisplay = {
  subscription: "free", plusEffective: false, periodEndLabel: null, renewalCancelled: false,
  checkout: null, checkoutPriceLabel: null, prices: [{ id: "test-price", title: "Plus", priceLabel: "1,00 ₽" }],
};
const billingProps = (): ComponentProps<typeof CommercialView> => ({
  state: subscription, testBilling: true, checkoutAllowed: true, cancelAllowed: false, pending: false, canRetryCheckout: false,
  onCheckout: vi.fn(), onRetryCheckout: vi.fn(), onCancelRenewal: vi.fn(), onRefresh: vi.fn(),
});
const settingsProps = (): ComponentProps<typeof RecruiterContactSettingsView> => ({
  kind: "company_inbox", access: "ready", editable: true, pending: false,
  consent: { accepting: false, visibility: "vacancy" },
  channel: { channel: "email", address: "recruiting@example.test", showAddress: true, relayMessage: false, notify: true },
  channelExists: true, onConsentChange: vi.fn(), onChannelChange: vi.fn(), onSaveConsent: vi.fn(), onSaveChannel: vi.fn(), onRemoveChannel: vi.fn(),
});

describe("contact presentation", () => {
  it("distinguishes zero quota from unlimited and displays the actual reset timezone", () => {
    const { rerender } = render(<ContactQuota quota={quota} />);
    expect(screen.getByText("Осталось: 0 из 3")).toBeInTheDocument();
    expect(screen.getByText(/Europe\/Moscow/)).toHaveTextContent("03:00");
    rerender(<ContactQuota quota={{ ...quota, unlimited: true, limit: null, remaining: null }} />);
    expect(screen.getByText("Без ограничений")).toBeInTheDocument();
    expect(screen.queryByText("Осталось: 0 из 3")).not.toBeInTheDocument();
  });

  it("does not expose any address before disclosure and allows repeats at zero quota", async () => {
    const props = contactProps();
    render(<RecruiterContactsView {...props} />);
    expect(screen.getByRole("button", { name: "Показать: Email" })).toBeDisabled();
    const repeat = screen.getByRole("button", { name: "Открыть снова: Telegram" });
    expect(repeat).toBeEnabled();
    expect(screen.queryByText(/@example/)).not.toBeInTheDocument();
    await userEvent.click(repeat);
    expect(props.onReveal).toHaveBeenCalledWith("old", "telegram");
  });

  it("does not enable disclosure before quota is known", () => {
    render(<RecruiterContactsView {...contactProps()} quota={null} />);
    expect(screen.getByRole("button", { name: "Показать: Email" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Открыть снова: Telegram" })).toBeDisabled();
  });

  it("keeps quota visible with an empty recipient list", () => {
    render(<RecruiterContactsView {...contactProps()} recipients={[]} quota={{ ...quota, remaining: 2 }} />);
    expect(screen.getByText("Доступных контактов пока нет.")).toBeInTheDocument();
    expect(screen.getByText("Осталось: 2 из 3")).toBeInTheDocument();
  });

  it("distinguishes technical throttling from an exhausted contact quota", () => {
    const props = { ...contactProps(), quota: { ...quota, remaining: 2 } };
    const { rerender } = render(<RecruiterContactsView {...props} failureCode="rate_limited" error="server message" />);
    expect(screen.getByRole("alert")).toHaveTextContent("Слишком много запросов");
    expect(screen.queryByText(/Квота новых контактов исчерпана/)).not.toBeInTheDocument();
    rerender(<RecruiterContactsView {...props} failureCode="contact_quota_exceeded" />);
    expect(screen.getByText(/Квота новых контактов исчерпана/)).toBeInTheDocument();
    expect(screen.queryByText(/Слишком много запросов/)).not.toBeInTheDocument();
  });

  it("displays only the explicit revealed address and removes it when the channel is revoked", () => {
    const props = contactProps();
    const disclosed = { recipientId: "old", channel: "telegram" as const, address: "@private_recruiter" };
    const { rerender } = render(<RecruiterContactsView {...props} disclosed={disclosed} />);
    expect(screen.getByText("@private_recruiter")).toBeInTheDocument();
    rerender(<RecruiterContactsView {...props} recipients={[{ ...props.recipients[1], channels: [] }]} disclosed={disclosed} />);
    expect(screen.queryByText("@private_recruiter")).not.toBeInTheDocument();
  });

  it("hides a disclosed address on refresh or permission error", () => {
    const props = { ...contactProps(), disclosed: { recipientId: "old", channel: "telegram" as const, address: "@private_recruiter" } };
    const { rerender } = render(<RecruiterContactsView {...props} loading />);
    expect(screen.queryByText("@private_recruiter")).not.toBeInTheDocument();
    rerender(<RecruiterContactsView {...props} error="Доступ отозван" />);
    expect(screen.queryByText("@private_recruiter")).not.toBeInTheDocument();
  });

  it("supports keyboard activation and English copy", async () => {
    const props = contactProps();
    render(<RecruiterContactsView {...props} locale="en" />);
    const button = screen.getByRole("button", { name: "Open again: Telegram" });
    button.focus();
    await userEvent.keyboard("{Enter}");
    expect(props.onReveal).toHaveBeenCalledWith("old", "telegram");
  });
});

describe("contact settings presentation", () => {
  it("does not turn forbidden access into an empty editable form", () => {
    render(<RecruiterContactSettingsView {...settingsProps()} access="forbidden" editable={false} />);
    expect(screen.getByRole("alert")).toHaveTextContent("только владелец организации");
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Сохранить согласия" })).not.toBeInTheDocument();
  });

  it("blocks organization mutations for another employee", async () => {
    const props = settingsProps();
    render(<RecruiterContactSettingsView {...props} editable={false} />);
    expect(screen.getByText(/только владелец организации/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Сохранить согласия" }));
    await userEvent.click(screen.getByRole("button", { name: "Удалить канал" }));
    expect(props.onSaveConsent).not.toHaveBeenCalled();
    expect(props.onRemoveChannel).not.toHaveBeenCalled();
  });

  it("edits show-address consent independently from accepting and notifications", async () => {
    const props = settingsProps();
    render(<RecruiterContactSettingsView {...props} />);
    await userEvent.click(screen.getByRole("checkbox", { name: "Разрешить показ адресов" }));
    expect(props.onChannelChange).toHaveBeenCalledWith({ ...props.channel, showAddress: false });
    expect(props.onConsentChange).not.toHaveBeenCalled();
  });

  it("changes recipient visibility independently from channel permissions", async () => {
    const props = settingsProps();
    render(<RecruiterContactSettingsView {...props} />);
    await userEvent.selectOptions(screen.getByLabelText("Где доступен контакт"), "application");
    expect(props.onConsentChange).toHaveBeenCalledWith({ accepting: false, visibility: "application" });
    expect(props.onChannelChange).not.toHaveBeenCalled();
  });

  it("allows initial channel creation without pretending a channel exists", () => {
    render(<RecruiterContactSettingsView {...settingsProps()} access="unconfigured" channelExists={false} />);
    expect(screen.getByText("Контакт ещё не настроен.")).toBeInTheDocument();
    expect(screen.getByRole("textbox")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Удалить канал" })).not.toBeInTheDocument();
  });
});

describe("commercial presentation", () => {
  it.each(["pending", "confirmed"] as const)("does not derive Plus from a %s checkout", (checkout) => {
    render(<CommercialView {...billingProps()} state={{ ...subscription, checkout }} />);
    expect(screen.getByText("Plus не действует")).toBeInTheDocument();
    expect(screen.getByText("Тестовый режим. Реальные деньги не списываются.")).toBeInTheDocument();
  });

  it("shows unknown rights instead of inferring them from an active subscription", () => {
    render(<CommercialView {...billingProps()} state={{ ...subscription, subscription: "active", plusEffective: null }} />);
    expect(screen.getByText(/Не удалось получить актуальные права/)).toBeInTheDocument();
    expect(screen.queryByText("Plus действует")).not.toBeInTheDocument();
  });

  it("requires two steps to cancel and retains effective access until the server changes it", async () => {
    const props = billingProps();
    const active = { ...subscription, subscription: "active" as const, plusEffective: true, periodEndLabel: "8 декабря 2026, 03:00 (Europe/Moscow)" };
    const { rerender } = render(<CommercialView {...props} cancelAllowed state={active} />);
    await userEvent.click(screen.getByRole("button", { name: "Отключить продление" }));
    expect(props.onCancelRenewal).not.toHaveBeenCalled();
    await userEvent.click(within(screen.getByRole("group", { name: "Отключить продление" })).getByRole("button", { name: "Подтвердить отключение" }));
    expect(props.onCancelRenewal).toHaveBeenCalledOnce();
    rerender(<CommercialView {...props} state={{ ...active, renewalCancelled: true }} />);
    expect(screen.getByText("Plus действует")).toBeInTheDocument();
    expect(screen.getByText("Продление отключено")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Подтвердить отключение" })).not.toBeInTheDocument();
  });

  it("does not cancel when the user chooses to keep renewal", async () => {
    const props = billingProps();
    render(<CommercialView {...props} cancelAllowed state={{ ...subscription, subscription: "active" }} />);
    await userEvent.click(screen.getByRole("button", { name: "Отключить продление" }));
    await userEvent.click(screen.getByRole("button", { name: "Оставить продление" }));
    expect(props.onCancelRenewal).not.toHaveBeenCalled();
  });

  it("does not expose a payment action outside test billing", () => {
    render(<CommercialView {...billingProps()} testBilling={false} />);
    expect(screen.queryByRole("button", { name: "Начать тестовую оплату" })).not.toBeInTheDocument();
  });

  it("lets an owner retry the same attempt separately from creating another", async () => {
    const props = billingProps();
    render(<CommercialView {...props} canRetryCheckout state={{ ...subscription, checkout: "pending" }} />);
    await userEvent.click(screen.getByRole("button", { name: "Повторить ту же попытку" }));
    expect(props.onRetryCheckout).toHaveBeenCalledOnce();
    expect(props.onCheckout).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Начать новую попытку" }));
    expect(props.onCheckout).toHaveBeenCalledWith("test-price");
  });
});
