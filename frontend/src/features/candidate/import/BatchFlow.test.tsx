import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Outlet, Route, Routes, useLocation } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ImportBatch, ImportBatchIn, ImportField, ImportItem } from "../../../api/imports";
import { json, renderWithApp } from "../../../test/render";
import { batchPath, newImportPath, type MemoryFiles } from "./batch";
import BatchPage from "./BatchPage";
import type { ImportWorkspaceContext } from "./ImportWorkspace";
import NewImportPage from "./NewImportPage";

const id = (tail: number) => `00000000-0000-4000-8000-${String(tail).padStart(12, "0")}`;
const batchId = id(1);
const batchUrl = `/api/v1/candidate/import/batches/${batchId}`;
const when = "2026-12-02T00:00:00Z";
const item = (n: number, values: Partial<ImportItem> = {}): ImportItem => ({
  item_id: id(n), attempt_id: id(n + 10), kind: "file", state: "succeeded", phase: "finished", done: 1,
  total: 1, label: `resume-${n}.pdf`, next_action: "none", error: null, ...values,
});
const field = (name: ImportField["field"], n: number, itemId: string, locked = false): ImportField => ({
  field: name, current_value: null, current_source: null, current_updated_at: null, locked,
  variants: [{ option_id: id(n), item_id: itemId, value: `example ${n}`, imported_at: when, source_updated_at: null }],
});
const batch = (items: ImportItem[], fields: ImportField[] = []): ImportBatch => ({
  batch_id: batchId, profile_version: "9007199254740993",
  batch_version: "9007199254741001", items, fields,
});

afterEach(() => vi.unstubAllGlobals());

function renderRoutes(path: string, files = new Map<string, MemoryFiles>()) {
  const context: ImportWorkspaceContext = { actorId: id(99), files, onApplied: vi.fn() };
  function Current() {
    const { pathname } = useLocation();
    return <output data-testid="path">{pathname}</output>;
  }
  renderWithApp(
    <Routes>
      <Route element={<Outlet context={context} />}>
        <Route path={newImportPath} element={<NewImportPage />} />
        <Route path="/app/imports/:batchId" element={<><Current /><BatchPage /></>} />
      </Route>
    </Routes>, path,
  );
  return context;
}

