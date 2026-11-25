// Реальний браузерний прогін A5/M6; Node >= 22, Chrome і запущений Compose.
// Вхід через внутрішній dev/login; cookie й токени не потрапляють у звіт.
import { spawn, execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BASE = process.env.RF_BASE || "http://localhost:8080";
const OUT = process.argv[2] || "docs/pz3";
const PORT = 9342;
const checks = [], errors = [], screenshots = [];
mkdirSync(join(OUT, "screenshots"), { recursive: true });
mkdirSync(join(OUT, "results"), { recursive: true });
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const chrome = spawn(process.env.CHROME || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", [
  "--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${join(tmpdir(), "rf-pz3-" + Date.now())}`,
  "--disable-gpu", "--no-first-run", "--lang=uk-UA", "about:blank",
], { stdio: "ignore", windowsHide: true });

function cookie(email) {
  const code = "import sys,json,urllib.request;email=json.load(sys.stdin)['email'];r=urllib.request.urlopen(urllib.request.Request('http://localhost:8000/dev/login',data=json.dumps({'email':email}).encode(),headers={'Content-Type':'application/json'}));print(r.headers['Set-Cookie'].split('rf_refresh=')[1].split(';')[0])";
  return execFileSync("docker", ["exec", "-i", "rf-auth", "python", "-c", code], {
    input: JSON.stringify({ email }), encoding: "utf8", windowsHide: true,
  }).trim();
}

function check(name, passed) {
  checks.push({ name, passed: !!passed });
  console.log((passed ? "OK   " : "FAIL ") + name);
  if (!passed) throw new Error(name);
}

let ws, send, evaluate;
async function wait(expression, label, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    try { if (await evaluate(expression)) return; } catch {}
    await sleep(200);
  }
  throw new Error("Не дочекалися: " + label);
}
async function visit(path) {
  await send("Page.navigate", { url: BASE + path });
  await wait(`location.pathname === ${JSON.stringify(path)} && !!window.Alpine && !!Alpine.store('auth')?.user`, path);
}
async function login(email, path) {
  await send("Network.clearBrowserCookies");
  await send("Network.setCookie", { name: "rf_refresh", value: cookie(email), url: BASE + "/api/auth/",
    path: "/api/auth", httpOnly: true, secure: true, sameSite: "Strict" });
  await visit(path);
}
async function fill(selector, value, event = "input") {
  await evaluate(`(() => { const e=document.querySelector(${JSON.stringify(selector)}); e.value=${JSON.stringify(value)}; e.dispatchEvent(new Event(${JSON.stringify(event)},{bubbles:true})); })()`);
}
async function submit(selector) {
  await evaluate(`document.querySelector(${JSON.stringify(selector)}).requestSubmit()`);
}
async function shot(name, selector) {
  const params = { format: "png", captureBeyondViewport: true };
  if (selector) {
    params.clip = await evaluate(`(() => {const r=document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();return {x:r.x+scrollX,y:r.y+scrollY,width:r.width,height:Math.min(r.height,2200),scale:1};})()`);
  }
  const { data } = await send("Page.captureScreenshot", params);
  writeFileSync(join(OUT, "screenshots", name + ".png"), Buffer.from(data, "base64"));
  screenshots.push(name + ".png");
}

