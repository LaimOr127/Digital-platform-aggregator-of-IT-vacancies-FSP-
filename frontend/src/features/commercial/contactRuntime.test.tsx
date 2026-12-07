import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ContactDirectory, ContactQuota, ManagedRecipient } from "../../api/recruiterContacts";
import { bodyOf, json, serveRoutes } from "../../test/render";
import { CandidateContactsSession, VacancyRecruiterContacts } from "./VacancyRecruiterContacts";
import { RecruiterContactSettingsSession } from "./RecruiterContactSettingsPage";

vi.mock("../../auth/AuthProvider", () => ({ useAuth: () => ({ user: { id: "candidate" } }) }));
const listPath = "/candidate/vacancies/vacancy/recruiter-contacts";
const revealPath = `${listPath}/recipient/reveal`;
const managePath = "/employer/recruiter-contacts/recruiter";
const quota: ContactQuota = { limit: 3, remaining: 1, reset_at: "2099-12-08T00:00:00Z", window_timezone: "Europe/Moscow", unlimited: false };
const directory: ContactDirectory = { recipients: [{ id: "recipient", kind: "recruiter", display_name: "Example employer", previously_opened: false, channels: ["email"] }], quota };
const managed: ManagedRecipient = { id: "recipient", kind: "recruiter", accepting: true, visibility: "vacancy", channels: [{ channel: "email", address: "recruiter@example.test", show_address: true, relay_message: false, notify: false }] };
const reveal = (remaining = 0) => ({ recipient_id: "recipient", channel: "email", address: "recruiter@example.test", first_opening: true, quota: { ...quota, remaining } });
const denied = () => json({ error: { code: "forbidden", message: "доступ отозван" } }, 403);
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("candidate recruiter contact API flow", () => {
  it("fetches metadata only until explicit reveal, sends a typed channel body with no-store, and rechecks repeats", async () => {
    const fetch = serveRoutes({ [listPath]: () => json(directory), [revealPath]: () => json(reveal()) });
    render(<CandidateContactsSession vacancyId="vacancy" />);
    await screen.findByText("Example employer");
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(screen.queryByText("recruiter@example.test")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Показать: Email" }));
    expect(await screen.findByText("recruiter@example.test")).toBeInTheDocument();
    expect(bodyOf(fetch, revealPath)).toEqual({ channel: "email" });
    expect(fetch.mock.calls.at(-1)?.[1]).toMatchObject({ method: "POST", cache: "no-store" });
    expect(screen.getByText("Осталось: 0 из 3")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Открыть снова: Email" }));
    await screen.findByText("recruiter@example.test");
    expect(fetch.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(2);
  });

  it("preserves the actual quota with an empty directory", async () => {
    serveRoutes({ [listPath]: () => json({ recipients: [], quota }) });
    render(<CandidateContactsSession vacancyId="vacancy" />);
    expect(await screen.findByText("Доступных контактов пока нет.")).toBeInTheDocument();
    expect(screen.getByText("Осталось: 1 из 3")).toBeInTheDocument();
  });

  it("allows a previously opened contact when the server lists it at zero quota", async () => {
    serveRoutes({ [listPath]: () => json({ ...directory, quota: { ...quota, remaining: 0 }, recipients: [{ ...directory.recipients[0], previously_opened: true }] }), [revealPath]: () => json(reveal()) });
    render(<CandidateContactsSession vacancyId="vacancy" />);
    await userEvent.click(await screen.findByRole("button", { name: "Открыть снова: Email" }));
    expect(await screen.findByText("recruiter@example.test")).toBeInTheDocument();
  });

  it("uses 429 error.quota even when rereading the directory fails", async () => {
    let lists = 0;
    serveRoutes({ [listPath]: () => ++lists === 1 ? json(directory) : json({}, 503),
      [revealPath]: () => json({ error: { code: "contact_quota_exceeded", message: "квота исчерпана", quota: { ...quota, remaining: 0 } } }, 429) });
    render(<CandidateContactsSession vacancyId="vacancy" />);
    await userEvent.click(await screen.findByRole("button", { name: "Показать: Email" }));
    expect(await screen.findByText("Осталось: 0 из 3")).toBeInTheDocument();
    expect(screen.queryByText("recruiter@example.test")).not.toBeInTheDocument();
  });

  it("distinguishes rate_limited from contact quota exhaustion", async () => {
    serveRoutes({ [listPath]: () => json(directory), [revealPath]: () => json({ error: { code: "rate_limited", message: "rate limited" } }, 429) });
    render(<CandidateContactsSession vacancyId="vacancy" />);
    await userEvent.click(await screen.findByRole("button", { name: "Показать: Email" }));
    expect(await screen.findByText(/Слишком много запросов/)).toBeInTheDocument();
    expect(screen.getByText("Осталось: 1 из 3")).toBeInTheDocument();
    expect(screen.queryByText(/Квота новых контактов исчерпана/)).not.toBeInTheDocument();
  });

  it("clears an address immediately before repeat and keeps it hidden after revocation", async () => {
    let openings = 0;
    serveRoutes({ [listPath]: () => json(openings > 1 ? { recipients: [], quota } : directory), [revealPath]: () => ++openings === 1 ? json(reveal()) : denied() });
    render(<CandidateContactsSession vacancyId="vacancy" />);
    await userEvent.click(await screen.findByRole("button", { name: "Показать: Email" }));
    await screen.findByText("recruiter@example.test");
    await userEvent.click(screen.getByRole("button", { name: "Открыть снова: Email" }));
    expect(await screen.findByText("Доступ отозван")).toBeInTheDocument();
    expect(screen.queryByText("recruiter@example.test")).not.toBeInTheDocument();
  });

  it("does not resurrect an in-flight address after closing and reopening the UI", async () => {
    let finish!: (response: Response) => void;
    const fetch = vi.fn((url: string) => url.endsWith("/reveal") ? new Promise<Response>((resolve) => { finish = resolve; }) : Promise.resolve(json(directory)));
    vi.stubGlobal("fetch", fetch);
    render(<VacancyRecruiterContacts vacancyId="vacancy" />);
    await userEvent.click(screen.getByRole("button", { name: "Контакты работодателя" }));
    await userEvent.click(await screen.findByRole("button", { name: "Показать: Email" }));
    await userEvent.click(screen.getByRole("button", { name: "Закрыть контакты" }));
    await act(async () => finish(json(reveal())));
    await userEvent.click(screen.getByRole("button", { name: "Контакты работодателя" }));
    await screen.findByRole("button", { name: "Показать: Email" });
    expect(screen.queryByText("recruiter@example.test")).not.toBeInTheDocument();
  });

  it("revalidates on focus and clears the visible address", async () => {
    const fetch = serveRoutes({ [listPath]: () => json(directory), [revealPath]: () => json(reveal()) });
    render(<CandidateContactsSession vacancyId="vacancy" />);
    await userEvent.click(await screen.findByRole("button", { name: "Показать: Email" }));
    await screen.findByText("recruiter@example.test");
    await act(async () => window.dispatchEvent(new Event("focus")));
    expect(screen.queryByText("recruiter@example.test")).not.toBeInTheDocument();
    expect(fetch.mock.calls.filter(([url]) => url.endsWith(listPath))).toHaveLength(2);
  });

  it("rereads quota at the server reset instant instead of incrementing locally", async () => {
    vi.useFakeTimers();
    const nearQuota = { ...quota, remaining: 0, reset_at: new Date(Date.now() + 2000).toISOString() };
    let calls = 0;
    const fetch = serveRoutes({ [listPath]: () => json({ recipients: [], quota: ++calls === 1 ? nearQuota : quota }) });
    await act(async () => { render(<CandidateContactsSession vacancyId="vacancy" />); });
    expect(screen.getByText("Осталось: 0 из 3")).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(2000); });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(screen.getByText("Осталось: 1 из 3")).toBeInTheDocument();
  });
});

describe("managed recruiter contact API flow", () => {
  it("creates a first channel after a genuine 404, then saves recipient consent", async () => {
    const fetch = serveRoutes({ [managePath]: () => json({ error: { code: "not_found", message: "контакт не настроен" } }, 404),
      [`${managePath}/channels/email`]: () => json({ ...managed, accepting: false }), [`${managePath}/consent`]: () => json(managed) });
    render(<RecruiterContactSettingsSession kind="recruiter" />);
    await screen.findByText("Контакт ещё не настроен.");
    await userEvent.type(screen.getByLabelText("Адрес или номер"), "recruiter@example.test");
    await userEvent.click(screen.getByLabelText("Разрешить показ адресов"));
    await userEvent.click(screen.getByRole("button", { name: "Сохранить канал" }));
    await screen.findByRole("button", { name: "Удалить канал" });
    expect(bodyOf(fetch, `${managePath}/channels/email`)).toEqual({ address: "recruiter@example.test", show_address: true, relay_message: false, notify: false });
    await userEvent.click(screen.getByRole("checkbox", { name: /Принимать новые обращения/ }));
    await userEvent.click(screen.getByRole("button", { name: "Сохранить согласия" }));
    await waitFor(() => expect(bodyOf(fetch, `${managePath}/consent`)).toEqual({ accepting: true, visibility: "vacancy" }));
  });

  it("does not offer an editable empty inbox to a non-owner", async () => {
    const fetch = serveRoutes({ "/employer/recruiter-contacts/company_inbox": denied });
    render(<RecruiterContactSettingsSession kind="company_inbox" />);
    await screen.findByText(/только владелец организации/);
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Сохранить канал" })).not.toBeInTheDocument();
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("does not interpret a missing router or server failure as an unconfigured contact", async () => {
    serveRoutes({ [managePath]: () => json({ detail: "Not Found" }, 404) });
    render(<RecruiterContactSettingsSession kind="recruiter" />);
    await screen.findByText("Сервис временно недоступен");
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Обновить" })).toBeEnabled();
  });

  it("switches channels without copying the previous address or permissions", async () => {
    serveRoutes({ [managePath]: () => json(managed) });
    render(<RecruiterContactSettingsSession kind="recruiter" />);
    await screen.findByDisplayValue("recruiter@example.test");
    await userEvent.selectOptions(screen.getByLabelText("Канал связи"), "phone");
    expect(screen.getByLabelText("Адрес или номер")).toHaveValue("");
    expect(screen.getByLabelText("Разрешить показ адресов")).not.toBeChecked();
    expect(screen.queryByRole("button", { name: "Удалить канал" })).not.toBeInTheDocument();
  });

  it("revokes a channel through DELETE and uses the returned managed state", async () => {
    const fetch = serveRoutes({ [managePath]: () => json(managed), [`${managePath}/channels/email`]: () => json({ ...managed, channels: [] }) });
    render(<RecruiterContactSettingsSession kind="recruiter" />);
    await userEvent.click(await screen.findByRole("button", { name: "Удалить канал" }));
    await waitFor(() => expect(screen.getByLabelText("Адрес или номер")).toHaveValue(""));
    expect(fetch.mock.calls.at(-1)?.[1]).toMatchObject({ method: "DELETE", cache: "no-store" });
  });
});
