// Друк локального HTML через Chrome DevTools; без сторонніх npm-пакетів.
import { spawn } from "node:child_process";
import { writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "node:net";

const [url, output] = process.argv.slice(2);
if (!url?.startsWith("file:///") || !output) throw new Error("Потрібні локальний HTML URI та шлях PDF");
const server = createServer();
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const port = server.address().port;
await new Promise((resolve) => server.close(resolve));
const chrome = spawn(process.env.CHROME || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", [
  "--headless=new", "--disable-gpu", "--no-first-run", `--remote-debugging-port=${port}`,
  `--user-data-dir=${join(tmpdir(), "rf-pdf-" + Date.now())}`, "about:blank",
], { stdio: "ignore", windowsHide: true });
let ws, send;
try {
  let target;
  for (let i = 0; i < 60; i++) {
    try { target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === "page"); } catch {}
    if (target) break;
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  if (!target) throw new Error("Chrome не запустився");
  ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve) => ws.addEventListener("open", resolve, { once: true }));
  let seq = 0;
  const pending = new Map();
  ws.addEventListener("message", ({ data }) => {
    const message = JSON.parse(data);
    pending.get(message.id)?.(message); pending.delete(message.id);
  });
  send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    const timer = setTimeout(() => reject(new Error(method + ": timeout")), 20000);
    pending.set(id, (m) => { clearTimeout(timer); m.error ? reject(new Error(method + ": " + m.error.message)) : resolve(m.result); });
    ws.send(JSON.stringify({ id, method, params }));
  });
  await send("Page.enable");
  await send("Page.navigate", { url });
  let loaded = false;
  for (let i = 0; i < 60; i++) {
    const r = await send("Runtime.evaluate", { expression: "document.readyState==='complete' && [...document.images].every(i=>i.complete && i.naturalWidth>0)", returnByValue: true });
    if (r.result.value) { loaded = true; break; }
    await new Promise((resolve) => setTimeout(resolve, 200));
  }
  if (!loaded) throw new Error("Не завантажилися зображення звіту");
  const { data } = await send("Page.printToPDF", { printBackground: true, preferCSSPageSize: true, displayHeaderFooter: false });
  const pdf = Buffer.from(data, "base64");
  if (!pdf.subarray(0, 5).equals(Buffer.from("%PDF-"))) throw new Error("Chrome не повернув PDF");
  writeFileSync(output, pdf);
  console.log("PDF bytes: " + pdf.length);
} finally {
  if (send) { try { await send("Browser.close"); } catch {} }
  ws?.close(); chrome.kill();
}
