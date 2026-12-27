import { spawn } from "node:child_process";
import { once } from "node:events";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import { tmpdir } from "node:os";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const evidenceDir = path.join(root, "docs", "phase-3");
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const requests = [];
function availablePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const port = server.address().port;
      server.close((error) => error ? reject(error) : resolve(port));
    });
  });
}
async function waitFor(check, label) {
  const deadline = Date.now() + 10000;
  while (Date.now() < deadline) {
    try { const result = await check(); if (result) return result; } catch {}
    await delay(80);
  }
  throw new Error(`等待超时：${label}`);
}
async function stop(process, signal) {
  if (!process || process.exitCode !== null || process.signalCode !== null) return;
  const exited = once(process, "exit");
  process.kill(signal);
  await Promise.race([exited, delay(5000).then(() => { throw new Error("进程停止超时"); })]);
}
class Cdp {
  constructor(url) { this.ws = new WebSocket(url); this.id = 0; this.pending = new Map(); this.errors = []; }
  async open() {
    await new Promise((resolve, reject) => {
      this.ws.addEventListener("open", resolve, { once: true });
      this.ws.addEventListener("error", reject, { once: true });
    });
    this.ws.addEventListener("message", (event) => {
      const data = JSON.parse(event.data);
      if (data.id) {
        const item = this.pending.get(data.id);
        if (!item) return;
        this.pending.delete(data.id);
        data.error ? item.reject(new Error(JSON.stringify(data.error))) : item.resolve(data.result);
      }
      if (data.method === "Runtime.exceptionThrown") this.errors.push(data.params.exceptionDetails.text);
    });
  }
  call(method, params = {}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async eval(expression) {
    const result = await this.call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails));
    return result.result.value;
  }
  close() { this.ws.close(); }
}
let app, chrome, client, upstream, profile, configDir;
try {
  upstream = http.createServer((request, response) => {
    let raw = "";
    request.on("data", (chunk) => { raw += chunk; });
    request.on("end", () => {
      const payload = JSON.parse(raw);
      requests.push(payload);
      const latest = payload.messages.at(-1).content;
      const body = JSON.stringify({ choices: [{ message: { role: "assistant", content: "联网模拟回答：已根据S005资料回答，校门诊部急诊电话为88166120。" } }] });
      response.writeHead(200, { "Content-Type": "application/json" });
      response.end(body);
    });
  });
  await new Promise((resolve) => upstream.listen(0, "127.0.0.1", resolve));
  const appPort = await availablePort();
  const debugPort = await availablePort();
  configDir = mkdtempSync(path.join(tmpdir(), "openxiyou-stage3-browser-"));
  const privatePath = path.join(configDir, "private.json");
  writeFileSync(privatePath, JSON.stringify({ deepseek_api_key: "browser-stage3-not-secret" }), { mode: 0o600 });
  app = spawn(path.join(root, "start.sh"), [], {
    cwd: root,
    env: { ...process.env, OPENXIYOU_PORT: String(appPort), OPENXIYOU_NO_BROWSER: "1", OPENXIYOU_PRIVATE_CONFIG: privatePath, OPENXIYOU_DEEPSEEK_BASE_URL: `http://127.0.0.1:${upstream.address().port}` },
    stdio: ["ignore", "pipe", "pipe"],
  });
  await waitFor(async () => (await fetch(`http://127.0.0.1:${appPort}/api/health`)).ok, "阶段3服务");
  profile = mkdtempSync(path.join(tmpdir(), "openxiyou-chrome-stage3-"));
  chrome = spawn("google-chrome", ["--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", `--remote-debugging-port=${debugPort}`, `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
  const page = await waitFor(async () => (await (await fetch(`http://127.0.0.1:${debugPort}/json/list`)).json()).find((item) => item.type === "page"), "Chrome页面");
  client = new Cdp(page.webSocketDebuggerUrl);
  await client.open();
  await client.call("Page.enable");
  await client.call("Runtime.enable");
  await client.call("Emulation.setDeviceMetricsOverride", { width: 1440, height: 1100, deviceScaleFactor: 1, mobile: false });
  await client.call("Page.navigate", { url: `http://127.0.0.1:${appPort}` });
  await waitFor(() => client.eval("/本地知识库已就绪 · \\d+ 条/.test(document.getElementById('connection-text').textContent)"), "知识库状态");
  const initial = await client.eval(`({local:document.querySelector('input[value="local"]').checked, notice:document.getElementById('mode-notice').textContent})`);
  if (!initial.local || !initial.notice.includes("不会发送")) throw new Error("默认模式不是离线校园问答");
  console.log("通过：网页默认选择校园资料问答，并明确不发送聊天内容");

  async function send(text, count) {
    await client.eval(`(() => { const field=document.getElementById('message-input'); field.value=${JSON.stringify(text)}; field.dispatchEvent(new Event('input',{bubbles:true})); document.getElementById('chat-form').requestSubmit(); })()`);
    await waitFor(() => client.eval(`document.getElementById('chat-form').dataset.pending==='false' && document.querySelectorAll('.assistant-message').length===${count}`), `回答${text}`);
  }
  await send("图书馆分布在哪些校区？", 2);
  if (requests.length !== 0) throw new Error("离线问题调用了DeepSeek");
  const local = await client.eval(`({text:document.querySelectorAll('.assistant-message')[1].textContent, href:document.querySelectorAll('.assistant-message')[1].querySelector('a')?.href})`);
  if (!local.text.includes("长安校区") || !local.text.includes("S001") || !local.href?.startsWith("https://xupt.edu.cn/")) throw new Error(`离线答案或来源链接不正确：${JSON.stringify(local)}`);
  console.log("通过：离线问题返回答案和可点击官方来源，模型请求为0次");

  await send("我想去图书馆看书，那里大概能坐多少人？", 3);
  const semantic = await client.eval(`({text:document.querySelectorAll('.assistant-message')[2].textContent,status:document.getElementById('connection-text').textContent})`);
  if (!semantic.text.includes("3900余席") || !semantic.status.includes("语义检索已加载") || requests.length !== 0) throw new Error(`本地语义问答失败：${JSON.stringify(semantic)}`);
  console.log("通过：自然改写由本地语义模型命中D004，仍未调用DeepSeek");

  await client.eval("document.querySelector('input[value=\"online\"]').click()");
  await send("校医院急诊电话是什么？", 4);
  if (requests.length !== 1 || !requests[0].messages.at(-1).content.includes("已核对答案") || !requests[0].messages.at(-1).content.includes("88166120")) throw new Error("联网增强未携带匹配知识");
  await send("大学生安全教育这门课几学分？", 5);
  if (requests.length !== 1) throw new Error("资料不足问题被发送给模型猜测");
  const insufficient = await client.eval("document.querySelectorAll('.assistant-message')[4].textContent");
  if (!insufficient.includes("培养方案")) throw new Error("资料不足提示未显示");
  console.log("通过：联网增强携带知识资料；资料不足问题仍由本地规则处理");

  const shot = await client.call("Page.captureScreenshot", { format: "png" });
  writeFileSync(path.join(evidenceDir, "openxiyou-stage3-desktop.png"), Buffer.from(shot.data, "base64"));
  await client.call("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  const mobile = await client.eval(`({viewport:innerWidth,content:document.documentElement.scrollWidth,button:document.getElementById('send-button').getBoundingClientRect().width,modes:document.querySelectorAll('.mode-option').length})`);
  if (mobile.content > mobile.viewport || mobile.button <= 0 || mobile.modes !== 2) throw new Error(`手机布局失败：${JSON.stringify(mobile)}`);
  const mobileShot = await client.call("Page.captureScreenshot", { format: "png" });
  writeFileSync(path.join(evidenceDir, "openxiyou-stage3-mobile.png"), Buffer.from(mobileShot.data, "base64"));
  if (client.errors.length) throw new Error(client.errors.join("；"));
  console.log("通过：桌面和手机截图已保存，390像素宽度无横向溢出，无脚本异常");
  console.log("阶段3 Chrome 页面验收全部通过");
} finally {
  if (client) client.close();
  if (chrome) await stop(chrome, "SIGTERM");
  if (app) await stop(app, "SIGINT");
  if (upstream) await new Promise((resolve) => upstream.close(resolve));
  if (profile) rmSync(profile, { recursive: true, force: true });
  if (configDir) rmSync(configDir, { recursive: true, force: true });
}
