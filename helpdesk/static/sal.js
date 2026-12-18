"use strict";

const byId = (id) => document.getElementById(id);
const sampleButton = byId("run-samples");
const chatButton = byId("open-chat");
const modelMode = byId("model-mode");
const useTools = byId("use-tools");
const questionInput = byId("question");
const transcript = byId("transcript");
const initialMessage = transcript.firstElementChild.cloneNode(true);
const clearChat = byId("clear-chat");
const sampleStatus = byId("sample-status");
const sampleResults = byId("sample-results");
const logStatus = byId("log-status");
const logEntries = byId("log-entries");
const runsByPanel = { samples: [], chat: [] };
let panel = "samples";
let busy = false;
let pendingLookup = null;
let sampleDownloadUrl = null;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function setBusy(value) {
  busy = value;
  for (const input of [sampleButton, chatButton, modelMode, useTools, byId("send-question")]) {
    input.disabled = value;
  }
  clearChat.disabled = value || transcript.children.length <= 1;
  logStatus.textContent = value ? "Đang chạy…" : "Sẵn sàng";
}

function eventText(event) {
  const prefix = `Bước ${event.step} · `;
  switch (event.event) {
    case "model_call":
      return prefix + (event.phase === "classify" ? "model phân loại" : "model chọn hành động");
    case "tool_result": {
      const outcome = event.result.ok ? JSON.stringify(event.result.data) : event.result.error;
      return `${prefix}${event.tool}(${Object.values(event.arguments).join(", ")}) → ${outcome}`;
    }
    case "stop":
      return prefix + event.stop_reason;
    case "repeat_blocked":
      return `${prefix}chặn ${event.tool} lặp lần ${event.occurrences}`;
    default:
      return prefix + (event.code || event.event);
  }
}

function renderLog() {
  const runs = runsByPanel[panel];
  for (const [counter, field] of [
    ["api-count", "api_calls"], ["model-count", "model_calls"], ["tool-count", "tool_calls"],
  ]) {
    byId(counter).textContent = runs.reduce((total, run) => total + run[field], 0);
  }
  byId("log-summary").textContent = runs.length
    ? `${runs[0].model} · ${runs.length === 1 ? "Lượt gần nhất" : `${runs.length} lượt mẫu gần nhất`}`
    : "Log của lượt gần nhất sẽ xuất hiện ở đây.";
  logEntries.replaceChildren();
  runs.forEach((run, index) => {
    const group = element("section", undefined, "log-group");
    const tools = [...new Set(run.trace.filter((event) => event.event === "tool_result").map((event) => event.tool))];
    group.append(element("h3", `${runs.length > 1 ? `Câu ${index + 1} · ` : ""}${tools.join(", ") || "Không dùng tool"}`));
    run.trace.forEach((event) => group.append(element("p", eventText(event), "log-line")));
    logEntries.append(group);
  });
}

function showPanel(next) {
  panel = next;
  byId("samples-panel").hidden = panel !== "samples";
  byId("chat-panel").hidden = panel !== "chat";
  sampleButton.setAttribute("aria-pressed", panel === "samples");
  chatButton.setAttribute("aria-pressed", panel === "chat");
  renderLog();
}

async function post(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "Yêu cầu gặp lỗi.");
  return data;
}

function addMessage(author, text, isUser = false) {
  const message = element("div", undefined, `message ${isUser ? "user-message" : "sal-message"}`);
  message.append(element("span", author), element("p", text));
  transcript.append(message);
  transcript.scrollTop = transcript.scrollHeight;
}

sampleButton.addEventListener("click", async () => {
  if (busy) return;
  showPanel("samples");
  setBusy(true);
  sampleStatus.classList.remove("error");
  sampleStatus.textContent = "Đang chạy 3 câu mẫu…";
  try {
    const { runs, output, download_text, warning } = await post("/api/samples", { mode: modelMode.value });
    runsByPanel.samples = runs;
    sampleResults.replaceChildren();
    runs.forEach((run, index) => {
      const card = element("article", undefined, "sample-card");
      card.append(
        element("h3", `${index + 1}. ${run.question}`),
        element("p", run.answer),
        element("small", `${run.intent?.intent || "Chưa phân loại"} · ${run.stop_reason}`),
      );
      sampleResults.append(card);
    });
    sampleStatus.textContent = warning || `Đã lưu vào ${output}.`;
    sampleStatus.classList.toggle("error", Boolean(warning));
    if (sampleDownloadUrl) URL.revokeObjectURL(sampleDownloadUrl);
    sampleDownloadUrl = download_text
      ? URL.createObjectURL(new Blob([download_text], { type: "text/plain;charset=utf-8" }))
      : null;
    const download = byId("download");
    download.href = sampleDownloadUrl || `/${output}`;
    download.download = "buoi1.txt";
    download.hidden = false;
    renderLog();
  } catch (error) {
    sampleStatus.textContent = error.message;
    sampleStatus.classList.add("error");
  } finally {
    setBusy(false);
  }
});

chatButton.addEventListener("click", () => {
  showPanel("chat");
  questionInput.focus();
});

byId("chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = questionInput.value.trim();
  if (busy || !question) return;
  const payload = { question, mode: modelMode.value, use_tools: useTools.checked, pending_lookup: pendingLookup };
  addMessage("Bạn", question, true);
  questionInput.value = "";
  setBusy(true);
  try {
    const { run } = await post("/api/chat", payload);
    pendingLookup = run.pending_lookup;
    runsByPanel.chat = [run];
    addMessage("SAL", run.answer);
  } catch (error) {
    runsByPanel.chat = [];
    addMessage("SAL", error.message);
  } finally {
    renderLog();
    setBusy(false);
    questionInput.focus();
  }
});

clearChat.addEventListener("click", () => {
  transcript.replaceChildren(initialMessage.cloneNode(true));
  pendingLookup = null;
  runsByPanel.chat = [];
  renderLog();
  clearChat.disabled = true;
  questionInput.focus();
});