describe("batch import", () => {
  it("replays a lost create and uploads separately even with identical file names", async () => {
    const user = userEvent.setup();
    const creates: { body: ImportBatchIn; key: string }[] = [];
    const uploads: { url: string; attempt: string; name: string }[] = [];
    let server = batch([]);
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      calls.push(`${init?.method} ${url}`);
      if (url.endsWith("/capabilities")) return json({ sources: [{ kind: "file", available: true, formats: ["pdf", "docx"], reason: "available", conditions: [] }] });
      if (url.endsWith("/batches")) {
        const body = JSON.parse(String(init?.body));
        creates.push({ body, key: (init?.headers as Record<string, string>)["Idempotency-Key"] });
        if (creates.length === 1) {
          server = batch(body.items.map(({ item_id }: { item_id: string }, index: number) => item(index + 2, {
            item_id, state: "awaiting_upload", phase: "waiting", next_action: "upload_file", label: "same.pdf",
          })));
          throw new TypeError("Response lost");
        }
        return json(server, 201);
      }
      if (url.endsWith("/file")) {
        const body = init?.body as FormData;
        uploads.push({ url, attempt: String(body.get("expected_attempt_id")), name: (body.get("file") as File).name });
        server = { ...server, items: server.items.map((entry) => url.includes(entry.item_id) ? { ...entry, state: "succeeded", next_action: "none" } : entry) };
        if (uploads.length === 1) throw new TypeError("Upload response lost");
        return json(server);
      }
      if (url === batchUrl) return json(server);
      return json({}, 404);
    }));
    renderRoutes(newImportPath);
    const input = await screen.findByLabelText("Файлы резюме");
    await user.upload(input, [new File(["a"], "same.pdf"), new File(["b"], "same.pdf")]);
    await user.click(screen.getByRole("button", { name: "Создать пакет" }));
    await user.click(await screen.findByRole("button", { name: "Повторить отправку" }));
    expect(await screen.findByTestId("path")).toHaveTextContent(batchPath(batchId));
    await waitFor(() => expect(uploads).toHaveLength(2));
    expect(creates[1]).toEqual(creates[0]);
    expect(creates[0].body.items[0].item_id).not.toBe(creates[0].body.items[1].item_id);
    expect(new Set(uploads.map(({ url }) => url)).size).toBe(2);
    expect(uploads.every(({ name }) => name === "same.pdf")).toBe(true);
    expect(new Set(uploads.map(({ attempt }) => attempt)).size).toBe(2);
    await waitFor(() => expect(screen.getAllByText("Готово")).toHaveLength(2));
    expect(calls.lastIndexOf(`GET ${batchUrl}`)).toBeGreaterThan(calls.findIndex((call) => call.startsWith("PUT")));
    expect(screen.queryByLabelText(/Выберите файл для источника/)).not.toBeInTheDocument();
  });

  it("applies partial results, preserves the surviving option across conflict and resends the exact apply on loss", async () => {
    const user = userEvent.setup();
    const ready = item(2);
    const failed = item(3, { state: "failed", next_action: "retry", error: { code: "processing_failed", retryable: true } });
    let server = batch([ready, failed], [field("contacts.email", 21, ready.item_id), field("contacts.phone", 22, ready.item_id), field("grade", 23, ready.item_id, true)]);
    const applies: { key: string; body: unknown }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url === batchUrl) return json(server);
      if (url.endsWith("/apply")) {
        applies.push({ key: (init?.headers as Record<string, string>)["Idempotency-Key"], body: JSON.parse(String(init?.body)) });
        if (applies.length === 1) {
          server = { ...server, base_profile_version: null, batch_version: "9007199254741002", fields: [server.fields[0], field("contacts.phone", 24, ready.item_id)] };
          return json({ error: { code: "batch_version_conflict", message: "changed", current_batch_version: server.batch_version } }, 409);
        }
        if (applies.length === 2) throw new TypeError("Response lost");
        return json({ batch_id: batchId, profile_version: "9007199254740994", changed_fields: ["contacts.email"] });
      }
      if (url.endsWith("/candidate/profile")) return json({ title: "original" });
      return json({}, 404);
    }));
    const context = renderRoutes(batchPath(batchId));
    expect(await screen.findByText("Не удалось обработать источник")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Пакет импорта" })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole("link", { name: "К профилю" })).toHaveFocus();
    expect(screen.getByText("Подтверждённое поле")).toBeInTheDocument();
    expect(screen.queryByRole("radio", { name: /example 23/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /example 21/ }));
    await user.click(screen.getByRole("radio", { name: /example 22/ }));
    await user.click(screen.getByRole("button", { name: "Применить выбранное" }));
    expect(await screen.findByRole("radio", { name: /example 24/ })).not.toBeChecked();
    expect(screen.getByRole("radio", { name: /example 21/ })).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Применить выбранное" }));
    await user.click(await screen.findByRole("button", { name: "Повторить применение" }));
    expect(await screen.findByText("Выбранные данные сохранены в профиле.")).toBeInTheDocument();
    expect(applies[0].body).toMatchObject({ expected_profile_version: "9007199254740993", expected_batch_version: "9007199254741001" });
    expect(applies[1].body).toEqual({ expected_profile_version: "9007199254740993", expected_batch_version: "9007199254741002", selections: [{ field: "contacts.email", option_id: id(21) }] });
    expect(applies[1].key).not.toBe(applies[0].key);
    expect(applies[2]).toEqual(applies[1]);
    await waitFor(() => expect(context.onApplied).toHaveBeenCalledWith({ fields: ["contacts.email"], profile: { title: "original" } }));
  });

  it("applies unlocked grade and specialization and accepts them in changed_fields", async () => {
    const user = userEvent.setup();
    const ready = item(2);
    const grade = field("grade", 23, ready.item_id);
    const specialization = field("specialization", 24, ready.item_id);
    grade.variants[0].value = "senior";
    specialization.variants[0].value = "frontend";
    const server = batch([ready], [grade, specialization]);
    const profile = { grade: "senior", specialization: "frontend" };
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
      if (url === batchUrl) return json(server);
      if (url.endsWith("/apply")) return json({ batch_id: batchId, profile_version: "9007199254740994", changed_fields: ["grade", "specialization"] });
      if (url.endsWith("/candidate/profile")) return json(profile);
      return json({}, 404);
    });
    vi.stubGlobal("fetch", fetchMock);
    const context = renderRoutes(batchPath(batchId));
    for (const name of ["Грейд", "Специализация"]) {
      const group = await screen.findByRole("group", { name });
      await user.click(within(group).getAllByRole("radio")[1]);
    }
    await user.click(screen.getByRole("button", { name: "Применить выбранное" }));
    await waitFor(() => expect(context.onApplied).toHaveBeenCalledWith({ fields: ["grade", "specialization"], profile }));
    const request = fetchMock.mock.calls.find(([url]) => url.endsWith("/apply"))?.[1];
    expect(JSON.parse(String(request?.body)).selections).toEqual([
      { field: "grade", option_id: id(23) }, { field: "specialization", option_id: id(24) },
    ]);
  });

  it("waits for explicit retry after consent and never sends an old file into a replacement attempt", async () => {
    const user = userEvent.setup();
    const prior = item(2, { consent_id: id(30), state: "failed", next_action: "authorize", error: { code: "consent_revoked", retryable: true } });
    const ready = item(3);
    let server = batch([prior, ready]);
    const flow: string[] = [];
    const calls: { key: string; attempt: string }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (url === batchUrl) { flow.push("get"); return json(server); }
      if (url.endsWith("/grants")) { flow.push("grant"); return json({ grant_id: id(31), provider: "file", scope: "import_profile" }, 201); }
      if (url.endsWith("/retry")) {
        const { expected_attempt_id: attempt } = JSON.parse(String(init?.body));
        calls.push({ key: (init?.headers as Record<string, string>)["Idempotency-Key"], attempt });
        if (calls.length === 1) throw new TypeError("Response lost");
        server = batch([{ ...prior, attempt_id: id(40), state: "awaiting_upload", next_action: "upload_file", error: null }, ready]);
        return json(server);
      }
      if (url.endsWith("/file")) {
        flow.push("put");
        server = batch([{ ...prior, attempt_id: id(41), state: "awaiting_upload", next_action: "upload_file", error: null }, ready]);
        return json({ error: { code: "invalid_state", message: "old attempt" } }, 409);
      }
      return json({}, 404);
    }));
    renderRoutes(batchPath(batchId));
    await user.click(await screen.findByRole("button", { name: "Дать согласие на импорт" }));
    const retry = await screen.findByRole("button", { name: "Повторить" });
    expect(calls).toHaveLength(0);
    await user.click(retry);
    await user.click(await screen.findByRole("button", { name: "Повторить запрос" }));
    expect(calls[1]).toEqual(calls[0]);
    expect(calls[0].attempt).toBe(prior.attempt_id);
    const input = await screen.findByLabelText("Выберите файл для источника 1");
    expect(screen.queryByLabelText("Выберите файл для источника 2")).not.toBeInTheDocument();
    await user.upload(input, new File(["data"], "lost.pdf"));
    await user.click(screen.getByRole("button", { name: "Загрузить файл" }));
    await screen.findByText("Источник изменился. Проверьте его состояние.");
    expect(flow.slice(-3)).toEqual(["get", "put", "get"]);
    expect(screen.getByRole("button", { name: "Загрузить файл" })).toBeDisabled();
    expect(screen.queryByText("lost.pdf")).not.toBeInTheDocument();
  });

  it("does not reveal import details when the owner check fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ error: { code: "not_found", message: "private details" } }, 404)));
    renderRoutes(batchPath(batchId));
    expect(await screen.findByRole("alert")).toHaveTextContent("Пакет недоступен.");
    expect(screen.queryByText("private details")).not.toBeInTheDocument();
    expect(within(screen.getByRole("heading", { name: "Пакет импорта" }).parentElement!).queryByRole("list")).not.toBeInTheDocument();
  });
});
