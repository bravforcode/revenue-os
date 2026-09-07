import { expect, test } from "@playwright/test";

test("permissioned merchant workflow and real navigation routes", async ({
  page,
}) => {
  const lead = {
    id: "lead-1",
    name: "Mali",
    company: "Mali Studio",
    email: "mali@example.com",
    score: 50,
    status: "new",
    sequence_paused: true,
  };
  let added = false,
    approved = false;
  await page.route("**/api/auto-post/**", async (route) => {
    const path = new URL(route.request().url()).pathname.replace(
      "/api/auto-post",
      "",
    );
    const method = route.request().method();
    let body: unknown = [];
    if (path === "/leads" && method === "POST") {
      added = true;
      body = lead;
      expect(route.request().postDataJSON()).not.toHaveProperty("tenant_id");
    } else if (path === "/leads") body = added ? [lead] : [];
    else if (path.endsWith("/contacts"))
      body = [
        {
          id: "contact-1",
          channel: "email",
          address: lead.email,
          consent: true,
        },
      ];
    else if (path === "/connections")
      body = [
        {
          id: "connection-1",
          provider: "email",
          account_id: "sender@example.com",
          enabled: false,
        },
      ];
    else if (path.endsWith("/approve")) {
      approved = true;
      body = {};
    } else if (path.endsWith("/messages"))
      body = [
        {
          id: "message-1",
          direction: "out",
          status: approved ? "queued" : "pending_approval",
          payload: { text: "Hello Mali. Reply STOP to opt out." },
        },
      ];
    await route.fulfill({ json: body });
  });
  await page.goto("/dashboard/leads");
  await page.getByLabel("Email", { exact: true }).fill(lead.email);
  await page.getByRole("button", { name: "Add lead", exact: true }).click();
  await expect(
    page.getByRole("cell").filter({ hasText: "Mali Studio" }),
  ).toBeVisible();
  await page.getByRole("link", { name: "Outreach", exact: true }).click();
  await page.getByLabel("Lead", { exact: true }).selectOption("lead-1");
  await expect(
    page.getByText("Hello Mali. Reply STOP to opt out."),
  ).toBeVisible();
  await page.getByRole("button", { name: "Approve message" }).click();
  await expect(page.getByText("queued", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Orders", exact: true }),
  ).toHaveAttribute("href", "/orders");
  await page.screenshot({
    path: test.info().outputPath("outreach-desktop.png"),
    fullPage: true,
  });
});

test("mobile integrations stay default-off and hide credentials", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route("**/api/auto-post/**", (route) => {
    const url = route.request().url();
    return route.fulfill({
      json: url.endsWith("/capabilities")
        ? { outreach_enabled: false, channels: [] }
        : url.endsWith("/status")
          ? { entitled: false, monthly_thb: 2000 }
          : [],
    });
  });
  await page.goto("/dashboard/integrations");
  await expect(
    page.getByText("Sending disabled by server configuration"),
  ).toBeVisible();
  await expect(page.getByLabel("Access token")).toHaveAttribute(
    "type",
    "password",
  );
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
  await page.screenshot({
    path: test.info().outputPath("integrations-mobile.png"),
    fullPage: true,
  });
});