try {
  let target;
  for (let i = 0; i < 50; i++) {
    try { target = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find((t) => t.type === "page"); } catch {}
    if (target) break;
    await sleep(200);
  }
  if (!target) throw new Error("Chrome DevTools недоступні");
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve) => ws.addEventListener("open", resolve, { once: true }));
  let seq = 0;
  const pending = new Map();
  ws.addEventListener("message", ({ data }) => {
    const message = JSON.parse(data);
    if (message.id) { pending.get(message.id)?.(message); pending.delete(message.id); }
    if (message.method === "Page.javascriptDialogOpening") send("Page.handleJavaScriptDialog", { accept: true });
    if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text);
    if (message.method === "Log.entryAdded" && message.params.entry.level === "error") {
      const entry = message.params.entry;
      // Після закриття майстер закономірно втрачає доступ до картки (403).
      if (!(entry.source === "network" && /403/.test(entry.text) && entry.url.includes("/api/requests/requests/"))) errors.push(entry.text);
    }
  });
  send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    const timer = setTimeout(() => { pending.delete(id); reject(new Error("CDP timeout: " + method)); }, 20000);
    pending.set(id, (message) => { clearTimeout(timer); message.error ? reject(new Error(method + ": " + JSON.stringify(message.error))) : resolve(message.result); });
    ws.send(JSON.stringify({ id, method, params }));
  });
  evaluate = async (expression) => {
    // Alpine повертає Proxy; JSON знімає обгортку перед серіалізацією CDP.
    const wrapped = `(async()=>{const value=await(${expression});return value===undefined?null:JSON.parse(JSON.stringify(value));})()`;
    const result = await send("Runtime.evaluate", { expression: wrapped, awaitPromise: true, returnByValue: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  };
  await send("Page.enable"); await send("Runtime.enable"); await send("Network.enable"); await send("Log.enable");
  await send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1100, deviceScaleFactor: 1, mobile: false });
  await send("Emulation.setTimezoneOverride", { timezoneId: "Europe/Kyiv" });

  await login(process.env.RF_DISPATCHER || "dispatcher@example.com", "/dispatcher.html");
  const resources = "Alpine.$data(document.querySelector('#resources'))";
  const warehouse = "Alpine.$data(document.querySelector('#warehouse'))";
  await wait(`${resources}.masters.some(m => m.active) && ${warehouse}.materials.length`, "довідники");
  check("M6: активні майстри й склад завантажилися", true);
  const users = await evaluate("RF.api('GET','/api/auth/users?role=master')");
  const master = await evaluate(`${resources}.masters.find(m => m.active)`);
  await evaluate(`${resources}.edit(${JSON.stringify(master)})`);
  await fill("#master-phone", "+380000009999");
  await submit("#resources > form");
  await wait(`${resources}.masters.some(m=>m.id===${JSON.stringify(master.id)} && m.phone==='+380000009999')`, "зміна майстра");
  check("M6: зміна майстра через форму збережена", true);
  await evaluate(`${resources}.edit(${JSON.stringify(master)})`);
  await submit("#resources > form");
  await wait(`${resources}.masters.some(m=>m.id===${JSON.stringify(master.id)} && m.phone===${JSON.stringify(master.phone)})`, "відновлення телефону");
  await evaluate(`${resources}.edit(${JSON.stringify(master)})`);
  await submit("#resources > div[x-show] form");
  await wait(`${resources}.saving===false`, "графік");
  check("M6: графік зберігається через форму", (await evaluate(`${resources}.masters.find(m=>m.id===${JSON.stringify(master.id)}).version`)) > master.version);
  await shot("dispatcher-masters", "#resources");

  const sku = "BROWSER-" + Date.now();
  await fill("#material-name", "Браузерний матеріал " + sku); await fill("#material-sku", sku);
  await fill("#material-stock", 5);
  await submit("#warehouse > form.row");
  await wait(`${warehouse}.materials.some(m=>m.sku===${JSON.stringify(sku)})`, "додавання матеріалу");
  const material = await evaluate(`${warehouse}.materials.find(m=>m.sku===${JSON.stringify(sku)})`);
  await evaluate(`(() => { const input=[...document.querySelectorAll('#warehouse tbody input')].find(e=>e.getAttribute('aria-label')==='Прихід '+${JSON.stringify(material.name)}); input.value='3'; input.dispatchEvent(new Event('input',{bubbles:true})); input.form.requestSubmit(); })()`);
  await wait(`${warehouse}.materials.some(m=>m.id===${JSON.stringify(material.id)} && m.on_hand===8)`, "прихід матеріалу");
  check("M6: додавання матеріалу та прихід 5 + 3 = 8", true);
  const kitInput = `#warehouse input[aria-label=${JSON.stringify("У комплекті: " + material.name)}]`;
  await fill(kitInput, 1);
  await evaluate("[...document.querySelectorAll('#warehouse > form')].at(-1).requestSubmit()");
  await wait(`${warehouse}.saving===false`, "комплект");
  const kit = await evaluate("RF.api('GET','/api/resources/work-kits/electrical')");
  check("M6: комплект збережено через форму", kit.items.some((i) => i.material_id === material.id && i.quantity === 1));
  await fill(kitInput, 0);
  await evaluate("[...document.querySelectorAll('#warehouse > form')].at(-1).requestSubmit()");
  await wait(`${warehouse}.saving===false`, "відновлення комплекту");
  await shot("dispatcher-warehouse", "#warehouse");

  await login("demo.client@example.com", "/client.html");
  await wait("Alpine.$data(document.querySelector('main')).loaded", "список клієнта");
  check("A5: район у формі відповідає її даним", await evaluate("document.querySelector('#district').value === Alpine.$data(document.querySelector('main')).form.district"));
  const marker = "Браузерна демонстрація " + Date.now();
  const start = new Date(Date.now() + 3 * 86400000); start.setUTCHours(7, 0, 0, 0);
  const end = new Date(start.getTime() + 7 * 3600000);
  const local = (date) => date.toLocaleString("sv-SE", { timeZone: "Europe/Kyiv" }).slice(0, 16).replace(" ", "T");
  await fill("#work-type", "plumbing", "change"); await fill("#address", "Харків, вул. Демонстраційна, 3");
  await fill("#description", marker); await fill("#contact-name", "Демо-клієнт"); await fill("#contact-phone", "+380000002000");
  await fill("#preferred-from", local(start)); await fill("#preferred-to", local(end));
  await submit("#request-form");
  const client = "Alpine.$data(document.querySelector('main'))";
  await wait(`${client}.items.some(i=>i.description===${JSON.stringify(marker)} && i.status==='assigned')`, "автоматичне призначення", 60000);
  const card = await evaluate(`${client}.items.find(i=>i.description===${JSON.stringify(marker)})`);
  check("A5: заявка зі справжньої форми отримала майстра", !!card.master_name && !!card.slot);
  await shot("client-assigned");
  const user = users.find((u) => u.id === card.master_id);
  if (!user) throw new Error("Майстер не має облікового запису Auth");
  await login(user.email, "/master.html");
  await wait("Alpine.$data(document.querySelector('#orders')).loaded", "наряди майстра");
  await evaluate(`(() => {const row=[...document.querySelectorAll('#orders article')].find(e=>e.textContent.includes(${JSON.stringify(marker)})); row.querySelector('button.btn-primary').click();})()`);
  await wait(`Alpine.$data(document.querySelector('#close-work')).requests.some(i=>i.id===${JSON.stringify(card.id)})`, "контакти прийнятої заявки", 30000);
  check("A5: майстер прийняв наряд і бачить телефон клієнта", (await evaluate("document.querySelector('#close-work').textContent")).includes("+380000002000"));
  await shot("master-in-progress");
  await evaluate(`(() => {const row=[...document.querySelectorAll('#close-work article')].find(e=>e.textContent.includes(${JSON.stringify(marker)})); row.querySelector('button').click();})()`);
  await wait(`!Alpine.$data(document.querySelector('#close-work')).requests.some(i=>i.id===${JSON.stringify(card.id)})`, "закриття");
  await login("demo.client@example.com", "/client.html");
  await wait(`${client}.items.some(i=>i.id===${JSON.stringify(card.id)} && i.status==='closed')`, "закрита заявка клієнта");
  check("A5: роботу закрито, клієнт бачить кінцевий статус", true);
  await shot("client-closed");
  check("Нові екрани: немає помилок JavaScript або CSP", errors.length === 0);
} catch (error) {
  checks.push({ name: error.message, passed: false });
  console.error("FAIL " + error.message);
  process.exitCode = 1;
} finally {
  writeFileSync(join(OUT, "results", "browser-pz3.json"), JSON.stringify({ checks, errors, screenshots }, null, 2));
  if (send) { try { await send("Browser.close"); } catch {} }
  ws?.close(); chrome.kill();
}
