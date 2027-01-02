/* The Assistant panel (spec 97 §Design assistant "In-app assistant with
 * bring-your-own key"; ADR-0012 decision 11; acceptance criteria 11 and 12 on
 * the UI side). The service is a mocked `fetch` that answers with payloads
 * captured from the running service and a stand-in model endpoint
 * (fixtures/assistantPayloads.json, written by
 * fixtures/capture_assistant_payloads.mjs).
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import App from "../App";
import { AssistantPanel } from "../components/AssistantPanel";
import type {
  AssistantMessageResult,
  AssistantStatus,
  PreviewBody,
  RefusalBody,
} from "../lib/editorTypes";
import payloads from "./fixtures/assistantPayloads.json";
import { captured, fakeService, respond, type Captured, type RecordedCall } from "./editorHarness";
import { findings } from "./previewFindingsHarness";
import { menuControl, openView } from "./viewHarness";

/** A key no fixture, source file or other test contains. */
const FAKE_KEY = "sk-test-KEY-9f3a7c1e5b2d-must-not-be-kept";
const BASE_URL = "https://models.example.test/v1";
const MODEL = "example-model-1";
const SESSION = "sess_panel_test";

const raw = payloads as unknown as Record<string, Captured>;

function fx<T>(name: string): Captured<T> {
  const entry = raw[name];
  if (!entry) throw new Error(`no captured assistant payload '${name}'`);
  return JSON.parse(JSON.stringify(entry)) as Captured<T>;
}

const messageWithPreview = () => fx<AssistantMessageResult>("message_with_preview");
const messageTextOnly = () => fx<AssistantMessageResult>("message_text_only");

type Answer = Captured | Promise<Captured> | undefined;

interface ServiceOptions {
  /** Sessions whose assistant is connected when the test starts. */
  connected?: string[];
  supportedKinds?: string[];
  messageCount?: number;
  /** `key_scrubbed` of a connected status. Left out, it is the captured one
   *  (true: the service masked the placeholder the capture connected with).
   *  "absent" answers a connected status without the field. */
  keyScrubbed?: boolean | "absent";
  /** Answer of `GET .../assistant`; undefined falls through to the stand-in's state. */
  status?: (sessionId: string, nth: number) => Answer;
  connect?: (body: Record<string, unknown>) => Answer;
  message?: (text: string, nth: number) => Answer;
  preview?: (previewId: string) => Answer;
  disconnect?: () => Answer;
}

/** The assistant routes of one World Builder process, as far as the panel
 *  needs them. Records every request. */
function assistantService(options: ServiceOptions = {}) {
  const calls: RecordedCall[] = [];
  const connected = new Set(options.connected ?? []);
  const kinds = options.supportedKinds ?? fx<AssistantStatus>("status_disconnected").body.supported_provider_kinds;
  let statusReads = 0;
  let messages = 0;

  const statusBody = (sessionId: string): AssistantStatus => {
    const body: AssistantStatus = {
      ...fx<AssistantStatus>(connected.has(sessionId) ? "status_connected" : "status_disconnected").body,
      session_id: sessionId,
      supported_provider_kinds: kinds,
      ...(connected.has(sessionId) ? { message_count: options.messageCount ?? 0 } : {}),
    };
    if (connected.has(sessionId) && options.keyScrubbed !== undefined) {
      if (options.keyScrubbed === "absent") delete body.key_scrubbed;
      else body.key_scrubbed = options.keyScrubbed;
    }
    return body;
  };

  const route = (call: RecordedCall): Answer => {
    const m = /^\/session\/([^/]+)\/(assistant(?:\/[a-z]+)?|preview\/[^/]+)$/.exec(call.path);
    if (!m) return undefined;
    const sessionId = decodeURIComponent(m[1]);
    switch (`${call.method} ${m[2]}`) {
      case "GET assistant": {
        statusReads += 1;
        return options.status?.(sessionId, statusReads) ?? { status: 200, body: statusBody(sessionId) };
      }
      case "POST assistant/connect": {
        const custom = options.connect?.(call.body);
        if (custom) return custom;
        connected.add(sessionId);
        return {
          status: 200,
          body: {
            ...statusBody(sessionId),
            provider_kind: call.body.provider_kind,
            // The service answers the base URL without a trailing slash.
            base_url: String(call.body.base_url).replace(/\/+$/, ""),
            model: call.body.model,
          },
        };
      }
      case "POST assistant/message": {
        messages += 1;
        return options.message?.(call.body.text, messages) ?? messageTextOnly();
      }
      case "POST assistant/disconnect": {
        const custom = options.disconnect?.();
        if (custom) return custom;
        connected.delete(sessionId);
        return { status: 200, body: statusBody(sessionId) };
      }
      default: {
        if (call.method === "GET" && m[2].startsWith("preview/")) {
          return options.preview?.(decodeURIComponent(m[2].slice("preview/".length)));
        }
        return undefined;
      }
    }
  };

  globalThis.fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call: RecordedCall = {
      method: (init?.method ?? "GET").toUpperCase(),
      path: String(input),
      body: typeof init?.body === "string" && init.body ? JSON.parse(init.body) : undefined,
    };
    calls.push(call);
    const answer = await route(call);
    return answer ? respond(answer.status, answer.body) : respond(404, { detail: "Not Found" });
  }) as typeof fetch;

  return {
    calls,
    callsTo: (method: string, pathEnd: string) =>
      calls.filter((c) => c.method === method && c.path.endsWith(pathEnd)),
    /** The process drops the key without the page asking (for example another page disconnected). */
    dropKey: (sessionId: string) => connected.delete(sessionId),
  };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

interface RenderOptions {
  sessionId?: string;
  assistant?: AssistantStatus;
}

function renderPanel(options: RenderOptions = {}) {
  const onProposal = vi.fn<(preview: PreviewBody) => void>();
  const onChanged = vi.fn<() => void>();
  const user = userEvent.setup();
  const props = (over: RenderOptions = {}) => ({
    sessionId: over.sessionId ?? options.sessionId ?? SESSION,
    assistant: over.assistant ?? options.assistant ?? { connected: false },
    onProposal,
    onChanged,
  });
  const view = render(<AssistantPanel {...props()} />);
  return {
    user,
    onProposal,
    onChanged,
    rerender: (over: RenderOptions) => view.rerender(<AssistantPanel {...props(over)} />),
  };
}

type User = ReturnType<typeof userEvent.setup>;

async function fillForm(user: User, key: string = FAKE_KEY) {
  await screen.findByTestId("assistant-form");
  await user.type(screen.getByTestId("assistant-base-url"), BASE_URL);
  await user.type(screen.getByTestId("assistant-api-key"), key);
  await user.type(screen.getByTestId("assistant-model"), MODEL);
}

async function connect(user: User) {
  await fillForm(user);
  await user.click(screen.getByTestId("assistant-connect"));
  await screen.findByTestId("assistant-status");
}

async function sendMessage(user: User, text: string) {
  await user.type(screen.getByTestId("assistant-input"), text);
  await user.click(screen.getByTestId("assistant-send"));
}

const roles = () =>
  screen.queryAllByTestId("assistant-message").map((m) => m.getAttribute("data-role"));

