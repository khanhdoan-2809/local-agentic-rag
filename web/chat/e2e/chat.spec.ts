import { type Page, expect, test } from "@playwright/test";

const AN = "an@example.com";
const BINH = "binh@example.com";
const CHI = "chi@example.com"; // an admin
const PASSWORD = "a long password"; // tests/accounts_database.py
const NEW_PASSWORD = "correct horse battery staple";
const QUESTION = "Tỷ lệ cho vay tối đa là bao nhiêu?";

const problems: string[] = [];
const elsewhere: string[] = [];

test.beforeEach(({ page, baseURL }) => {
  problems.length = 0;
  elsewhere.length = 0;
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("request", (request) => {
    if (!request.url().startsWith(baseURL!)) elsewhere.push(request.url());
  });
  page.on("console", (message) => {
    // Refused calls are part of these tests. A blocked style or script is not.
    if (message.type() === "error" && !message.text().startsWith("Failed to load resource")) {
      problems.push(message.text());
    }
  });
});

test.afterEach(() => {
  expect(problems).toEqual([]);
  expect(elsewhere).toEqual([]);
});

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const dialog = (page: Page) => page.getByRole("dialog");
const turns = (page: Page) =>
  page.getByRole("list", { name: "Cuộc trò chuyện" }).locator(":scope > li");

const oldChats = (page: Page) =>
  page.getByRole("navigation", { name: "Cuộc trò chuyện gần đây" }).getByRole("listitem");

const oldChat = (page: Page, question: string) =>
  oldChats(page).filter({ hasText: question }).getByRole("button").first();

const deleteButton = (page: Page, question: string) =>
  button(page, `Xóa cuộc trò chuyện: ${question}`);

async function logIn(page: Page, email = AN, password = PASSWORD) {
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Mật khẩu", { exact: true }).fill(password);
  await button(page, "Đăng nhập").click();
}

async function open(page: Page, email = AN) {
  await page.goto("/");
  await logIn(page, email);
  await expect(page.getByRole("heading", { name: "Hỏi đáp về khoản vay" })).toBeVisible();
}

async function ask(page: Page, question = QUESTION) {
  await page.getByLabel("Câu hỏi", { exact: true }).fill(question);
  await page.keyboard.press("Enter");
}

test("nobody can chat before logging in", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByLabel("Câu hỏi", { exact: true })).toBeHidden();

  await button(page, "Đăng nhập").click();
  await expect(page.getByText("Hãy nhập email.")).toBeVisible();
  await expect(page.getByText("Hãy nhập mật khẩu.")).toBeVisible();

  await page.getByLabel("Mật khẩu", { exact: true }).fill("secret");
  await button(page, "Hiện mật khẩu").click();
  await expect(page.getByLabel("Mật khẩu", { exact: true })).toHaveAttribute("type", "text");

  await logIn(page, AN, "wrong");
  await expect(page.getByRole("alert")).toContainText("Email hoặc mật khẩu không đúng.");
  await expect(page.getByRole("alert")).toContainText("Mã yêu cầu:");
  await expect(page.getByText("Phiên đăng nhập đã kết thúc")).toBeHidden();
});

test("a new user sets a password with the code from an admin", async ({ page }) => {
  await page.goto("/");
  await page.getByText("Bạn có mã đặt mật khẩu?").click();

  const send = async (code: string, password: string) => {
    await page.getByLabel("Mã từ quản trị viên").fill(code);
    await page.getByLabel("Mật khẩu mới").fill(password);
    await button(page, "Đặt mật khẩu").click();
  };

  await send("a-one-time-code-from-an-admin", "too short");
  await expect(page.getByText("Mật khẩu cần ít nhất 15 ký tự.")).toBeVisible();
  await send("a-one-time-code-from-an-admin", "dung@example.com");
  await expect(page.getByText("Mật khẩu mới không hợp lệ.")).toBeVisible();
  await send("not-the-code", NEW_PASSWORD);
  await expect(page.getByText("Mã không đúng, đã được dùng hoặc đã hết hạn.")).toBeVisible();
  await send(" a-one-time-code-from-an-admin ", NEW_PASSWORD);
  await expect(page.getByText("Đã đặt mật khẩu. Hãy đăng nhập.")).toBeVisible();

  await logIn(page, "dung@example.com", NEW_PASSWORD);
  await expect(page.getByLabel("Câu hỏi", { exact: true })).toBeVisible();
});

