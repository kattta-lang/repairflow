// Окремі локальні браузерні сесії; /dev/login лишається закритим шлюзом.
// node scripts/open_demo.mjs [all | client | dispatcher | master1 ... master6]
import { spawn, execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createServer } from "node:net";

const namespace = "repairflow-final";
const role = process.argv[2] || "all";
if (role === "all") {
  execFileSync("kubectl", ["-n", namespace, "exec", "-i", "deployment/auth", "--", "python", "-"], {
    input: readFileSync(new URL("seed.py", import.meta.url)), windowsHide: true,
  });
  for (const name of ["client", "master1", "master2", "dispatcher"]) {
    process.stdout.write(execFileSync(process.execPath, [fileURLToPath(import.meta.url), name, ...process.argv.slice(3)], {encoding:"utf8",windowsHide:true}));
  }
  process.exit(0);
}
const dispatcher = "dispatcher@example.com";
const email = role === "dispatcher" ? dispatcher : role === "client" ? "demo.client@example.com"
  : /^master[1-6]$/.test(role) ? `demo.${role}@example.com` : null;
if (!email) throw new Error("Оберіть client, dispatcher або master1 ... master6");
const path = role === "client" ? "/client.html" : role === "dispatcher" ? "/dispatcher.html" : "/master.html";
const base = process.env.RF_BASE || "http://localhost:18080";
const code = "import sys,json,urllib.request;r=urllib.request.urlopen(urllib.request.Request('http://localhost:8000/dev/login',data=sys.stdin.buffer.read(),headers={'Content-Type':'application/json'}));print(r.headers['Set-Cookie'].split('rf_refresh=')[1].split(';')[0])";
const cookie = execFileSync("kubectl", ["-n", namespace, "exec", "-i", "deployment/auth", "--", "python", "-c", code], {
  input: JSON.stringify({ email }), encoding: "utf8", windowsHide: true,
}).trim();
const server = createServer();
await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
const port = server.address().port;
await new Promise((resolve) => server.close(resolve));
const chrome = spawn(process.env.CHROME || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe", [
  `--remote-debugging-port=${port}`, `--user-data-dir=${join(tmpdir(), "rf-demo-final-" + role + "-" + Date.now())}`,
  ...(process.argv.includes("--headless") ? ["--headless", "--disable-gpu"] : []),
  "--no-first-run", "--lang=uk-UA", "about:blank",
], { stdio: "ignore", detached: true });
let target;
for (let i = 0; i < 60; i++) {
  try { target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === "page"); } catch {}
  if (target) break;
  await new Promise((resolve) => setTimeout(resolve, 200));
}
if (!target) { chrome.kill(); throw new Error("Chrome не запустився"); }
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve) => ws.addEventListener("open", resolve, { once: true }));
let id = 0;
const pending = new Map();
ws.addEventListener("message", ({ data }) => {
  const message = JSON.parse(data);
  if (pending.has(message.id)) { pending.get(message.id)(message); pending.delete(message.id); }
});
function send(method, params) {
  return new Promise((resolve, reject) => {
    const seq = ++id;
    pending.set(seq, (m) => m.error ? reject(new Error(method)) : resolve(m.result));
    ws.send(JSON.stringify({ id: seq, method, params }));
  });
}
await send("Network.setCookie", { name: "rf_refresh", value: cookie, url: base + "/api/auth/", path: "/api/auth",
  httpOnly: true, secure: true, sameSite: "Strict" });
await send("Page.navigate", { url: base + path });
ws.close();
chrome.unref();
console.log(JSON.stringify({role,email,url:base+path,port,pid:chrome.pid}));