/** Everything the page could have kept outside the form. */
function browserStateDump(): string {
  const parts: string[] = [];
  for (const store of [window.localStorage, window.sessionStorage]) {
    for (let i = 0; i < store.length; i += 1) {
      const key = store.key(i) ?? "";
      parts.push(key, store.getItem(key) ?? "");
    }
  }
  parts.push(
    document.cookie,
    window.location.href,
    window.name,
    JSON.stringify(window.history.state ?? null),
    document.documentElement.outerHTML,
  );
  return parts.join("\n");
}

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("connection form", () => {
  it("asks for the provider kind, base URL, API key and model, and says where the key lives", async () => {
    const service = assistantService();
    renderPanel();
    await screen.findByTestId("assistant-form");
    expect(service.callsTo("GET", `/session/${SESSION}/assistant`)).toHaveLength(1);
    expect(screen.getByTestId("assistant-panel")).toHaveAttribute("data-connected", "false");
    expect(screen.queryByTestId("assistant-status")).toBeNull();

    const key = screen.getByTestId("assistant-api-key") as HTMLInputElement;
    expect(key.type).toBe("password");
    expect(key.getAttribute("autocomplete")).toBe("off");
    expect(key.value).toBe("");
    expect(key.hasAttribute("value")).toBe(false);
    expect(key.hasAttribute("name")).toBe(false);

    const note = screen.getByTestId("assistant-key-note").textContent ?? "";
    expect(note).toContain("local World Builder process");
    expect(note).toContain("this session only");
    for (const place of ["world file", "export", "logs", "browser's storage"]) {
      expect(note).toContain(place);
    }
  });

  it("offers the provider kinds the service says it supports", async () => {
    assistantService();
    const first = renderPanel();
    await screen.findByTestId("assistant-form");
    const select = screen.getByTestId("assistant-provider") as HTMLSelectElement;
    expect(Array.from(select.options).map((o) => o.value)).toEqual(["openai_compatible"]);
    expect(select.value).toBe("openai_compatible");

    // The list is the service's: another list is shown as it is answered.
    assistantService({ supportedKinds: ["kind_one", "kind_two"] });
    first.rerender({ sessionId: "sess_two_kinds" });
    await waitFor(() =>
      expect(
        Array.from((screen.getByTestId("assistant-provider") as HTMLSelectElement).options).map(
          (o) => o.value,
        ),
      ).toEqual(["kind_one", "kind_two"]),
    );
  });

  it("names the missing fields and keeps Connect disabled until all four are given", async () => {
    assistantService();
    const { user } = renderPanel();
    await screen.findByTestId("assistant-form");
    expect(screen.getByTestId("assistant-connect")).toBeDisabled();
    expect(screen.getByTestId("assistant-form-hint").textContent).toBe(
      "Needed: base URL, API key, model.",
    );
    await user.type(screen.getByTestId("assistant-base-url"), BASE_URL);
    await user.type(screen.getByTestId("assistant-model"), MODEL);
    expect(screen.getByTestId("assistant-form-hint").textContent).toBe("Needed: API key.");
    expect(screen.getByTestId("assistant-connect")).toBeDisabled();
    await user.type(screen.getByTestId("assistant-api-key"), FAKE_KEY);
    expect(screen.queryByTestId("assistant-form-hint")).toBeNull();
    expect(screen.getByTestId("assistant-connect")).toBeEnabled();
  });

  it("sends the four fields once, in the connect request only, and shows the status", async () => {
    const service = assistantService();
    const { user, onChanged } = renderPanel();
    await fillForm(user);
    // While it is typed the key is the live value of the input and nowhere
    // else: not an attribute, not text of the page.
    expect((screen.getByTestId("assistant-api-key") as HTMLInputElement).value).toBe(FAKE_KEY);
    expect(document.documentElement.outerHTML).not.toContain(FAKE_KEY);
    expect(onChanged).not.toHaveBeenCalled();

    await user.click(screen.getByTestId("assistant-connect"));
    const status = await screen.findByTestId("assistant-status");

    const connects = service.callsTo("POST", "/assistant/connect");
    expect(connects).toHaveLength(1);
    expect(connects[0].path).toBe(`/session/${SESSION}/assistant/connect`);
    expect(connects[0].body).toEqual({
      provider_kind: "openai_compatible",
      base_url: BASE_URL,
      api_key: FAKE_KEY,
      model: MODEL,
    });
    // No other request carries the key, in its path or its body.
    for (const call of service.calls) {
      if (call === connects[0]) continue;
      expect(`${call.path} ${JSON.stringify(call.body ?? null)}`).not.toContain(FAKE_KEY);
    }
    expect(connects[0].path).not.toContain(FAKE_KEY);

    expect(status.textContent).toContain("Connected");
    expect(screen.getByTestId("assistant-status-provider").textContent).toBe("openai_compatible");
    expect(screen.getByTestId("assistant-status-base-url").textContent).toBe(BASE_URL);
    expect(screen.getByTestId("assistant-status-model").textContent).toBe(MODEL);
    expect(screen.getByTestId("assistant-panel")).toHaveAttribute("data-connected", "true");
    // The form, and the key input with it, is gone.
    expect(screen.queryByTestId("assistant-api-key")).toBeNull();
    expect(document.documentElement.outerHTML).not.toContain(FAKE_KEY);
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("empties the key input when the service refuses the connection", async () => {
    const service = assistantService({ connect: () => fx<RefusalBody>("connect_bad_base_url") });
    const { user, onChanged } = renderPanel();
    await fillForm(user);
    await user.click(screen.getByTestId("assistant-connect"));
    const error = await screen.findByTestId("assistant-error");
    expect(error).toHaveAttribute("data-reason", "invalid_request");
    expect(error.textContent).toContain(fx<RefusalBody>("connect_bad_base_url").body.message);
    expect(service.callsTo("POST", "/assistant/connect")).toHaveLength(1);
    // Still the form; the key has to be typed again, the rest is kept.
    expect((screen.getByTestId("assistant-api-key") as HTMLInputElement).value).toBe("");
    expect((screen.getByTestId("assistant-base-url") as HTMLInputElement).value).toBe(BASE_URL);
    expect((screen.getByTestId("assistant-model") as HTMLInputElement).value).toBe(MODEL);
    expect(screen.getByTestId("assistant-connect")).toBeDisabled();
    expect(screen.getByTestId("assistant-form-hint").textContent).toBe("Needed: API key.");
    expect(document.documentElement.outerHTML).not.toContain(FAKE_KEY);
    expect(onChanged).not.toHaveBeenCalled();
  });

  it("redacts the key from a refusal that repeats it", async () => {
    // The service never repeats a submitted value; an answer that is not the
    // service's (a proxy in between) might.
    assistantService({
      connect: (body) => ({
        status: 400,
        body: { ok: false, reason: "invalid_request", message: `bad header value ${String(body.api_key)}` },
      }),
    });
    const { user } = renderPanel();
    await fillForm(user);
    await user.click(screen.getByTestId("assistant-connect"));
    const error = await screen.findByTestId("assistant-error");
    expect(error.textContent).toContain("bad header value [redacted]");
    expect(document.documentElement.outerHTML).not.toContain(FAKE_KEY);
  });

  // The rule of the service (engine/world_builder/assistant_adapter.py
  // MIN_SCRUB_KEY_LENGTH = 8): a key shorter than 8 characters is a placeholder
  // for an endpoint that needs none, and is not looked for in text.
  it.each([
    ["1", "the port of base_url must be between 1 and 65535"],
    ["x", "the model endpoint did not answer: connection refused (proxy)"],
    ["1234567", "upstream said 1234567 is not a number it knows"],
  ])("does not mask a placeholder key ('%s') in a refusal", async (key, message) => {
    assistantService({
      connect: () => ({ status: 400, body: { ok: false, reason: "invalid_request", message } }),
    });
    const { user } = renderPanel();
    await fillForm(user, key);
    await user.click(screen.getByTestId("assistant-connect"));
    const error = await screen.findByTestId("assistant-error");
    expect(error.textContent).toContain(message);
    expect(error.textContent).not.toContain("[redacted]");
  });

  it("masks a key of 8 characters, the shortest the service masks, also in the upstream detail", async () => {
    const key = "12345678";
    assistantService({
      connect: (body) => ({
        status: 502,
        body: {
          ok: false,
          reason: "assistant_upstream_error",
          message: `the endpoint refused ${String(body.api_key)} on port 1`,
          upstream_status: 401,
          upstream_detail: `key ${String(body.api_key)} is not valid; 1 attempt`,
        },
      }),
    });
    const { user } = renderPanel();
    await fillForm(user, key);
    await user.click(screen.getByTestId("assistant-connect"));
    const error = await screen.findByTestId("assistant-error");
    expect(error.textContent).toContain("the endpoint refused [redacted] on port 1");
    expect(error.textContent).toContain("key [redacted] is not valid; 1 attempt");
    expect(document.documentElement.outerHTML).not.toContain(key);
  });

  it("shows a failed status read and reads again on request", async () => {
    const service = assistantService({
      status: (_sessionId, nth) => (nth === 1 ? fx<RefusalBody>("status_unknown_session") : undefined),
    });
    const { user, onChanged } = renderPanel();
    const error = await screen.findByTestId("assistant-status-error");
    expect(error).toHaveAttribute("data-reason", "session_not_found");
    expect(screen.queryByTestId("assistant-form")).toBeNull();
    await user.click(screen.getByTestId("assistant-status-retry"));
    await screen.findByTestId("assistant-form");
    expect(service.callsTo("GET", "/assistant")).toHaveLength(2);
    // Reading the status never asks the shell to refresh (no loop).
    expect(onChanged).not.toHaveBeenCalled();
  });
});

describe("the key stays out of the browser (ADR-0012 decision 11)", () => {
  it("is in no storage, cookie, URL, console output or DOM after connect, message and disconnect", async () => {
    const setItem = vi.spyOn(Storage.prototype, "setItem");
    const consoles = (["log", "info", "warn", "error", "debug", "trace"] as const).map((level) =>
      vi.spyOn(console, level).mockImplementation(() => undefined),
    );
    const cookieSet = vi.spyOn(Document.prototype, "cookie", "set");
    const pushState = vi.spyOn(window.history, "pushState");
    const replaceState = vi.spyOn(window.history, "replaceState");
    const service = assistantService({ message: () => messageWithPreview() });
    const { user, onProposal } = renderPanel();

    await fillForm(user);
    expect(browserStateDump()).not.toContain(FAKE_KEY);
    await user.click(screen.getByTestId("assistant-connect"));
    await screen.findByTestId("assistant-status");
    expect(browserStateDump()).not.toContain(FAKE_KEY);

    await sendMessage(user, "Set the price of the fee");
    await waitFor(() => expect(roles()).toEqual(["user", "assistant"]));
    expect(onProposal).toHaveBeenCalledTimes(1);
    expect(browserStateDump()).not.toContain(FAKE_KEY);

    await user.click(screen.getByTestId("assistant-disconnect"));
    await screen.findByTestId("assistant-form");
    expect(browserStateDump()).not.toContain(FAKE_KEY);
    expect((screen.getByTestId("assistant-api-key") as HTMLInputElement).value).toBe("");

    // The panel writes no browser storage at all, and no cookie or URL.
    expect(setItem).not.toHaveBeenCalled();
    expect(cookieSet).not.toHaveBeenCalled();
    expect(pushState).not.toHaveBeenCalled();
    expect(replaceState).not.toHaveBeenCalled();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
    for (const spy of consoles) {
      expect(JSON.stringify(spy.mock.calls.map((args) => args.map(String)))).not.toContain(FAKE_KEY);
    }
    // Sent once, to the connect route.
    const carriers = service.calls.filter((c) =>
      `${c.path} ${JSON.stringify(c.body ?? null)}`.includes(FAKE_KEY),
    );
    expect(carriers.map((c) => `${c.method} ${c.path}`)).toEqual([
      `POST /session/${SESSION}/assistant/connect`,
    ]);
  });

  it("does not bring the key back when the form returns", async () => {
    assistantService();
    const { user } = renderPanel();
    await connect(user);
    await user.click(screen.getByTestId("assistant-disconnect"));
    await screen.findByTestId("assistant-form");
    // The base URL and the model come back from the status; the key does not.
    expect((screen.getByTestId("assistant-base-url") as HTMLInputElement).value).toBe(BASE_URL);
    expect((screen.getByTestId("assistant-model") as HTMLInputElement).value).toBe(MODEL);
    expect((screen.getByTestId("assistant-api-key") as HTMLInputElement).value).toBe("");
    expect(screen.getByTestId("assistant-connect")).toBeDisabled();
  });
});

describe("a short key is a placeholder (key_scrubbed)", () => {
  /** Shorter than 8 characters, and text no fixture or page copy contains. */
  const SHORT_KEY = "k-7Qz";

  it("says that the key is short, is treated as a placeholder and is not masked in replies", async () => {
    const service = assistantService({ keyScrubbed: false });
    const { user } = renderPanel();
    await fillForm(user, SHORT_KEY);
    await user.click(screen.getByTestId("assistant-connect"));
    await screen.findByTestId("assistant-status");
    expect(service.callsTo("POST", "/assistant/connect")[0].body.api_key).toBe(SHORT_KEY);

    const line = screen.getByTestId("assistant-placeholder-key");
    expect(line.textContent).toMatch(/shorter than 8 characters/);
    expect(line.textContent).toMatch(/placeholder/);
    expect(line.textContent).toMatch(/not masked in replies/);
    // One quiet line, not an alert.
    expect(screen.getAllByTestId("assistant-placeholder-key")).toHaveLength(1);
    expect(line).toHaveClass("wb-asst-hint");
    expect(line).not.toHaveAttribute("role");
    // The line is about the key; it does not show it, and the page keeps it nowhere.
    expect(browserStateDump()).not.toContain(SHORT_KEY);
  });

  it("is not said while the service masks the key", async () => {
    assistantService({ keyScrubbed: true });
    const { user } = renderPanel();
    await connect(user);
    expect(screen.queryByTestId("assistant-placeholder-key")).toBeNull();
  });

  it("is not said for the status the service answers to a key it masks", async () => {
    // As captured: the capture connected with a placeholder of ordinary length.
    expect(fx<AssistantStatus>("status_connected").body.key_scrubbed).toBe(true);
    assistantService();
    const { user } = renderPanel();
    await connect(user);
    expect(screen.queryByTestId("assistant-placeholder-key")).toBeNull();
  });

  it("is not said when the status has no such field: an absent field is read as true", async () => {
    const service = assistantService({ keyScrubbed: "absent" });
    const { user } = renderPanel();
    await connect(user);
    expect(service.callsTo("GET", "/assistant").length).toBeGreaterThan(0);
    expect(screen.queryByTestId("assistant-placeholder-key")).toBeNull();
  });

  it("is said again after a page reload, from the status the service answers", async () => {
    assistantService({ connected: [SESSION], keyScrubbed: false });
    renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    expect(screen.getByTestId("assistant-placeholder-key")).toBeInTheDocument();
  });

  it("goes with the connection: Disconnect returns to the form without it", async () => {
    assistantService({ keyScrubbed: false });
    const { user } = renderPanel();
    await fillForm(user, SHORT_KEY);
    await user.click(screen.getByTestId("assistant-connect"));
    await screen.findByTestId("assistant-placeholder-key");
    await user.click(screen.getByTestId("assistant-disconnect"));
    await screen.findByTestId("assistant-form");
    expect(screen.queryByTestId("assistant-placeholder-key")).toBeNull();
    expect((screen.getByTestId("assistant-api-key") as HTMLInputElement).value).toBe("");
    expect(browserStateDump()).not.toContain(SHORT_KEY);
  });

  it("a not-connected status with key_scrubbed false shows the form and no such line", async () => {
    // The service answers `key_scrubbed: false` while no key is held.
    expect(fx<AssistantStatus>("status_disconnected").body.key_scrubbed).toBe(false);
    assistantService();
    renderPanel();
    await screen.findByTestId("assistant-form");
    expect(screen.queryByTestId("assistant-placeholder-key")).toBeNull();
  });
});

describe("conversation", () => {
  it("shows the user's message and the reply, and asks the shell to refresh", async () => {
    const service = assistantService({ connected: [SESSION] });
    const { user, onProposal, onChanged } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    expect(screen.getByTestId("assistant-empty")).toBeInTheDocument();
    expect(screen.getByTestId("assistant-send")).toBeDisabled();

    await sendMessage(user, "Set a price on a fee");
    await waitFor(() => expect(roles()).toEqual(["user", "assistant"]));
    const [mine, reply] = screen.getAllByTestId("assistant-message");
    expect(mine.textContent).toContain("Set a price on a fee");
    expect(reply.textContent).toContain(messageTextOnly().body.reply);
    expect(service.callsTo("POST", "/assistant/message").map((c) => c.body)).toEqual([
      { text: "Set a price on a fee" },
    ]);
    expect((screen.getByTestId("assistant-input") as HTMLTextAreaElement).value).toBe("");
    // A reply without a preview proposes nothing.
    expect(onProposal).not.toHaveBeenCalled();
    expect(screen.queryByTestId("assistant-proposal")).toBeNull();
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("Enter sends and Shift+Enter starts a new line", async () => {
    const service = assistantService({ connected: [SESSION] });
    const { user } = renderPanel({ assistant: { connected: true } });
    const input = (await screen.findByTestId("assistant-input")) as HTMLTextAreaElement;
    await user.type(input, "first line{Shift>}{Enter}{/Shift}second line");
    expect(input.value).toBe("first line\nsecond line");
    expect(service.callsTo("POST", "/assistant/message")).toHaveLength(0);
    await user.type(input, "{Enter}");
    await waitFor(() => expect(roles()).toEqual(["user", "assistant"]));
    expect(service.callsTo("POST", "/assistant/message").map((c) => c.body)).toEqual([
      { text: "first line\nsecond line" },
    ]);
    expect(input.value).toBe("");
  });

  it("is busy while the service answers and does not send a second message meanwhile", async () => {
    const answer = deferred<Captured>();
    const service = assistantService({ connected: [SESSION], message: () => answer.promise });
    const { user } = renderPanel({ assistant: { connected: true } });
    const input = (await screen.findByTestId("assistant-input")) as HTMLTextAreaElement;
    await user.type(input, "first{Enter}");
    expect(await screen.findByTestId("assistant-busy")).toBeInTheDocument();
    expect(screen.getByTestId("assistant-panel")).toHaveAttribute("aria-busy", "true");
    expect(roles()).toEqual(["user"]);
    // The next message can be typed, and is not sent while the first is open.
    await user.type(input, "second{Enter}");
    expect(screen.getByTestId("assistant-send")).toBeDisabled();
    expect(service.callsTo("POST", "/assistant/message")).toHaveLength(1);
    expect(input.value).toBe("second");

    answer.resolve(messageTextOnly());
    await waitFor(() => expect(roles()).toEqual(["user", "assistant"]));
    expect(screen.queryByTestId("assistant-busy")).toBeNull();
    expect(screen.getByTestId("assistant-send")).toBeEnabled();
    expect(input.value).toBe("second");
  });

  it("shows an upstream error inline, with what the endpoint answered", async () => {
    const refusal = fx<RefusalBody>("message_upstream_error");
    assistantService({ connected: [SESSION], message: () => refusal });
    const { user, onProposal, onChanged } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Price the fee");
    const error = await screen.findByTestId("assistant-error");
    expect(error).toHaveAttribute("data-reason", "assistant_upstream_error");
    expect(error).toHaveAttribute("data-status", "502");
    expect(error.textContent).toContain(refusal.body.message);
    expect(screen.getByTestId("assistant-error-upstream-status").textContent).toContain("HTTP 401");
    expect(screen.getByTestId("assistant-error-upstream-detail").textContent).toBe(
      refusal.body.upstream_detail,
    );
    // The message was not delivered: it is marked, and back in the box.
    const [mine] = screen.getAllByTestId("assistant-message");
    expect(mine).toHaveAttribute("data-failed", "true");
    expect(roles()).toEqual(["user"]);
    expect((screen.getByTestId("assistant-input") as HTMLTextAreaElement).value).toBe("Price the fee");
    // Still connected: an upstream failure does not drop the key.
    expect(screen.getByTestId("assistant-status")).toBeInTheDocument();
    expect(onProposal).not.toHaveBeenCalled();
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("shows a busy refusal inline and clears it with the next answer", async () => {
    const service = assistantService({
      connected: [SESSION],
      message: (_text, nth) => (nth === 1 ? fx<RefusalBody>("message_busy") : messageTextOnly()),
    });
    const { user } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Are you there");
    const error = await screen.findByTestId("assistant-error");
    expect(error).toHaveAttribute("data-reason", "assistant_busy");
    expect(error.textContent).toContain(fx<RefusalBody>("message_busy").body.message);
    expect(screen.getByTestId("assistant-status")).toBeInTheDocument();

    await user.click(screen.getByTestId("assistant-send"));
    await waitFor(() => expect(roles()).toEqual(["user", "user", "assistant"]));
    expect(screen.queryByTestId("assistant-error")).toBeNull();
    expect(service.callsTo("POST", "/assistant/message")).toHaveLength(2);
  });

  it("returns to the form when the service says the assistant is not connected", async () => {
    const service = assistantService({
      connected: [SESSION],
      message: () => {
        service.dropKey(SESSION);
        return fx<RefusalBody>("message_not_connected");
      },
    });
    const { user } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Hello");
    await screen.findByTestId("assistant-form");
    expect(screen.getByTestId("assistant-notice").textContent).toContain("no longer connected");
    expect(screen.queryByTestId("assistant-message")).toBeNull();
  });

  it("says when the process holds earlier messages of the connection (page reload)", async () => {
    assistantService({ connected: [SESSION], messageCount: 4 });
    renderPanel({ assistant: { connected: true } });
    const earlier = await screen.findByTestId("assistant-earlier");
    expect(earlier.textContent).toContain("4 earlier messages");
    expect(screen.queryByTestId("assistant-message")).toBeNull();
  });
});

describe("proposals (criterion 11, UI side)", () => {
  it("hands the preview of an answer to onProposal and lists the proposal", async () => {
    const answer = messageWithPreview();
    const service = assistantService({ connected: [SESSION], message: () => answer });
    const { user, onProposal, onChanged } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Set the price of the fee to 0.25");
    await waitFor(() => expect(onProposal).toHaveBeenCalledTimes(1));
    // The body the service made, as it made it.
    expect(onProposal).toHaveBeenCalledWith(messageWithPreview().body.preview);
    const body = onProposal.mock.calls[0][0];
    expect(body.origin).toBe("assistant");
    expect(body.operations.map((op) => op.op)).toEqual(["set_fee_price"]);

    const proposal = answer.body.proposals[0];
    const row = screen.getByTestId("assistant-proposal");
    expect(row).toHaveAttribute("data-preview-id", proposal.preview_id);
    expect(row).toHaveAttribute("data-valid", String(proposal.valid));
    expect(row).toHaveAttribute("data-opened", "true");
    expect(within(row).getByTestId("assistant-proposal-operations").textContent).toBe("set_fee_price");
    expect(within(row).getByTestId("assistant-proposal-valid").textContent).toBe("has errors");
    expect(within(row).getByTestId("assistant-proposal-codes").textContent).toBe(
      proposal.error_codes.join(""),
    );
    expect(onChanged).toHaveBeenCalledTimes(1);
    // The assistant never applies: the panel asked for no apply and no preview of its own.
    expect(service.calls.filter((c) => c.path.endsWith("/apply"))).toHaveLength(0);
    expect(service.calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual([
      `/session/${SESSION}/assistant/message`,
    ]);
  });

  it("hands on the route mismatches and companion fixes of the preview, and says the preview holds them", async () => {
    // An answer captured with both findings in its preview (capture_preview_findings.py).
    const answer = findings.assistantKiosk();
    const preview = answer.body.preview!;
    expect(preview.route_mismatches).toHaveLength(1);
    expect(preview.companion_fixes).toHaveLength(1);
    const service = assistantService({ connected: [SESSION], message: () => answer });
    const { user, onProposal } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, answer.request!.text);
    await waitFor(() => expect(onProposal).toHaveBeenCalledTimes(1));
    // The dialog gets the body as the service made it, both lists included.
    const body = onProposal.mock.calls[0][0];
    expect(body).toEqual(findings.assistantKiosk().body.preview);
    expect(body.route_mismatches).toEqual(preview.route_mismatches);
    expect(body.companion_fixes).toEqual(preview.companion_fixes);

    const row = screen.getByTestId("assistant-proposal");
    const hint = within(row).getByTestId("assistant-proposal-findings");
    expect(hint).toHaveAttribute("data-route-mismatches", "1");
    expect(hint).toHaveAttribute("data-companion-fixes", "1");
    expect(hint.textContent).toBe("1 route warning, 1 companion fix: Review shows them in the preview.");
    // The panel accepts no fix and makes no preview of its own.
    expect(service.calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual([
      `/session/${SESSION}/assistant/message`,
    ]);
  });

  it("says nothing of findings for a preview that has none, or for a proposal whose preview it does not hold", async () => {
    // A preview with a fix and no mismatch names only the fix.
    const withFix = findings.assistantUnbank();
    // A second proposal of the same answer: the panel holds no preview body of it.
    const other = { ...withFix.body.proposals[0], preview_id: "prev_other" };
    withFix.body.proposals = [other, withFix.body.proposals[0]];
    // An answer whose preview has neither list filled.
    const plain = findings.assistantUnbank();
    plain.body.preview!.companion_fixes = [];
    assistantService({
      connected: [SESSION],
      message: (_text, nth) => (nth === 1 ? withFix : plain),
    });
    const { user } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "first");
    await waitFor(() => expect(screen.getAllByTestId("assistant-proposal")).toHaveLength(2));
    const [unopened, opened] = screen.getAllByTestId("assistant-proposal");
    expect(within(unopened).queryByTestId("assistant-proposal-findings")).toBeNull();
    expect(within(opened).getByTestId("assistant-proposal-findings").textContent).toBe(
      "1 companion fix: Review shows it in the preview.",
    );

    await sendMessage(user, "second");
    await waitFor(() => expect(screen.getAllByTestId("assistant-proposal")).toHaveLength(3));
    const last = screen.getAllByTestId("assistant-proposal")[2];
    expect(within(last).queryByTestId("assistant-proposal-findings")).toBeNull();
  });

  it("marks a valid proposal as valid and lists every proposal of the answer", async () => {
    const answer = messageWithPreview();
    const second = { ...answer.body.proposals[0], preview_id: "prev_second", valid: true, error_codes: [] };
    answer.body.proposals = [answer.body.proposals[0], second];
    assistantService({ connected: [SESSION], message: () => answer });
    const { user } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Two batches");
    await waitFor(() => expect(screen.getAllByTestId("assistant-proposal")).toHaveLength(2));
    const [first, other] = screen.getAllByTestId("assistant-proposal");
    expect(first).toHaveAttribute("data-valid", "false");
    expect(other).toHaveAttribute("data-valid", "true");
    expect(within(other).getByTestId("assistant-proposal-valid").textContent).toBe("valid");
    expect(within(other).queryByTestId("assistant-proposal-codes")).toBeNull();
    // Only the preview the answer carries was opened.
    expect(first).toHaveAttribute("data-opened", "true");
    expect(other).toHaveAttribute("data-opened", "false");
  });

  it("Review reads the preview from the service and opens it", async () => {
    const answer = messageWithPreview();
    const previewId = answer.body.proposals[0].preview_id;
    const service = assistantService({
      connected: [SESSION],
      message: () => answer,
      preview: (id) => (id === previewId ? fx<PreviewBody>("get_preview") : undefined),
    });
    const { user, onProposal } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Set the price of the fee to 0.25");
    await waitFor(() => expect(onProposal).toHaveBeenCalledTimes(1));

    await user.click(screen.getByTestId("assistant-proposal-review"));
    await waitFor(() => expect(onProposal).toHaveBeenCalledTimes(2));
    expect(service.callsTo("GET", `/session/${SESSION}/preview/${previewId}`)).toHaveLength(1);
    expect(onProposal.mock.calls[1][0]).toEqual(fx<PreviewBody>("get_preview").body);
    expect(screen.getByTestId("assistant-proposal")).toHaveAttribute("data-state", "pending");
    expect(screen.queryByTestId("assistant-proposal-note")).toBeNull();
    expect(screen.getByTestId("assistant-proposal-review")).toBeEnabled();
    expect(service.calls.filter((c) => c.path.endsWith("/apply"))).toHaveLength(0);
  });

  it("Review of a preview that was already applied says so and opens nothing", async () => {
    assistantService({
      connected: [SESSION],
      message: () => messageWithPreview(),
      preview: () => fx<RefusalBody>("get_preview_applied"),
    });
    const { user, onProposal, onChanged } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Set the price of the fee to 0.25");
    await waitFor(() => expect(onProposal).toHaveBeenCalledTimes(1));
    await user.click(screen.getByTestId("assistant-proposal-review"));
    const note = await screen.findByTestId("assistant-proposal-note");
    expect(note.textContent).toContain("already applied");
    expect(screen.getByTestId("assistant-proposal")).toHaveAttribute("data-state", "applied");
    expect(screen.getByTestId("assistant-proposal-review")).toBeDisabled();
    expect(onProposal).toHaveBeenCalledTimes(1);
    // Once for the exchange, once so the shell reads the pending previews again.
    expect(onChanged).toHaveBeenCalledTimes(2);
  });

  it("Review of a preview the session no longer holds says so and opens nothing", async () => {
    assistantService({
      connected: [SESSION],
      message: () => messageWithPreview(),
      preview: () => fx<RefusalBody>("get_preview_missing"),
    });
    const { user, onProposal } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Set the price of the fee to 0.25");
    await waitFor(() => expect(onProposal).toHaveBeenCalledTimes(1));
    await user.click(screen.getByTestId("assistant-proposal-review"));
    const note = await screen.findByTestId("assistant-proposal-note");
    expect(note.textContent).toContain("no longer pending");
    expect(screen.getByTestId("assistant-proposal")).toHaveAttribute("data-state", "gone");
    expect(screen.getByTestId("assistant-proposal-review")).toBeDisabled();
    expect(onProposal).toHaveBeenCalledTimes(1);
  });

  it("says when a batch the model proposed was refused and made no preview", async () => {
    assistantService({
      connected: [SESSION],
      message: () => fx<AssistantMessageResult>("message_refused_batch"),
    });
    const { user, onProposal } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Do something the catalog does not name");
    const note = await screen.findByTestId("assistant-refused-batches");
    expect(note.textContent).toContain("1 batch");
    expect(note.textContent).toContain("made no preview");
    expect(screen.queryByTestId("assistant-proposal")).toBeNull();
    expect(onProposal).not.toHaveBeenCalled();
  });
});

describe("disconnect (criterion 12, UI side)", () => {
  it("calls the route, returns to the form and drops the conversation", async () => {
    const service = assistantService({ connected: [SESSION] });
    const { user, onChanged } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Hello");
    await waitFor(() => expect(roles()).toEqual(["user", "assistant"]));
    onChanged.mockClear();

    await user.click(screen.getByTestId("assistant-disconnect"));
    await screen.findByTestId("assistant-form");
    const disconnects = service.callsTo("POST", "/assistant/disconnect");
    expect(disconnects).toHaveLength(1);
    expect(disconnects[0].path).toBe(`/session/${SESSION}/assistant/disconnect`);
    expect(screen.getByTestId("assistant-panel")).toHaveAttribute("data-connected", "false");
    expect(screen.queryByTestId("assistant-status")).toBeNull();
    expect(screen.queryByTestId("assistant-message")).toBeNull();
    expect(screen.queryByTestId("assistant-input")).toBeNull();
    expect(screen.getByTestId("assistant-notice").textContent).toContain("dropped the key");
    expect(onChanged).toHaveBeenCalledTimes(1);
  });

  it("drops an answer that arrives after the disconnect", async () => {
    const answer = deferred<Captured>();
    assistantService({ connected: [SESSION], message: () => answer.promise });
    const { user, onProposal } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Set the price of the fee");
    await screen.findByTestId("assistant-busy");
    await user.click(screen.getByTestId("assistant-disconnect"));
    await screen.findByTestId("assistant-form");

    answer.resolve(messageWithPreview());
    await new Promise((r) => setTimeout(r, 20));
    expect(onProposal).not.toHaveBeenCalled();
    expect(screen.queryByTestId("assistant-message")).toBeNull();
    expect(screen.getByTestId("assistant-form")).toBeInTheDocument();
  });

  it("stays connected and says so when the disconnect did not go through", async () => {
    const service = assistantService({
      connected: [SESSION],
      disconnect: () => ({ status: 500, body: { ok: false, reason: "internal_error", message: "boom" } }),
    });
    const { user } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await user.click(screen.getByTestId("assistant-disconnect"));
    const error = await screen.findByTestId("assistant-error");
    expect(error.textContent).toContain("boom");
    // The service still says connected, so the panel does too.
    await waitFor(() => expect(service.callsTo("GET", "/assistant")).toHaveLength(2));
    expect(screen.getByTestId("assistant-status")).toBeInTheDocument();
  });
});

describe("session changes", () => {
  it("another session starts with no conversation and reads its own status", async () => {
    const service = assistantService({ connected: [SESSION] });
    const { user, rerender } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Hello");
    await waitFor(() => expect(roles()).toEqual(["user", "assistant"]));
    await user.type(screen.getByTestId("assistant-input"), "half typed");

    rerender({ sessionId: "sess_other", assistant: { connected: false } });
    await screen.findByTestId("assistant-form");
    expect(screen.getByTestId("assistant-panel")).toHaveAttribute("data-session-id", "sess_other");
    expect(screen.queryByTestId("assistant-message")).toBeNull();
    expect(screen.queryByTestId("assistant-notice")).toBeNull();
    expect(service.callsTo("GET", "/session/sess_other/assistant")).toHaveLength(1);
    expect((screen.getByTestId("assistant-api-key") as HTMLInputElement).value).toBe("");
    expect((screen.getByTestId("assistant-base-url") as HTMLInputElement).value).toBe("");
  });

  it("a connected session that replaces another shows no message of the first", async () => {
    assistantService({ connected: [SESSION, "sess_other"] });
    const { user, rerender } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Hello");
    await waitFor(() => expect(roles()).toEqual(["user", "assistant"]));

    rerender({ sessionId: "sess_other", assistant: { connected: true } });
    await waitFor(() =>
      expect(screen.getByTestId("assistant-panel")).toHaveAttribute("data-session-id", "sess_other"),
    );
    await screen.findByTestId("assistant-status");
    expect(screen.queryByTestId("assistant-message")).toBeNull();
    expect((screen.getByTestId("assistant-input") as HTMLTextAreaElement).value).toBe("");
  });

  it("a key typed and not sent does not survive a change of session", async () => {
    assistantService();
    const { user, rerender } = renderPanel();
    await fillForm(user);
    rerender({ sessionId: "sess_other" });
    await waitFor(() =>
      expect(screen.getByTestId("assistant-panel")).toHaveAttribute("data-session-id", "sess_other"),
    );
    await screen.findByTestId("assistant-form");
    expect((screen.getByTestId("assistant-api-key") as HTMLInputElement).value).toBe("");
    expect(document.documentElement.outerHTML).not.toContain(FAKE_KEY);
  });

  it("shows the form again when a refresh says the process dropped the key", async () => {
    const service = assistantService({ connected: [SESSION] });
    const { user, rerender } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "Hello");
    await waitFor(() => expect(roles()).toEqual(["user", "assistant"]));

    // The shell read the session again and it says not connected.
    service.dropKey(SESSION);
    rerender({ assistant: { connected: false } });
    await screen.findByTestId("assistant-form");
    expect(service.callsTo("GET", `/session/${SESSION}/assistant`)).toHaveLength(2);
    expect(screen.getByTestId("assistant-notice").textContent).toContain("no longer connected");
    expect(screen.queryByTestId("assistant-message")).toBeNull();
    expect(screen.queryByTestId("assistant-status")).toBeNull();
  });

  it("does not read the status again when a refresh agrees with it", async () => {
    const service = assistantService({ connected: [SESSION] });
    const { rerender } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    const connectedStatus = fx<AssistantStatus>("status_connected").body;
    rerender({
      assistant: {
        connected: true,
        provider_kind: connectedStatus.provider_kind,
        base_url: connectedStatus.base_url,
        model: connectedStatus.model,
      },
    });
    await new Promise((r) => setTimeout(r, 20));
    expect(service.callsTo("GET", "/assistant")).toHaveLength(1);
  });
});

describe("in the page (App.tsx slot)", () => {
  it("an assistant proposal opens the ordinary preview dialog and is applied only on Confirm", async () => {
    const answer = messageWithPreview();
    const previewBody = answer.body.preview as PreviewBody;
    const connectedSessions = new Set<string>();
    const service = fakeService({
      extra: (call) => {
        const m = /^\/session\/([^/]+)\/assistant(\/[a-z]+)?$/.exec(call.path);
        if (!m) return undefined;
        const status = (): Captured => ({
          status: 200,
          body: {
            ...fx<AssistantStatus>(connectedSessions.has(m[1]) ? "status_connected" : "status_disconnected")
              .body,
            session_id: m[1],
          },
        });
        switch (`${call.method} ${m[2] ?? ""}`) {
          case "GET ":
            return status();
          case "POST /connect":
            connectedSessions.add(m[1]);
            return status();
          case "POST /message":
            return answer;
          case "POST /disconnect":
            connectedSessions.delete(m[1]);
            return status();
          default:
            return undefined;
        }
      },
    });
    const user = userEvent.setup();
    render(<App />);
    await waitFor(() =>
      expect((menuControl("select-template") as HTMLSelectElement).options.length).toBe(
        captured.templates().body.templates.length + 1,
      ),
    );
    await user.click(menuControl("btn-new-world"));
    await screen.findByTestId("session-status");
    const sessionId = captured.openBlank().body.session_id;
    // The panel is on the Assistant view.
    expect(screen.queryByTestId("assistant-panel")).toBeNull();
    openView("assistant");
    const slot = within(await screen.findByTestId("slot-assistant"));
    await slot.findByTestId("assistant-form");

    await user.type(slot.getByTestId("assistant-base-url"), BASE_URL);
    await user.type(slot.getByTestId("assistant-api-key"), FAKE_KEY);
    await user.type(slot.getByTestId("assistant-model"), MODEL);
    await user.click(slot.getByTestId("assistant-connect"));
    await slot.findByTestId("assistant-status");
    expect(document.documentElement.outerHTML).not.toContain(FAKE_KEY);

    expect(screen.queryByTestId("preview-dialog")).toBeNull();
    await user.type(slot.getByTestId("assistant-input"), "Set the price of the fee to 0.25{Enter}");
    // The proposal is shown by the same dialog a preview of the user's is.
    const dialog = within(await screen.findByTestId("preview-dialog"));
    expect(dialog.getByTestId("preview-operations").textContent).toContain("set_fee_price");
    expect(slot.getByTestId("assistant-proposal")).toHaveAttribute(
      "data-preview-id",
      previewBody.preview_id,
    );
    // Nothing is applied by the assistant or by the panel.
    expect(service.callsTo("POST", "/apply")).toHaveLength(0);

    await user.click(dialog.getByTestId("preview-confirm"));
    await waitFor(() => expect(service.callsTo("POST", "/apply")).toHaveLength(1));
    expect(service.callsTo("POST", "/apply")[0].body).toEqual({ preview_id: previewBody.preview_id });
    expect(service.callsTo("POST", "/apply")[0].path).toBe(`/session/${sessionId}/apply`);

    // The key went to the connect route and nowhere else.
    const carriers = service.calls.filter((c) =>
      `${c.path} ${JSON.stringify(c.body ?? null)}`.includes(FAKE_KEY),
    );
    expect(carriers.map((c) => `${c.method} ${c.path}`)).toEqual([
      `POST /session/${sessionId}/assistant/connect`,
    ]);
    expect(browserStateDump()).not.toContain(FAKE_KEY);
  });
});

describe("what the preview of a proposal holds, named apart (ADR-0012 decisions 34 and 38)", () => {
  it("counts optional changes and fixes that are not offered apart from the fixes", async () => {
    const answer = findings.assistantKiosk();
    const preview = answer.body.preview!;
    const fix = { ...preview.companion_fixes[0], kind: "fix" as const };
    // An optional change repairs no code; a withheld fix is no entry of the list.
    const offer = {
      fix_id: "load_funding_trigger:rail_profile/fee_rail_extra",
      kind: "offer" as const,
      code: null,
      text: "fee_rail_extra does not accrue on a banked load until Load-Funding is added.",
      operations: [{ op: "update_fee", args: {} }],
    };
    preview.companion_fixes = [fix, offer] as typeof preview.companion_fixes;
    (preview as unknown as { withheld_fixes: unknown[] }).withheld_fixes = [
      {
        code: "E_INVOICE_PARTY_PRODUCT_MISSING",
        reason: "would_add_product_to_settlement_chain",
        text: "No fix is offered for this side.",
      },
    ];
    assistantService({ connected: [SESSION], message: () => answer });
    const { user, onProposal } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, answer.request!.text);
    await waitFor(() => expect(onProposal).toHaveBeenCalledTimes(1));
    const hint = within(screen.getByTestId("assistant-proposal")).getByTestId(
      "assistant-proposal-findings",
    );
    expect(hint).toHaveAttribute("data-route-mismatches", "1");
    expect(hint).toHaveAttribute("data-companion-fixes", "1");
    expect(hint).toHaveAttribute("data-optional-changes", "1");
    expect(hint).toHaveAttribute("data-withheld-fixes", "1");
    expect(hint.textContent).toBe(
      "1 route warning, 1 companion fix, 1 optional change, 1 fix not offered: Review shows them in the preview.",
    );
  });

  it("a preview that holds only an optional change names it, and no fix", async () => {
    const answer = findings.assistantUnbank();
    const preview = answer.body.preview!;
    preview.route_mismatches = [];
    preview.companion_fixes = [
      { fix_id: "offer:1", kind: "offer", code: null, text: "optional", operations: [] },
    ] as unknown as typeof preview.companion_fixes;
    assistantService({ connected: [SESSION], message: () => answer });
    const { user, onProposal } = renderPanel({ assistant: { connected: true } });
    await screen.findByTestId("assistant-status");
    await sendMessage(user, "unbank");
    await waitFor(() => expect(onProposal).toHaveBeenCalledTimes(1));
    const hint = screen.getByTestId("assistant-proposal-findings");
    expect(hint).toHaveAttribute("data-companion-fixes", "0");
    expect(hint.textContent).toBe("1 optional change: Review shows it in the preview.");
  });
});

describe("drawn into a view of the page (chapter 104: only the open view is in the document)", () => {
  /** The panel as App.tsx holds it: always in the tree, drawn into the
   *  element of the Assistant view while that view is open. */
  function renderMounted() {
    const onProposal = vi.fn<(preview: PreviewBody) => void>();
    const onChanged = vi.fn<() => void>();
    const user = userEvent.setup();
    const slot = document.createElement("div");
    slot.setAttribute("data-testid", "assistant-view-slot");
    document.body.appendChild(slot);
    const panel = (mount: HTMLElement | null) => (
      <AssistantPanel
        sessionId={SESSION}
        assistant={{ connected: true }}
        onProposal={onProposal}
        onChanged={onChanged}
        mount={mount}
      />
    );
    const view = render(panel(slot));
    return {
      user,
      slot,
      onProposal,
      onChanged,
      /** The author opens another view: the Assistant view is taken off the page. */
      hide: () => view.rerender(panel(null)),
      show: () => view.rerender(panel(slot)),
      cleanup: () => slot.remove(),
    };
  }

  it("draws itself into the element it is given, and nothing while it has none", async () => {
    const service = assistantService({ connected: [SESSION] });
    const page = renderMounted();
    try {
      await screen.findByTestId("assistant-status");
      expect(page.slot.contains(screen.getByTestId("assistant-panel"))).toBe(true);
      page.hide();
      expect(screen.queryByTestId("assistant-panel")).toBeNull();
      expect(page.slot.childElementCount).toBe(0);
      page.show();
      expect(page.slot.contains(screen.getByTestId("assistant-panel"))).toBe(true);
      // One panel all along: the status was read once.
      expect(service.callsTo("GET", "/assistant")).toHaveLength(1);
    } finally {
      page.cleanup();
    }
  });

  it("keeps the conversation while it is off the page", async () => {
    assistantService({ connected: [SESSION] });
    const page = renderMounted();
    try {
      await screen.findByTestId("assistant-status");
      await sendMessage(page.user, "What does a custodian do?");
      await waitFor(() => expect(roles()).toEqual(["user", "assistant"]));
      const reply = screen.getAllByTestId("assistant-message")[1].textContent;
      page.hide();
      expect(screen.queryByTestId("assistant-message")).toBeNull();
      page.show();
      expect(roles()).toEqual(["user", "assistant"]);
      expect(screen.getAllByTestId("assistant-message")[1].textContent).toBe(reply);
    } finally {
      page.cleanup();
    }
  });

  it("an answer that arrives while it is off the page is not lost: the proposal is handed on, and listed when the view is back", async () => {
    const answer = messageWithPreview();
    const held = deferred<Captured>();
    assistantService({ connected: [SESSION], message: () => held.promise });
    const page = renderMounted();
    try {
      await screen.findByTestId("assistant-status");
      await sendMessage(page.user, "Set the price of the fee to 0.25");
      await screen.findByTestId("assistant-busy");
      // The author looks at another view while the model works: the panel
      // is off the page.
      page.hide();
      expect(screen.queryByTestId("assistant-panel")).toBeNull();
      expect(screen.queryByTestId("assistant-busy")).toBeNull();
      held.resolve(answer);
      await waitFor(() => expect(page.onProposal).toHaveBeenCalledTimes(1));
      expect(page.onProposal).toHaveBeenCalledWith(messageWithPreview().body.preview);
      expect(page.onChanged).toHaveBeenCalledTimes(1);
      page.show();
      expect(roles()).toEqual(["user", "assistant"]);
      expect(screen.getByTestId("assistant-proposal")).toHaveAttribute(
        "data-preview-id",
        answer.body.proposals[0].preview_id,
      );
      expect(screen.queryByTestId("assistant-busy")).toBeNull();
    } finally {
      page.cleanup();
    }
  });

  it("a key typed and not sent is gone with the view, and so is the mark that one was typed", async () => {
    assistantService();
    const onProposal = vi.fn();
    const onChanged = vi.fn();
    const user = userEvent.setup();
    const slot = document.createElement("div");
    document.body.appendChild(slot);
    const panel = (mount: HTMLElement | null) => (
      <AssistantPanel
        sessionId={SESSION}
        assistant={{ connected: false }}
        onProposal={onProposal}
        onChanged={onChanged}
        mount={mount}
      />
    );
    const view = render(panel(slot));
    try {
      await fillForm(user);
      expect(screen.getByTestId("assistant-connect")).toBeEnabled();
      view.rerender(panel(null));
      expect(document.documentElement.outerHTML).not.toContain(FAKE_KEY);
      view.rerender(panel(slot));
      // The base URL and the model are kept; the key is typed again.
      expect(screen.getByTestId("assistant-base-url")).toHaveValue(BASE_URL);
      expect(screen.getByTestId("assistant-model")).toHaveValue(MODEL);
      expect((screen.getByTestId("assistant-api-key") as HTMLInputElement).value).toBe("");
      expect(screen.getByTestId("assistant-connect")).toBeDisabled();
      expect(browserStateDump()).not.toContain(FAKE_KEY);
    } finally {
      slot.remove();
    }
  });

  it("left without a mount it is drawn where it stands, as before", async () => {
    assistantService({ connected: [SESSION] });
    const { container } = render(
      <AssistantPanel
        sessionId={SESSION}
        assistant={{ connected: true }}
        onProposal={vi.fn()}
        onChanged={vi.fn()}
      />,
    );
    await screen.findByTestId("assistant-status");
    expect(container.contains(screen.getByTestId("assistant-panel"))).toBe(true);
  });
});

describe("in the page: the conversation outlasts a look at another view", () => {
  it("the proposals of an answer are still listed after World and Graph were opened", async () => {
    const previewBody = messageWithPreview().body.preview!;
    const sessionId = captured.openBlank().body.session_id;
    let connected = true;
    const status = (): Captured => ({
      status: 200,
      body: {
        ...fx<AssistantStatus>(connected ? "status_connected" : "status_disconnected").body,
        session_id: sessionId,
        message_count: 0,
      },
    });
    fakeService({
      extra: (call) => {
        const m = /^\/session\/[^/]+\/assistant(\/[a-z]+)?$/.exec(call.path);
        if (!m) return undefined;
        switch (`${call.method} ${m[1] ?? ""}`) {
          case "GET ":
            return status();
          case "POST /message":
            return messageWithPreview();
          case "POST /disconnect":
            connected = false;
            return status();
          default:
            return undefined;
        }
      },
    });
    const user = userEvent.setup();
    render(<App />);
    await user.click(menuControl("btn-new-world"));
    await screen.findByTestId("session-status");
    openView("assistant");
    await screen.findByTestId("assistant-status");
    await user.type(screen.getByTestId("assistant-input"), "Set the price of the fee to 0.25{Enter}");
    await user.click(
      within(await screen.findByTestId("preview-dialog")).getByTestId("preview-cancel"),
    );
    expect(screen.getByTestId("assistant-proposal")).toHaveAttribute(
      "data-preview-id",
      previewBody.preview_id,
    );

    // The author checks the world and the graph, and comes back.
    openView("world");
    expect(screen.queryByTestId("assistant-panel")).toBeNull();
    openView("graph");
    openView("assistant");
    expect(roles()).toEqual(["user", "assistant"]);
    expect(screen.getByTestId("assistant-proposal")).toHaveAttribute(
      "data-preview-id",
      previewBody.preview_id,
    );
    expect(screen.getByTestId("assistant-proposal-review")).toBeEnabled();
  });
});