test("an answer with its source, and a second question", async ({ page }) => {
  await open(page);
  await expect(page.getByText("API đang hoạt động")).toBeVisible();
  await expect(page.getByText("mô hình test-model")).toBeVisible();
  await expect(page.getByText(AN)).toBeVisible();

  const sessions: string[] = [];
  page.on("response", async (response) => {
    if (response.url().endsWith("/api/v1/chat")) sessions.push((await response.json()).session_id);
  });

  await ask(page);
  const first = turns(page).first();
  await expect(first).toContainText(QUESTION);
  await expect(first).toContainText("Tỷ lệ cho vay tối đa là 80% [1].");
  await expect(first).toContainText("Câu trả lời mới");
  await expect(first).toContainText("Mã yêu cầu:");
  await expect(first.getByRole("cell", { name: "Nhà ở" })).toBeVisible();

  const source = first.getByRole("listitem").filter({ hasText: "chinh_sach.md" });
  await expect(source).toBeVisible();
  await first.getByRole("button", { name: "[1]" }).click();
  await expect(source).toBeFocused();
  await expect(source).toContainText("điểm");

  await first.getByText("Các bước xử lý").click();
  await expect(first.getByText("Tìm kiếm tài liệu")).toBeVisible();

  await page.context().grantPermissions(["clipboard-read", "clipboard-write"]);
  await button(page, "Sao chép").click();
  await expect(button(page, "Đã sao chép")).toBeVisible();
  const copied = await page.evaluate(() => navigator.clipboard.readText());
  expect(copied).toContain("Tỷ lệ cho vay tối đa là **80%** [1].");
  expect(copied).toContain("[1] chinh_sach.md");

  await ask(page, "Còn nhà ở thì sao?");
  await expect(turns(page).nth(1)).toContainText("80% [1]");

  await button(page, "Cuộc trò chuyện mới").click();
  await expect(turns(page)).toHaveCount(0);
  await ask(page);
  await expect(turns(page)).toContainText("80% [1]");

  const [one, two, three] = sessions;
  expect(one).toBeTruthy();
  expect(two).toBe(one);
  expect(three).not.toBe(one);
});

test("the first page offers questions, or says that there are no documents", async ({ page }) => {
  await open(page);
  const examples = page.getByRole("list", { name: "Câu hỏi ví dụ" }).getByRole("button");
  const question = await examples.first().innerText();
  await examples.first().click();
  await expect(turns(page)).toContainText(question);
  await expect(examples).toHaveCount(0);

  await page.route("**/api/v1/status", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), indexed_chunks: 0 } });
  });
  await page.reload();
  await expect(page.getByText("Hãy nhờ quản trị viên nạp tài liệu.")).toBeVisible();
  await expect(examples).toHaveCount(0);
});

test("a long conversation has a way down", async ({ page }) => {
  await page.setViewportSize({ width: 1000, height: 400 });
  await open(page);
  await ask(page);
  await expect(turns(page)).toContainText("80% [1]");
  await ask(page, "Còn nhà ở thì sao?");
  await expect(turns(page).last()).toContainText("80% [1]");

  await page.evaluate(() => window.scrollTo(0, 0));
  await button(page, "Xuống cuối").click();
  await expect(button(page, "Xuống cuối")).toBeHidden();
  await expect(turns(page).last().getByText("Các bước xử lý")).toBeInViewport();
});

test("the composer: Shift+Enter is a new line, and one question at a time", async ({ page }) => {
  await open(page);
  const composer = page.getByLabel("Câu hỏi", { exact: true });
  await expect(button(page, "Gửi")).toBeDisabled();

  await composer.fill("Câu hỏi chậm:");
  await composer.press("Shift+Enter");
  await composer.pressSequentially("tỷ lệ cho vay?");
  await composer.press("Enter");

  await expect(composer).toHaveValue("");
  await expect(turns(page).getByText("Đang tìm kiếm và suy nghĩ…")).toBeVisible();
  await composer.fill("Câu tiếp theo");
  await composer.press("Enter");
  await expect(turns(page)).toHaveCount(1);
  await expect(composer).toHaveValue("Câu tiếp theo");

  await expect(turns(page)).toContainText("80% [1]");
  await button(page, "Gửi").click();
  await expect(turns(page)).toHaveCount(2);
});

