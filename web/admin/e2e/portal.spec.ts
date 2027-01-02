import { type Page, expect, test } from "@playwright/test";

const AN = "an@example.com";
const PASSWORD = "a long password"; // tests/accounts_database.py
const NEW_PASSWORD = "correct horse battery staple";

const problems: string[] = [];

test.beforeEach(({ page }) => {
  problems.length = 0;
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (message) => {
    // Refused calls are part of these tests. A blocked style or script is not.
    if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) {
      problems.push(message.text());
    }
  });
});

test.afterEach(() => expect(problems).toEqual([]));

async function logIn(page: Page, email = AN, password = PASSWORD) {
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Log in" }).click();
}

async function open(page: Page, path = "/") {
  await page.goto(path);
  await logIn(page);
  await expect(page.getByRole("navigation")).toBeVisible();
}

/** Opens the account menu first. */
async function inAccountMenu(page: Page, name: string) {
  await page.getByRole("button", { name: "Account" }).click();
  await page.getByRole("button", { name }).click();
}

const dialog = (page: Page) => page.getByRole("dialog");
const row = (page: Page, text: string) => page.getByRole("row").filter({ hasText: text });

/** Creates a user and returns the setup token. */
async function newUser(page: Page, email: string, role: "user" | "admin" = "user") {
  await page.goto("/users");
  await page.getByRole("button", { name: "New user" }).click();
  await dialog(page).getByLabel("Email").fill(email);
  await dialog(page).getByLabel("Role").selectOption(role);
  await dialog(page).getByRole("button", { name: "Create user" }).click();
  const token = await dialog(page).getByLabel("Token").inputValue();
  await dialog(page).getByRole("button", { name: "Done" }).click();
  return token;
}

test("the life of an account, and its audit trail", async ({ page, browser }) => {
  const email = "binh@example.com";
  await open(page);
  const token = await newUser(page, email, "admin");

  const binh = await (await browser.newContext()).newPage();
  await binh.goto("/");
  await binh.getByRole("link", { name: "Set a password" }).click();
  await binh.getByLabel("token").fill(token);
  await binh.getByLabel("New password").fill("too short");
  await binh.getByRole("button", { name: "Set password" }).click();
  await expect(binh.getByText("At least 15 characters")).toBeVisible();
  await binh.getByLabel("New password").fill(NEW_PASSWORD);
  await binh.getByRole("button", { name: "Set password" }).click();
  await expect(binh.getByText("Your password is set")).toBeVisible();
  await logIn(binh, email, NEW_PASSWORD);
  await expect(binh.getByRole("heading", { name: "Users" })).toBeVisible();

  await page.reload();
  await page.getByRole("link", { name: email }).click();
  await expect(row(page, "Portal")).toContainText("Active");
  await page.getByRole("button", { name: "Disable" }).click();
  await expect(dialog(page)).toContainText("This ends 1 active session.");
  await dialog(page).getByRole("button", { name: "Disable" }).click();
  await expect(dialog(page)).toBeHidden();
  await expect(page.getByRole("status")).toContainText("User disabled");
  await expect(row(page, "Portal")).toContainText("Disabled");
  await expect(row(page, "Portal")).toContainText("Chrome on ");

  // Bình's very next click ends on the login page, and the password doesn't help.
  await binh.getByRole("link", { name: "Audit log" }).click();
  await logIn(binh, email, NEW_PASSWORD);
  await expect(binh.getByRole("alert")).toContainText("Invalid email or password");
  await expect(binh.getByRole("alert")).toContainText("Request ID:");

  await page.getByRole("link", { name: "Audit log" }).click();
  await expect(row(page, "User created")).toContainText(email);
  await row(page, "User disabled").getByRole("button", { name: "Details" }).click();
  await expect(page.getByRole("definition").first()).toHaveText("yes → no");
  await page.getByLabel("Action").selectOption("USER_CREATED");
  await expect(row(page, "User disabled")).toBeHidden();
});

test("an open page survives a reload, and a link opens after the login", async ({ page }) => {
  await open(page, "/audit-log?action=USER_CREATED");
  await expect(page.getByLabel("Action")).toHaveValue("USER_CREATED");
  await page.reload();
  await expect(page.getByLabel("Action")).toHaveValue("USER_CREATED");
});

test("two tabs that refresh together stay logged in", async ({ page, context }) => {
  await open(page);
  const other = await context.newPage();
  await other.goto("/usage");

  for (let round = 0; round < 5; round += 1) {
    await Promise.all([page.reload(), other.reload()]);
    await expect(page.getByRole("heading", { name: "Users" })).toBeVisible();
    await expect(other.getByRole("heading", { name: "Usage" })).toBeVisible();
  }

  // Reloaded in the middle of a refresh, again and again.
  for (let round = 0; round < 5; round += 1) {
    const refreshing = page.waitForRequest((request) => request.url().endsWith("/refresh"));
    await page.reload({ waitUntil: "commit" });
    await refreshing;
  }
  await expect(page.getByRole("heading", { name: "Users" })).toBeVisible();

  // Logging out in one tab ends the other at its next call.
  await inAccountMenu(page, "Log out");
  await expect(page.getByRole("button", { name: "Log in" })).toBeVisible();
  await other.getByRole("link", { name: "Users" }).click();
  await expect(other.getByRole("button", { name: "Log in" })).toBeVisible();
});

