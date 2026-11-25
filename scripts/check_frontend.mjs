// RepairFlow · перевірка фронтенду в headless Chrome (без залежностей, Node ≥ 22).
//
//   node scripts/check_frontend.mjs [--shots <тека>]
//
// Потрібен запущений стек і AUTH_DEV_LOGIN_ENABLED=true: сесія диспетчера
// береться через /dev/login зсередини мережі Docker (шлюз його не пропускає)
// і передається браузеру як справжня cookie refresh-токена.
import { spawn, execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.env.RF_BASE || "http://localhost:8080";
// Перший диспетчер — той самий, що в .env (AUTH_BOOTSTRAP_DISPATCHER_EMAIL).
function envValue(name) {
  try {
    const m = readFileSync(new URL("../.env", import.meta.url), "utf8").match(new RegExp(`^${name}=(.*)$`, "m"));
    return m ? m[1].trim() : "";
  } catch {
    return "";
  }
}
const DISPATCHER = process.env.RF_DISPATCHER || envValue("AUTH_BOOTSTRAP_DISPATCHER_EMAIL") || "dispatcher@example.com";
const shotsIdx = process.argv.indexOf("--shots");
const SHOTS = shotsIdx > 0 ? process.argv[shotsIdx + 1] : null;
const CHROME = process.env.CHROME || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = Number(process.env.RF_CHROME_PORT || 9341);

const failures = [];
const check = (name, ok, detail = "") => {
  console.log(`${ok ? "OK  " : "FAIL"} ${name}${detail ? " — " + detail : ""}`);
  if (!ok) failures.push(name);
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function devCookieValue(email) {
  try {
    execFileSync("docker", ["exec", "rf-frontend", "true"]);
  } catch {
    throw new Error("контейнер rf-frontend не запущено");
  }
  const res = (() => {
    try {
      return execFileSync("docker", [
        "exec", "rf-frontend", "sh", "-c",
        `wget -S -qO- --header 'content-type: application/json' --post-data '${JSON.stringify({ email })}' http://auth:8000/dev/login 2>&1 >/dev/null`,
      ], { encoding: "utf8" });
    } catch (e) {
      return String(e.stdout || "");
    }
  })();
  const m = res.match(/rf_refresh=([^;\s]+)/);
  if (!m) throw new Error("не вдалося отримати сесію через /dev/login (AUTH_DEV_LOGIN_ENABLED=true?)");
  return m[1];
}

// Прибирання тестового користувача (лише @example.com) — так само зсередини мережі.
function devDeleteUser(email) {
  let out;
  try {
    out = execFileSync("docker", [
      "exec", "rf-frontend", "sh", "-c",
      `wget -S -qO- --header 'content-type: application/json' --post-data '${JSON.stringify({ email })}' http://auth:8000/dev/delete-user 2>&1 >/dev/null`,
    ], { encoding: "utf8" });
  } catch (e) {
    out = String(e.stdout || "");
  }
  return / 204 /.test(out);
}

const profile = join(tmpdir(), "rf-check-" + Date.now());
const chrome = spawn(CHROME, ["--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`,
  "--disable-gpu", "--no-first-run", "--lang=uk-UA", "about:blank"], { stdio: "ignore" });

async function pageTarget() {
  for (let i = 0; i < 50; i++) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json();
      const page = list.find((t) => t.type === "page");
      if (page) return page.webSocketDebuggerUrl;
    } catch {}
    await sleep(200);
  }
  throw new Error("Chrome DevTools недоступні");
}

// Додаткова вкладка з власним з'єднанням DevTools (cookie спільні з основною).
// Запити /api/auth/refresh вкладок затримуються й відпускаються парою:
// так дві вкладки гарантовано надсилають ту саму cookie одночасно, якщо
// клієнт не впорядковує оновлення між вкладками.
const heldRefresh = [];
function holdRefresh(release) {
  heldRefresh.push(release);
  if (heldRefresh.length === 2) heldRefresh.splice(0).forEach((go) => go());
  else setTimeout(() => heldRefresh.splice(0).forEach((go) => go()), 1000);
}