test("an answer can't run code, load pictures or link to other sites", async ({ page }) => {
  await open(page);
  await ask(page, "Cho xem ảnh về tỷ lệ cho vay");
  const answer = turns(page).first();

  await expect(answer).toContainText("Xem trang này [1].");
  await expect(answer.locator("a, img, script")).toHaveCount(0);
  expect(await page.evaluate(() => "hacked" in window)).toBe(false);
});

test("a failed question can be asked again", async ({ page }) => {
  await open(page);
  await ask(page, "Câu hỏi lỗi về tỷ lệ cho vay");
  await expect(page.getByRole("alert")).toContainText("Trợ lý gặp lỗi khi trả lời.");
  await expect(page.getByRole("alert")).toContainText("Mã yêu cầu:");

  await page.route("**/api/v1/chat", (route) => route.abort());
  await button(page, "Hỏi lại").click();
  await expect(page.getByRole("alert")).toContainText("Không kết nối được máy chủ.");

  await page.unroute("**/api/v1/chat");
  await ask(page);
  await expect(turns(page).last()).toContainText("80% [1]");
});

test("a question from the assistant says that it waits", async ({ page }) => {
  await open(page);
  await page.route("**/api/v1/chat", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), awaiting_reply: true } });
  });
  await ask(page);
  await expect(turns(page)).toContainText("tin nhắn tiếp theo là câu trả lời cho câu hỏi này");
});

test("a reload keeps the login, and logging out ends it", async ({ page }) => {
  await open(page);
  await ask(page);
  await expect(turns(page)).toContainText("80% [1]");

  const [cookie] = await page.context().cookies("http://localhost:4174/api/v1/auth/browser");
  expect(cookie).toMatchObject({ name: "chat_refresh_token", httpOnly: true, sameSite: "Strict" });

  await page.reload();
  await expect(page.getByLabel("Câu hỏi", { exact: true })).toBeVisible();

  await button(page, "Đăng xuất").click();
  await expect(button(page, "Đăng nhập")).toBeVisible();
  await expect(page.getByText("Phiên đăng nhập đã kết thúc")).toBeHidden();
  await page.reload();
  await expect(button(page, "Đăng nhập")).toBeVisible();
});

test("an old conversation can be read again and continued", async ({ page }) => {
  await open(page, CHI);
  await expect(page.getByRole("navigation")).toBeHidden(); // none yet
  await ask(page, "Tỷ lệ cho vay khi mua nhà?");
  await expect(oldChat(page, "Tỷ lệ cho vay khi mua nhà?")).toHaveAttribute("aria-current", "true");
  await ask(page, "Còn xe thì sao?");
  await expect(oldChat(page, "Còn xe thì sao?")).toHaveAttribute("title", /vừa xong/);
  await expect(page.getByRole("navigation").getByRole("heading")).toHaveText("Hôm nay");

  await page.reload();
  await expect(turns(page)).toHaveCount(0);
  await oldChat(page, "Còn xe thì sao?").click();
  await expect(turns(page)).toHaveCount(2);
  await expect(turns(page).first()).toContainText("Tỷ lệ cho vay khi mua nhà?");
  await expect(turns(page).first()).toContainText("80% [1]");
  await expect(turns(page).first()).not.toContainText("Mã yêu cầu");
  await turns(page).first().getByRole("button", { name: "[1]" }).click();
  await expect(
    turns(page).first().getByRole("listitem").filter({ hasText: "chinh_sach.md" }),
  ).toBeFocused();

  // It goes on as the same conversation, so the list still has one.
  await ask(page, "Và đất nền?");
  await expect(turns(page)).toHaveCount(3);
  await expect(oldChat(page, "Và đất nền?")).toBeVisible();
  await expect(oldChats(page)).toHaveCount(1);

  // A question left alone still gets its answer: in the list.
  await button(page, "Cuộc trò chuyện mới").click();
  await ask(page, "Câu hỏi chậm về tỷ lệ?");
  await oldChat(page, "Và đất nền?").click();
  await expect(turns(page)).toHaveCount(3);
  await oldChat(page, "Câu hỏi chậm về tỷ lệ?").click();
  await expect(turns(page)).toHaveCount(1);
  await expect(turns(page)).toContainText("80% [1]");

  await page.route("**/api/v1/conversations/*", (route) =>
    route.fulfill({ status: 404, json: { code: "conversation_not_found" } }),
  );
  await oldChat(page, "Và đất nền?").click();
  await expect(page.getByRole("alert")).toContainText("Cuộc trò chuyện này không còn nữa.");
  await expect(turns(page)).toContainText("Câu hỏi chậm về tỷ lệ?");

  await button(page, "Đăng xuất").click();
  await logIn(page, AN);
  await expect(page.getByLabel("Câu hỏi", { exact: true })).toBeVisible();
  await ask(page);
  await expect(oldChat(page, QUESTION).first()).toBeVisible();
  await expect(oldChat(page, "Và đất nền?")).toBeHidden();
});

