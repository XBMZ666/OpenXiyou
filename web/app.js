"use strict";

const form = document.getElementById("chat-form");
const input = document.getElementById("message-input");
const sendButton = document.getElementById("send-button");
const messages = document.getElementById("messages");
const errorBanner = document.getElementById("error-banner");
const charCount = document.getElementById("char-count");
const connection = document.getElementById("connection-status");
const connectionText = document.getElementById("connection-text");
const maxLength = Number(input.getAttribute("maxlength"));
let pending = false;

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

function addMessage(role, text, sources = []) {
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

  if (sources.length > 0) {
    const note = document.createElement("div");
    note.className = "source-note";
    note.textContent = `说明：${sources.map((source) => `${source.name}（${source.detail}）`).join("；")}`;
    bubble.appendChild(note);
  }

  article.append(label, bubble);
  messages.appendChild(article);
  messages.scrollTop = messages.scrollHeight;
}

function setPending(value) {
  pending = value;
  form.dataset.pending = String(value);
  sendButton.disabled = value;
  sendButton.textContent = value ? "等待回答…" : "发送";
  input.readOnly = value;
  form.setAttribute("aria-busy", String(value));
}

async function sendMessage() {
  if (pending) return;
  const message = input.value.trim();
  clearError();
  if (!message) {
    showError("请输入问题后再发送。");
    input.focus();
    return;
  }

  setPending(true);
  addMessage("user", message);
  input.value = "";
  updateCharCount();

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.error || `请求失败（状态 ${response.status}）`);
    }
    addMessage("assistant", data.reply, data.sources || []);
  } catch (error) {
    showError(`本次发送失败：${error.message}。请检查本地程序是否仍在运行，然后重新发送。`);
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

async function checkHealth() {
  try {
    const response = await fetch("/api/health", { cache: "no-store" });
    if (!response.ok) throw new Error("健康检查失败");
    connection.className = "connection online";
    connectionText.textContent = "本地程序已连接";
  } catch (error) {
    connection.className = "connection offline";
    connectionText.textContent = "本地程序连接失败";
    showError("无法连接本地 Python 程序，请确认启动窗口仍在运行。 ");
  }
}

updateCharCount();
checkHealth();