async function openTab() {
  const target = await (await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, { method: "PUT" })).json();
  const sock = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => sock.addEventListener("open", r, { once: true }));
  let n = 0;
  const waiting = new Map();
  const visited = [];
  const call = (method, params = {}) => new Promise((res, rej) => {
    const id = ++n;
    waiting.set(id, (m) => (m.error ? rej(new Error(method + ": " + JSON.stringify(m.error))) : res(m.result)));
    sock.send(JSON.stringify({ id, method, params }));
  });
  sock.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && waiting.has(m.id)) { waiting.get(m.id)(m); waiting.delete(m.id); return; }
    if (m.method === "Page.frameNavigated" && !m.params.frame.parentId) visited.push(new URL(m.params.frame.url).pathname);
    if (m.method === "Fetch.requestPaused") {
      holdRefresh(() => call("Fetch.continueRequest", { requestId: m.params.requestId }).catch(() => {}));
    }
  });
  return {
    call,
    visited,
    path: async () => (await call("Runtime.evaluate", { expression: "location.pathname", returnByValue: true })).result.value,
    close: async () => {
      sock.close();
      await fetch(`http://127.0.0.1:${PORT}/json/close/${target.id}`);
    },
  };
}

const ws = new WebSocket(await pageTarget());
await new Promise((r) => ws.addEventListener("open", r, { once: true }));
let seq = 0;
const pending = new Map();
const consoleErrors = [];
let onPaused = null;
// Переходи основної вкладки й діалоги confirm(): відповідь — dialogAnswer.
const mainVisits = [];
const dialogs = [];
let dialogAnswer = true;
ws.addEventListener("message", (ev) => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); return; }
  if (m.method === "Fetch.requestPaused" && onPaused) onPaused(m.params);
  if (m.method === "Page.frameNavigated" && !m.params.frame.parentId) mainVisits.push(new URL(m.params.frame.url).pathname);
  if (m.method === "Page.javascriptDialogOpening") {
    dialogs.push(m.params.message);
    send("Page.handleJavaScriptDialog", { accept: dialogAnswer }).catch(() => {});
  }
  if (m.method === "Runtime.exceptionThrown") consoleErrors.push({ text: m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text, url: m.params.exceptionDetails.url || "" });
  if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error") consoleErrors.push({ text: m.params.args.map((a) => a.value ?? a.description).join(" "), url: "" });
  if (m.method === "Log.entryAdded" && m.params.entry.level === "error") consoleErrors.push({ text: m.params.entry.text, url: m.params.entry.url || "" });
});
const send = (method, params = {}) => new Promise((res, rej) => {
  const id = ++seq;
  pending.set(id, (m) => (m.error ? rej(new Error(method + ": " + JSON.stringify(m.error))) : res(m.result)));
  ws.send(JSON.stringify({ id, method, params }));
});
const evaluate = async (expression) => (await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true })).result.value;

// Не рахуються: повідомлення самого Google Identity Services (за їхнім URL) і
// відповідь 401 на /api/auth/refresh без сесії — це очікувана поведінка.
// Порушення CSP рахуються завжди: їхній текст містить адресу Google, тож
// фільтр — за URL джерела, а не за текстом.
const relevantErrors = () => consoleErrors
  .filter((e) => !e.url.startsWith("https://accounts.google.com") && !e.text.includes("GSI_LOGGER"))
  .filter((e) => !(e.url.endsWith("/api/auth/refresh") && e.text.includes("401")))
  .map((e) => `${e.text} ${e.url}`.trim());

async function visit(path, wait = 2500) {
  consoleErrors.length = 0;
  await send("Page.navigate", { url: BASE + path });
  await sleep(wait);
}

async function shot(name) {
  if (!SHOTS) return;
  mkdirSync(SHOTS, { recursive: true });
  const { data } = await send("Page.captureScreenshot", { format: "png" });
  writeFileSync(join(SHOTS, name + ".png"), Buffer.from(data, "base64"));
}