test("a conversation can be deleted, after a confirmation", async ({ page }) => {
  await open(page, CHI);
  await ask(page, "Xóa câu này?");
  await expect(oldChat(page, "Xóa câu này?")).toBeVisible();
  await button(page, "Cuộc trò chuyện mới").click();
  await ask(page, "Giữ câu này?");
  await expect(oldChat(page, "Giữ câu này?")).toBeVisible();

  const confirmation = page.getByRole("dialog", { name: "Xóa cuộc trò chuyện?" });
  await deleteButton(page, "Xóa câu này?").click();
  await expect(confirmation).toContainText("“Xóa câu này?” sẽ bị xóa vĩnh viễn");
  await confirmation.getByRole("button", { name: "Hủy" }).click();
  await expect(confirmation).toBeHidden();
  await expect(oldChat(page, "Xóa câu này?")).toBeVisible();

  await page.route("**/api/v1/conversations/*", (route) =>
    route.fulfill({
      status: 503,
      headers: { "Retry-After": "10" },
      json: { code: "history_unavailable" },
    }),
  );
  await deleteButton(page, "Xóa câu này?").click();
  await confirmation.getByRole("button", { name: "Xóa" }).click();
  await expect(confirmation.getByRole("alert")).toContainText("thử lại sau 10 giây");
  await page.unroute("**/api/v1/conversations/*");

  // Not the open one: the page stays as it is.
  await confirmation.getByRole("button", { name: "Xóa" }).click();
  await expect(confirmation).toBeHidden();
  await expect(oldChat(page, "Xóa câu này?")).toBeHidden();
  await expect(turns(page)).toContainText("Giữ câu này?");

  await deleteButton(page, "Giữ câu này?").click();
  await confirmation.getByRole("button", { name: "Xóa" }).click();
  await expect(confirmation).toBeHidden();
  await expect(oldChat(page, "Giữ câu này?")).toBeHidden();
  await expect(turns(page)).toHaveCount(0);

  await page.reload();
  await expect(page.getByLabel("Câu hỏi", { exact: true })).toBeVisible();
  await expect(oldChat(page, "Giữ câu này?")).toBeHidden();
});

test("changing the password ends the other logins, and their question waits", async ({
  page,
  browser,
}) => {
  await open(page, BINH);
  await ask(page);
  await expect(turns(page).first()).toContainText("80% [1]");

  const other = await (await browser.newContext()).newPage();
  await open(other, BINH);

  const change = async (current: string, next: string) => {
    await button(other, "Đổi mật khẩu").first().click();
    await dialog(other).getByLabel("Mật khẩu hiện tại").fill(current);
    await dialog(other).getByLabel("Mật khẩu mới").fill(next);
    await button(other, "Đổi mật khẩu").last().click();
  };

  await change("wrong", NEW_PASSWORD);
  await expect(dialog(other)).toContainText("Mật khẩu hiện tại không đúng.");
  await dialog(other).getByLabel("Mật khẩu hiện tại").fill(PASSWORD);
  await button(other, "Đổi mật khẩu").last().click();
  await expect(dialog(other)).toContainText("Các thiết bị khác đã bị đăng xuất.");
  await button(other, "Xong").click();

  // The same person logs in again: the question gets its answer.
  await ask(page, "Còn nhà ở thì sao?");
  await expect(page.getByText("Phiên đăng nhập đã kết thúc.")).toBeVisible();
  await logIn(page, BINH, NEW_PASSWORD);
  await expect(turns(page)).toHaveCount(2);
  await expect(turns(page).last()).toContainText("80% [1]");

  // Someone else sees nothing of it.
  await change(NEW_PASSWORD, PASSWORD);
  await expect(dialog(other)).toContainText("Các thiết bị khác đã bị đăng xuất.");
  await ask(page, "Lương của tôi là 10 triệu");
  await expect(page.getByText("Phiên đăng nhập đã kết thúc.")).toBeVisible();
  await logIn(page, AN);
  await expect(page.getByLabel("Câu hỏi", { exact: true })).toBeVisible();
  await expect(turns(page)).toHaveCount(0);
});