test("editing a user", async ({ page }) => {
  await open(page);
  await newUser(page, "chi@example.com");
  await page.getByRole("link", { name: "chi@example.com" }).click();

  await page.getByLabel("Full name").fill("Lê Chi");
  await page.getByRole("button", { name: "Save" }).click();
  await expect(row(page, "User updated")).toBeVisible();

  await page.getByLabel("Email").fill(AN);
  await page.getByRole("button", { name: "Save" }).click();
  await dialog(page).getByRole("button", { name: "Change email" }).click();
  await expect(dialog(page)).toBeHidden();
  await expect(page.getByLabel("Email")).toHaveAttribute("aria-invalid", "true");

  await page.getByRole("button", { name: "Make an admin" }).click();
  await dialog(page).getByRole("button", { name: "Make an admin" }).click();
  await expect(page.getByRole("button", { name: "Make a normal user" })).toBeVisible();

  await page.getByRole("button", { name: "New token" }).click();
  await dialog(page).getByRole("button", { name: "Make a token" }).click();
  await expect(dialog(page)).toContainText("won't be shown again");
  await page.keyboard.press("Escape"); // too easy to press: the token would be gone
  await dialog(page).getByRole("button", { name: "Done" }).click();
});

test("finding users", async ({ page }) => {
  await open(page);
  await newUser(page, "dung@example.com");
  await page.getByLabel("Email or name").fill("DUNG");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(row(page, AN)).toBeHidden();
  await expect(row(page, "dung@example.com")).toContainText("No password yet");
  await page.getByLabel("Role").selectOption("admin");
  await expect(page.getByText("No users match.")).toBeVisible();
  await page.goBack();
  await expect(row(page, "dung@example.com")).toBeVisible();

  await page.getByRole("button", { name: "Clear filters" }).click();
  await expect(row(page, AN)).toBeVisible();
  await expect(page.getByLabel("Email or name")).toHaveValue("");
  await expect(page.getByRole("button", { name: "Clear filters" })).toBeHidden();

  await page.getByRole("link", { name: "dung@example.com" }).click();
  await expect(page).toHaveTitle("dung@example.com · Admin portal");
  await expect(page.getByRole("main")).toBeFocused();
  await page.getByRole("link", { name: "All users" }).click();
  await expect(page).toHaveTitle("Users · Admin portal");
});

test("no page is wider than a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await open(page, "/audit-log");
  const tooWide = ({ scrollWidth, clientWidth }: Element) => scrollWidth > clientWidth;
  const fits = async () => expect(await page.locator("html").evaluate(tooWide)).toBe(false);

  await expect(page.getByLabel("Action")).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "Usage" }).click();
  await expect(page.getByRole("figure")).toBeVisible();
  await fits();
  await page.getByRole("link", { name: "Users" }).click();
  await expect(row(page, AN)).toBeVisible();
  await fits();
  await page.getByRole("link", { name: AN }).click();
  await expect(page.getByRole("table", { name: "Sessions" })).toBeVisible();
  await fits();
});

test("the last admin can't lock themselves out", async ({ page }) => {
  await open(page);
  await page.goto("/users?role=admin&is_active=true");
  await expect(row(page, AN)).toBeVisible();

  // "editing a user" made Chi an admin.
  if (await row(page, "chi@example.com").isVisible()) {
    await page.getByRole("link", { name: "chi@example.com" }).click();
    await page.getByRole("button", { name: "Make a normal user" }).click();
    await dialog(page).getByRole("button", { name: "Make a normal user" }).click();
    await expect(page.getByRole("button", { name: "Make an admin" })).toBeVisible();
    await page.goto("/users?role=admin&is_active=true");
  }

  await page.getByRole("link", { name: AN }).click();
  await page.getByRole("button", { name: "Disable" }).click();
  await expect(dialog(page)).toContainText("This is you: you will be logged out.");
  await dialog(page).getByRole("button", { name: "Disable" }).click();
  await expect(dialog(page).getByRole("alert")).toContainText("Request ID:");
  await dialog(page).getByRole("button", { name: "Cancel" }).click();
});

test("usage", async ({ page }) => {
  await open(page, "/usage");
  const chart = page.getByRole("figure", { name: "Chats per day" });

  await expect(page.getByRole("definition").first()).toHaveText("3");
  await chart.getByRole("button").last().hover();
  await expect(chart).toContainText("2");
  await page.getByLabel("Shown in the chart").selectOption("input_tokens");
  await expect(page.getByRole("figure", { name: "Input tokens per day" })).toBeVisible();

  await page.getByLabel("User").fill(AN);
  await expect(page.getByRole("button", { name: "Show everyone" })).toBeVisible();
  await page.getByText("Show as a table").click();
  await expect(page.getByRole("row")).toHaveCount(31);

  await expect(page.getByRole("button", { name: "30 days" })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "7 days" }).click();
  await expect(page.getByRole("row")).toHaveCount(8);
});

test("changing your own password", async ({ page }) => {
  await open(page);

  const change = async (current: string, next: string) => {
    await inAccountMenu(page, "Change password");
    await dialog(page).getByLabel("Current password").fill(current);
    await dialog(page).getByLabel("New password").fill(next);
    await dialog(page).getByRole("button", { name: "Change password" }).click();
  };

  await change("wrong", NEW_PASSWORD);
  await expect(dialog(page)).toContainText("The current password is wrong");
  await dialog(page).getByRole("button", { name: "Cancel" }).click();

  await change(PASSWORD, NEW_PASSWORD);
  await expect(dialog(page)).toContainText("Password changed");
  await dialog(page).getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("button", { name: "Account" })).toBeFocused();
  await change(NEW_PASSWORD, PASSWORD);
  await expect(dialog(page)).toContainText("Password changed");
});
