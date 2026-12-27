"use strict";

const form = document.getElementById("chat-form");
const input = document.getElementById("message-input");
const sendButton = document.getElementById("send-button");
const messages = document.getElementById("messages");
const errorBanner = document.getElementById("error-banner");
const charCount = document.getElementById("char-count");
const connection = document.getElementById("connection-status");
const connectionText = document.getElementById("connection-text");
const modeNotice = document.getElementById("mode-notice");
const modeInputs = [...document.querySelectorAll('input[name="chat-mode"]')];
const maxLength = Number(input.getAttribute("maxlength"));
const maxHistoryMessages = 8;
let pending = false;
let conversation = [];
let deepseekConfigured = false;

function selectedMode() {
  return document.querySelector('input[name="chat-mode"]:checked').value;
}

function updateModeNotice() {
  const online = selectedMode() === "online";
  modeNotice.classList.toggle("online-notice", online);
  if (online) {
    modeNotice.textContent = deepseekConfigured
      ? "联网增强已开启：当前问题和最近对话将发送至 DeepSeek，可能产生接口费用。"
      : "联网增强已开启，但尚未配置密钥；本次会保留离线结果，不会调用 DeepSeek。";
  } else {
    modeNotice.textContent = "当前问题只由本机知识库或规则工具处理，不会发送到 DeepSeek。";
  }
}

function updateCharCount() {
  charCount.textContent = `${input.value.length} / ${maxLength}`;
}

function showError(text) {
  errorBanner.textContent = text;
  errorBanner.hidden = false;
}

function clearError() {
  errorBanner.textContent = "";
  errorBanner.hidden = true;
}

function addMessage(role, text, sources = [], warning = "") {
  const article = document.createElement("article");
  article.className = `message ${role === "user" ? "user-message" : "assistant-message"}`;
  const label = document.createElement("div");
  label.className = "message-label";
  label.textContent = role === "user" ? "你" : "OpenXiyou";
  const bubble = document.createElement("div");
  bubble.className = "message-bubble";
  const paragraph = document.createElement("p");
  paragraph.textContent = text;
  bubble.appendChild(paragraph);
  if (warning) {
    const note = document.createElement("div");
    note.className = "source-note warning-note";
    note.textContent = warning;
    bubble.appendChild(note);
  }
  if (sources.length > 0) {
    const note = document.createElement("div");
    note.className = "source-note";
    note.append("资料依据：");
    sources.forEach((source, index) => {
      if (index > 0) note.append("；");
      const text = `${source.id ? `${source.id} ` : ""}${source.name}（${source.detail}）`;
      if (source.url) {
        const link = document.createElement("a");
        link.href = source.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = text;
        note.appendChild(link);
      } else {
        note.append(text);
      }
    });
    bubble.appendChild(note);
  }
  article.append(label, bubble);
  messages.appendChild(article);
  messages.scrollTop = messages.scrollHeight;
  return article;
}

function setPending(value) {
  pending = value;
  form.dataset.pending = String(value);
  sendButton.disabled = value;
  sendButton.textContent = value ? "等待回答…" : "发送";
  input.readOnly = value;
  modeInputs.forEach((item) => { item.disabled = value; });
  form.setAttribute("aria-busy", String(value));
}

function remember(message, reply) {
  conversation.push(
    { role: "user", content: message },
    { role: "assistant", content: reply },
  );
  conversation = conversation.slice(-16);
}

async function sendMessage() {
  if (pending) return;
  const message = input.value.trim();
  const mode = selectedMode();
  clearError();
  if (!message) {
    showError("请输入问题后再发送。");
    input.focus();
    return;
  }
  const history = conversation.slice(-maxHistoryMessages);
  setPending(true);
  const userArticle = addMessage("user", message);
  input.value = "";
  updateCharCount();
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, history, mode }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (data.local_fallback) {
        const warning = `联网增强失败：${data.error || "接口暂不可用"}。上面显示的是离线结果，未把它冒充联网回答。`;
        addMessage("assistant", data.local_fallback, data.local_sources || [], warning);
        remember(message, data.local_fallback);
        showError(warning);
      } else {
        throw new Error(data.error || `请求失败（状态 ${response.status}）`);
      }
    } else {
      addMessage("assistant", data.reply, data.sources || [], data.warning || "");
      if (data.save_to_history !== false) remember(message, data.reply);
      if (data.warning) showError(data.warning);
      if (data.mode === "online_deepseek") {
        connection.className = "connection online";
        connectionText.textContent = "联网增强已完成";
      } else if (data.mode === "local_semantic") {
        connectionText.textContent = "本地知识库已就绪 · 语义检索已加载";
      }
    }
  } catch (error) {
    userArticle.remove();
    input.value = message;
    updateCharCount();
    showError(`本次发送失败：${error.message}。问题已保留在输入框，可手动重新发送。`);
  } finally {
    setPending(false);
    input.focus();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  sendMessage();
});
input.addEventListener("input", updateCharCount);
input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    if (!pending) form.requestSubmit();
  }
});
modeInputs.forEach((item) => item.addEventListener("change", updateModeNotice));

async function checkHealth() {
  try {
    const response = await fetch("/api/health", { cache: "no-store" });
    if (!response.ok) throw new Error("健康检查失败");
    const health = await response.json();
    deepseekConfigured = health.deepseek_configured && health.mode !== "fixed_test";
    connection.className = "connection online";
    const semanticLabel = health.semantic?.state === "ready"
      ? " · 语义检索已加载"
      : health.semantic?.state === "not_loaded"
        ? " · 语义检索按需加载"
        : "";
    connectionText.textContent = health.mode === "fixed_test"
      ? "本地回归测试模式"
      : `本地知识库已就绪 · ${health.knowledge_count} 条${semanticLabel}`;
    const knowledgeFeature = document.getElementById("knowledge-feature");
    if (knowledgeFeature && Number.isInteger(health.knowledge_count)) {
      knowledgeFeature.textContent = `${health.knowledge_count} 条校园问答`;
    }
    updateModeNotice();
  } catch (error) {
    connection.className = "connection offline";
    connectionText.textContent = "本地程序连接失败";
    showError("无法连接本地 Python 程序，请确认启动窗口仍在运行。");
  }
}

updateCharCount();
updateModeNotice();
checkHealth();
