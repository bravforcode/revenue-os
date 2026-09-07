import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { OutreachWorkspace } from "./OutreachWorkspace";

test("switching leads clears permission fields", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async (url: string) =>
        new Response(
          JSON.stringify(
            url.endsWith("/leads")
              ? [
                  { id: "a", name: "A" },
                  { id: "b", name: "B" },
                ]
              : [],
          ),
        ),
    ),
  );
  render(<OutreachWorkspace view="leads" />);
  await screen.findByRole("option", { name: "A" });
  fireEvent.change(screen.getByLabelText("Lead"), { target: { value: "a" } });
  fireEvent.change(screen.getByLabelText("Contact address"), {
    target: { value: "a@example.com" },
  });
  fireEvent.click(
    screen.getByLabelText("This person agreed to contact on this channel"),
  );
  fireEvent.change(screen.getByLabelText("Lead"), { target: { value: "b" } });
  expect(screen.getByLabelText("Contact address")).toHaveValue("");
  expect(
    screen.getByLabelText("This person agreed to contact on this channel"),
  ).not.toBeChecked();
});

test("late conversation response cannot replace the selected lead", async () => {
  let resolveA: (value: Response) => void = () => {};
  const pendingA = new Promise<Response>((resolve) => {
    resolveA = resolve;
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url.endsWith("/a/messages")) return pendingA;
      const data = url.endsWith("/leads")
        ? [
            { id: "a", name: "A" },
            { id: "b", name: "B" },
          ]
        : url.endsWith("/b/messages")
          ? [
              {
                id: "mb",
                status: "draft",
                payload: { text: "B private reply" },
              },
            ]
          : [];
      return new Response(JSON.stringify(data));
    }),
  );
  render(<OutreachWorkspace view="outreach" />);
  await screen.findByRole("option", { name: "A" });
  fireEvent.change(screen.getByLabelText("Lead"), { target: { value: "a" } });
  fireEvent.change(screen.getByLabelText("Lead"), { target: { value: "b" } });
  await screen.findByText("B private reply");
  resolveA(
    new Response(
      JSON.stringify([
        { id: "ma", status: "draft", payload: { text: "A private reply" } },
      ]),
    ),
  );
  await waitFor(() =>
    expect(screen.queryByText("A private reply")).not.toBeInTheDocument(),
  );
  expect(screen.getByText("B private reply")).toBeInTheDocument();
});

test("lead pages expose prospects beyond the first 100", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async (url: string) =>
        new Response(
          JSON.stringify(
            url.includes("offset=100")
              ? [{ id: "last", name: "Prospect 101" }]
              : Array.from({ length: 100 }, (_, i) => ({
                  id: String(i),
                  name: `Prospect ${i + 1}`,
                })),
          ),
        ),
    ),
  );
  render(<OutreachWorkspace view="leads" />);
  await screen.findByRole("option", { name: "Prospect 100" });
  fireEvent.click(screen.getByRole("button", { name: "Next leads" }));
  await screen.findByRole("option", { name: "Prospect 101" });
  expect(
    screen.queryByRole("option", { name: /^Prospect 1$/ }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Previous leads" })).toBeEnabled();
});

const calls: { path: string; body: Record<string, unknown> }[] = [];
beforeEach(() => {
  calls.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const path = new URL(url).pathname;
      if (init?.method === "POST")
        calls.push({ path, body: JSON.parse(String(init.body || "{}")) });
      const body = path.endsWith("/status")
        ? { entitled: false, monthly_thb: 2000 }
        : path.endsWith("/capabilities")
          ? { outreach_enabled: false, channels: [] }
          : init?.method === "POST"
            ? {
                id: "new-lead",
                email: "lead@example.com",
                sequence_paused: true,
              }
            : [];
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
});
test("lead import starts without consent or tenant override", async () => {
  render(<OutreachWorkspace view="leads" />);
  await screen.findByText(
    "No leads yet. Import a permissioned prospect to begin.",
  );
  fireEvent.change(screen.getByLabelText("Email"), {
    target: { value: "lead@example.com" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add lead" }));
  await waitFor(() => expect(calls).toHaveLength(1));
  expect(calls[0].body.email).toBe("lead@example.com");
  expect(calls[0].body).not.toHaveProperty("tenant_id");
  expect(calls[0].body).not.toHaveProperty("consent");
});
test("integrations show disabled state and never reveal saved secrets", async () => {
  render(<OutreachWorkspace view="integrations" />);
  await screen.findByText("Sending disabled by server configuration");
  expect(screen.getByLabelText("Access token")).toHaveAttribute(
    "type",
    "password",
  );
  expect(screen.getByText("THB 2,000 / month")).toBeInTheDocument();
});
test("network errors stay visible with retry control", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
  render(<OutreachWorkspace view="pipeline" />);
  expect(await screen.findByRole("alert")).toHaveTextContent("offline");
  expect(screen.getByRole("button", { name: "Refresh" })).toBeEnabled();
});