test("users can't ingest, and the page asks their role once", async ({ page }) => {
  const paths: string[] = [];
  page.on("request", (request) => paths.push(new URL(request.url()).pathname));
  await open(page);
  await expect(button(page, "Đổi mật khẩu")).toBeVisible();
  await ask(page);
  await expect(turns(page)).toContainText("80% [1]");

  await expect(button(page, "Nạp tài liệu")).toBeHidden();
  expect(paths).not.toContain("/api/v1/failed-jobs");
  expect(paths.filter((path) => path === "/api/v1/users/me")).toHaveLength(1);
});

test("admins ingest the documents and retry the jobs that failed", async ({ page }) => {
  await open(page, CHI);
  await expect(button(page, "Đổi mật khẩu")).toBeHidden(); // they do it in the portal

  await page.getByText("Lần nạp bị lỗi (2)").click();
  const job = (path: string) => page.getByRole("listitem").filter({ hasText: path });
  await expect(job("gone.md")).toContainText("vừa xong · Ingest failed");

  await job("lai_suat.md").getByRole("button", { name: "Thử lại" }).click();
  await expect(page.getByText("1 tệp, 1 đoạn (tổng cộng 2)")).toBeVisible();
  await expect(page.getByText("Đã lập chỉ mục 2 đoạn")).toBeVisible();
  await expect(page.getByText("Lần nạp bị lỗi (1)")).toBeVisible();

  await job("gone.md").getByRole("button", { name: "Thử lại" }).click();
  await expect(page.getByRole("alert")).toContainText("Document path was not found");
  await expect(page.getByText("1 tệp, 1 đoạn")).toBeHidden();

  await button(page, "Nạp tài liệu").click();
  await expect(page.getByText("0 tệp, 0 đoạn (tổng cộng 2)")).toBeVisible(); // nothing changed

  // A poll that fails says nothing about the job.
  await page.route("**/api/v1/jobs/*", (route) => route.abort());
  await button(page, "Nạp tài liệu").click();
  await expect(page.getByRole("alert")).toContainText("Không kết nối được máy chủ.");
  await expect(page.getByText("tệp")).toBeHidden();
  await page.unroute("**/api/v1/jobs/*");
  await expect(page.getByText("0 tệp, 0 đoạn (tổng cộng 2)")).toBeVisible();
});

test("on a phone, the menu opens over the chat", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await open(page);
  const menu = page.getByRole("complementary", { name: "Thanh bên" });
  await expect(menu).toBeHidden();
  await button(page, "Menu").click();
  await expect(menu.getByRole("button", { name: "Cuộc trò chuyện mới" })).toBeVisible();
  await button(page, "Đóng menu").click();
  await expect(menu).toBeHidden();
  await button(page, "Menu").click();
  await page.keyboard.press("Escape");
  await expect(menu).toBeHidden();

  await ask(page);
  await expect(turns(page)).toContainText("80% [1]");
  const tooWide = ({ scrollWidth, clientWidth }: Element) => scrollWidth > clientWidth;
  expect(await page.locator("html").evaluate(tooWide)).toBe(false);

  await button(page, "Menu").click();
  await oldChat(page, QUESTION).first().click();
  await expect(menu).toBeHidden();
  await button(page, "Cuộc trò chuyện mới").click(); // also in the bar at the top
  await expect(turns(page)).toHaveCount(0);
});