try {
  await send("Page.enable");
  await send("Runtime.enable");
  await send("Log.enable");
  await send("Network.enable");
  // Повторний запуск має починатися без сесії попереднього прогону.
  await send("Network.clearBrowserCookies");
  await send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 860, deviceScaleFactor: 1.5, mobile: false });

  // 1. Без сесії: сторінка ролі повертає на вхід.
  await visit("/dispatcher.html");
  check("без сесії /dispatcher.html переходить на /", (await evaluate("location.pathname")) === "/");

  // 2. Сторінка входу: кнопка Google або повідомлення, що вхід не налаштовано.
  await visit("/");
  const loginState = await evaluate(`(() => {
    const notice = document.querySelector('#login-notice');
    const button = document.querySelector('#google-button');
    return { notice: !!notice && !notice.hidden && notice.textContent.trim(), button: !!button && button.childElementCount > 0 };
  })()`);
  check("сторінка входу показує кнопку Google або повідомлення", !!(loginState.button || loginState.notice), JSON.stringify(loginState));
  check("на сторінці входу немає помилок у консолі", relevantErrors().length === 0, relevantErrors().join(" | "));
  await shot("index");

  // 3. Стан сервісів.
  await visit("/status.html", 3000);
  const ready = await evaluate("[...document.querySelectorAll('[data-service-state]')].map(e => e.dataset.serviceState)");
  check("status.html: чотири сервіси готові", JSON.stringify(ready) === JSON.stringify(["ready", "ready", "ready", "ready"]), JSON.stringify(ready));
  check("на status.html немає помилок у консолі", relevantErrors().length === 0, relevantErrors().join(" | "));
  await shot("status");

  // 4. Диспетчер із сесією.
  const value = devCookieValue(DISPATCHER);
  await send("Network.setCookie", { name: "rf_refresh", value, url: BASE + "/api/auth/", path: "/api/auth", httpOnly: true, secure: true, sameSite: "Strict" });
  await visit("/dispatcher.html", 3500);
  check("із сесією диспетчер лишається на /dispatcher.html", (await evaluate("location.pathname")) === "/dispatcher.html");
  check("навігація показує email диспетчера", (await evaluate("document.querySelector('nav')?.textContent || ''")).includes(DISPATCHER));
  check("список користувачів містить диспетчера", (await evaluate("document.querySelector('#users-table')?.textContent || ''")).includes(DISPATCHER));
  check("на сторінці диспетчера немає помилок у консолі", relevantErrors().length === 0, relevantErrors().join(" | "));
  await shot("dispatcher");

  // 5. Диспетчер не може відкрити сторінку клієнта.
  await visit("/client.html", 2500);
  check("диспетчера зі сторінки клієнта перенаправлено на його сторінку", (await evaluate("location.pathname")) === "/dispatcher.html");

  // 6. Дві вкладки з однією сесією оновлюють її одночасно: обидві лишаються,
  //    сесію не відкликано як украдену.
  const tabs = [await openTab(), await openTab()];
  for (const t of tabs) await t.call("Page.enable");
  for (const t of tabs) await t.call("Fetch.enable", { patterns: [{ urlPattern: "*/api/auth/refresh*", requestStage: "Request" }] });
  await Promise.all(tabs.map((t) => t.call("Page.navigate", { url: BASE + "/dispatcher.html" })));
  await sleep(5000);
  // Програвша гонку вкладка без впорядкування стрибає на вхід і назад —
  // тому перевіряються всі переходи вкладки, а не лише кінцева адреса.
  const tabVisits = tabs.map((t) => t.visited.filter((v) => v !== "blank"));
  for (const t of tabs) await t.close();
  check("дві вкладки одночасно: жодна не перескакує на вхід",
    JSON.stringify(tabVisits) === JSON.stringify([["/dispatcher.html"], ["/dispatcher.html"]]), JSON.stringify(tabVisits));
  await visit("/dispatcher.html", 3000);
  check("після двох вкладок сесія жива", (await evaluate("location.pathname")) === "/dispatcher.html");

  // 7. Диспетчер змінює роль у таблиці: той, хто увійшов як клієнт, стає майстром.
  const clientEmail = `client.check.${Date.now()}@example.com`;
  await evaluate(`RF.api("POST", "/api/auth/users", { email: "${clientEmail}", role: "client" }).then(() => true)`);
  await visit("/dispatcher.html", 3000);
  dialogs.length = 0;
  dialogAnswer = true;
  const roleAfter = await evaluate(`(async () => {
    const row = [...document.querySelectorAll("#users-table tbody tr")].find((tr) => tr.textContent.includes("${clientEmail}"));
    const select = row && row.querySelector("select");
    if (!select) return "у рядку немає вибору ролі";
    select.value = "master";
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await new Promise((r) => setTimeout(r, 1500));
    return (await RF.api("GET", "/api/auth/users")).find((u) => u.email === "${clientEmail}").role;
  })()`);
  check("зміна ролі в таблиці: клієнт → майстер", roleAfter === "master", String(roleAfter));
  check("зміна ролі питає підтвердження", dialogs.some((d) => d.includes(clientEmail)), JSON.stringify(dialogs));
  const ownSelect = await evaluate(`(() => {
    const row = [...document.querySelectorAll("#users-table tbody tr")].find((tr) => tr.textContent.includes("${DISPATCHER}"));
    const select = row && row.querySelector("select");
    return select ? select.disabled : "немає";
  })()`);
  check("власну роль диспетчер у таблиці не змінює", ownSelect === true, String(ownSelect));
  // Вимкнення — лише після підтвердження.
  const activeAfterClick = async (answer) => {
    dialogAnswer = answer;
    return evaluate(`(async () => {
      const row = [...document.querySelectorAll("#users-table tbody tr")].find((tr) => tr.textContent.includes("${clientEmail}"));
      [...row.querySelectorAll("button")].find((b) => b.textContent.trim() === "Вимкнути").click();
      await new Promise((r) => setTimeout(r, 1500));
      return (await RF.api("GET", "/api/auth/users")).find((u) => u.email === "${clientEmail}").active;
    })()`);
  };
  check("вимкнення без підтвердження не відбувається", (await activeAfterClick(false)) === true);
  check("вимкнення після підтвердження", (await activeAfterClick(true)) === false);
  dialogAnswer = true;
  check("тестового користувача прибрано", devDeleteUser(clientEmail));

  // 8. Вихід не вдався (Auth недоступний): лишаємося на сторінці з повідомленням,
  //    а не «виходимо», коли cookie ще жива й одразу впустить назад.
  await visit("/dispatcher.html", 3000);
  const unavailable = Buffer.from(JSON.stringify({ error: "unavailable", message: "Сервіс недоступний" })).toString("base64");
  onPaused = (p) => send("Fetch.fulfillRequest", {
    requestId: p.requestId, responseCode: 503, body: unavailable,
    responseHeaders: [{ name: "Content-Type", value: "application/json" }],
  }).catch(() => {});
  await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/auth/logout*" }] });
  mainVisits.length = 0;
  await send("Runtime.evaluate", { expression: `[...document.querySelectorAll("nav button")].find((b) => b.textContent.trim() === "Вийти").click(), true` });
  await sleep(2500);
  await send("Fetch.disable");
  onPaused = null;
  const logoutToast = await evaluate(`document.querySelector(".toast-container")?.textContent || ""`);
  check("невдалий вихід: сторінку не покинуто", mainVisits.length === 0, JSON.stringify(mainVisits));
  check("невдалий вихід: повідомлення про помилку", logoutToast.includes("Не вдалося вийти"), logoutToast.trim());

  // 9. Сесію втрачено посеред роботи (refresh не вдається) — сторінка входу.
  await visit("/dispatcher.html", 3000);
  const unauthorized = Buffer.from(JSON.stringify({ error: "invalid_refresh", message: "Сесія недійсна" })).toString("base64");
  onPaused = (p) => send("Fetch.fulfillRequest", {
    requestId: p.requestId, responseCode: 401, body: unauthorized,
    responseHeaders: [{ name: "Content-Type", value: "application/json" }],
  }).catch(() => {});
  await send("Fetch.enable", { patterns: [{ urlPattern: "*/api/auth/users*" }, { urlPattern: "*/api/auth/refresh*" }] });
  await send("Runtime.evaluate", { expression: "Alpine.$data(document.querySelector('[x-data=dispatcherPage]')).load(), true" });
  await sleep(2500);
  const lostPath = await evaluate("location.pathname");
  await send("Fetch.disable");
  onPaused = null;
  check("сесію втрачено — перехід на сторінку входу", lostPath === "/", lostPath);
} catch (e) {
  check("перевірка виконалася без збоїв", false, e.message);
} finally {
  try { await send("Browser.close"); } catch {}
  ws.close();
  chrome.kill();
}

console.log(failures.length ? `\n${failures.length} перевірок не пройдено` : "\nусі перевірки пройдено");
process.exit(failures.length ? 1 : 0);
