"use strict";

const byId = (id) => document.getElementById(id);
const sampleButton = byId("run-samples");
const chatButton = byId("open-chat");
const staffButton = byId("open-staff");
const modelMode = byId("model-mode");
const useTools = byId("use-tools");
const customerSelect = byId("customer-id");
const newSessionBtn = byId("new-session");
const sessionLabel = byId("session-label");
const questionInput = byId("question");
const transcript = byId("transcript");
const initialMessage = transcript.firstElementChild.cloneNode(true);
const clearChat = byId("clear-chat");
const sampleStatus = byId("sample-status");
const sampleResults = byId("sample-results");
const staffTokenInput = byId("staff-token");
const staffNameInput = byId("staff-name");
const staffStatus = byId("staff-status");
const refreshQueueBtn = byId("refresh-queue");
const approvalList = byId("approval-list");
const supportList = byId("support-list");
const logStatus = byId("log-status");
const logEntries = byId("log-entries");

const runsByPanel = { samples: [], chat: [], staff: [] };
let panel = "samples";
let busy = false;
let pendingLookup = null;
let sessionSeq = 1;
let sessionId = "s1";
let sampleDownloadUrl = null;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function updateSessionLabel() {
  sessionLabel.textContent = `Khách: ${customerSelect.value} · Phiên: ${sessionId}`;
}

function setBusy(value) {
  busy = value;
  for (const input of [
    sampleButton, chatButton, staffButton, modelMode, useTools,
    customerSelect, newSessionBtn, refreshQueueBtn, byId("send-question"),
  ]) {
    if (input) input.disabled = value;
  }
  clearChat.disabled = value || transcript.children.length <= 1;
  logStatus.textContent = value ? "Đang chạy…" : "Sẵn sàng";
}

function eventText(event) {
  const prefix = `Bước ${event.step ?? 0} · `;
  switch (event.event) {
    case "model_call":
      return prefix + (event.phase === "classify" ? "model phân loại" : `model (${event.phase})`);
    case "tool_result": {
      const outcome = event.result.ok ? JSON.stringify(event.result.data) : event.result.error;
      return `${prefix}${event.tool}(${Object.values(event.arguments || {}).join(", ")}) → ${outcome}`;
    }
    case "stop":
      return prefix + event.stop_reason;
    case "repeat_blocked":
      return `${prefix}chặn ${event.tool} lặp lần ${event.occurrences}`;
    case "skill_loaded":
      return `${prefix}nạp Skill ${event.skill}`;
    case "rag_search":
      return `${prefix}RAG top: ${(event.chunk_ids || []).join(", ") || "không có"}`;
    case "citation_check":
      return `${prefix}kiểm trích dẫn: ${event.ok ? "đạt" : "lỗi"}`;
    case "reviewer_check":
      return `${prefix}reviewer: ${event.verdict}${event.reason ? ` (${event.reason})` : ""}`;
    case "guard_blocked":
      return `${prefix}chặn an toàn (${event.code})`;
    case "memory_recalled":
      return `${prefix}nạp memory (${event.count} fact)`;
    case "memory_saved":
      return `${prefix}lưu memory (${event.source}, ${event.created_at})`;
    case "approval_requested":
      return `${prefix}chờ duyệt phiếu ${event.ticket_id} (${event.action})`;
    case "handoff_created":
      return `${prefix}chuyển nhân viên phiếu ${event.ticket_id || "—"}`;
    default:
      return prefix + (event.code || event.event);
  }
}

function renderLog() {
  const runs = runsByPanel[panel] || [];
  for (const [counter, field] of [
    ["api-count", "api_calls"], ["model-count", "model_calls"], ["tool-count", "tool_calls"],
  ]) {
    byId(counter).textContent = runs.reduce((total, run) => total + (run[field] || 0), 0);
  }
  byId("log-summary").textContent = runs.length
    ? `${runs[0].model || "SAL"} · ${runs[0].run_id ? `run_id: ${runs[0].run_id}` : `${runs.length} lượt gần nhất`}`
    : "Log của lượt gần nhất sẽ xuất hiện ở đây.";
  logEntries.replaceChildren();
  runs.forEach((run, index) => {
    const group = element("section", undefined, "log-group");
    const tools = [...new Set((run.trace || []).filter((e) => e.event === "tool_result").map((e) => e.tool))];
    const title = `${runs.length > 1 ? `Câu ${index + 1} · ` : ""}${tools.join(", ") || "Không dùng tool"} · ${run.stop_reason || ""}`;
    group.append(element("h3", title));
    (run.trace || []).forEach((event) => group.append(element("p", eventText(event), "log-line")));
    logEntries.append(group);
  });
}

function showPanel(next) {
  panel = next;
  byId("samples-panel").hidden = panel !== "samples";
  byId("chat-panel").hidden = panel !== "chat";
  byId("staff-panel").hidden = panel !== "staff";
  sampleButton.setAttribute("aria-pressed", panel === "samples");
  chatButton.setAttribute("aria-pressed", panel === "chat");
  staffButton.setAttribute("aria-pressed", panel === "staff");
  renderLog();
}

async function apiRequest(path, { method = "GET", body, headers = {} } = {}) {
  const opts = { method, headers: { ...headers } };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const response = await fetch(path, opts);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `Lỗi HTTP ${response.status}`);
  return data;
}

function addMessage(author, text, { isUser = false, citations = [], ticketId = null } = {}) {
  const message = element("div", undefined, `message ${isUser ? "user-message" : "sal-message"}`);
  message.append(element("span", author), element("p", text));

  if (citations.length) {
    const bar = element("div", undefined, "citations-bar");
    const excerptBox = element("div", undefined, "citation-excerpt");
    excerptBox.hidden = true;
    citations.forEach((cit) => {
      const chip = element("button", `[${cit.id}]`, "citation-chip");
      chip.type = "button";
      chip.addEventListener("click", () => {
        excerptBox.hidden = false;
        excerptBox.textContent = `[${cit.id}] ${cit.title}: ${cit.excerpt}`;
      });
      bar.append(chip);
    });
    message.append(bar, excerptBox);
  }

  if (ticketId) {
    const box = element("div", undefined, "ticket-box");
    const row = element("div", undefined, "ticket-box-row");
    const statusText = element("strong", `Phiếu ${ticketId}`);
    const refreshBtn = element("button", "Cập nhật trạng thái", "quiet-button");
    refreshBtn.type = "button";
    const detail = element("div", "Đang chờ xử lý…", "muted");
    refreshBtn.addEventListener("click", async () => {
      refreshBtn.disabled = true;
      try {
        const { ticket } = await apiRequest(
          `/api/tickets/${encodeURIComponent(ticketId)}?customer_id=${encodeURIComponent(customerSelect.value)}`,
        );
        const parts = [`Trạng thái: ${ticket.status}`];
        if (ticket.decided_by) parts.push(`Nhân viên: ${ticket.decided_by}`);
        if (ticket.decision_note) parts.push(`Ghi chú: ${ticket.decision_note}`);
        if (ticket.staff_reply) parts.push(`Phản hồi: ${ticket.staff_reply}`);
        detail.textContent = parts.join(" · ");
      } catch (error) {
        detail.textContent = error.message;
      } finally {
        refreshBtn.disabled = false;
      }
    });
    row.append(statusText, refreshBtn);
    box.append(row, detail);
    message.append(box);
  }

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
    const { runs, output, download_text, warning } = await apiRequest("/api/samples", {
      method: "POST",
      body: { mode: modelMode.value },
    });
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

staffButton.addEventListener("click", () => {
  showPanel("staff");
  if (staffTokenInput.value.trim()) loadStaffQueue();
});

customerSelect.addEventListener("change", () => {
  pendingLookup = null;
  updateSessionLabel();
});

newSessionBtn.addEventListener("click", () => {
  sessionSeq += 1;
  sessionId = `s${sessionSeq}`;
  pendingLookup = null;
  transcript.replaceChildren(initialMessage.cloneNode(true));
  runsByPanel.chat = [];
  updateSessionLabel();
  renderLog();
  clearChat.disabled = true;
  questionInput.focus();
});

byId("chat-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const question = questionInput.value.trim();
  if (busy || !question) return;
  const payload = {
    customer_id: customerSelect.value,
    session_id: sessionId,
    question,
    mode: modelMode.value,
    use_tools: useTools.checked,
    pending_lookup: pendingLookup,
  };
  addMessage(`Bạn (${customerSelect.value})`, question, { isUser: true });
  questionInput.value = "";
  setBusy(true);
  try {
    const { run } = await apiRequest("/api/chat", { method: "POST", body: payload });
    pendingLookup = run.pending_lookup;
    runsByPanel.chat = [run];
    addMessage("SAL", run.answer, { citations: run.citations || [], ticketId: run.ticket_id });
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

function staffHeaders() {
  return { "X-Staff-Token": staffTokenInput.value.trim() };
}

async function loadStaffQueue() {
  staffStatus.classList.remove("error");
  staffStatus.textContent = "Đang tải hàng chờ…";
  try {
    const data = await apiRequest("/api/staff/queue", { headers: staffHeaders() });
    renderApprovals(data.approvals || []);
    renderSupport(data.support || []);
    staffStatus.textContent = `Đã tải: ${(data.approvals || []).length} chờ duyệt, ${(data.support || []).length} cần hỗ trợ.`;
  } catch (error) {
    staffStatus.textContent = error.message;
    staffStatus.classList.add("error");
  }
}

function renderApprovals(items) {
  approvalList.replaceChildren();
  if (!items.length) {
    approvalList.append(element("p", "Không có phiếu chờ duyệt.", "muted"));
    return;
  }
  items.forEach((ticket) => {
    const card = element("article", undefined, "queue-card");
    const amount = ticket.amount_vnd ? `${ticket.amount_vnd.toLocaleString("vi-VN")} đ` : "—";
    card.append(
      element("strong", `${ticket.ticket_id} · ${ticket.kind.toUpperCase()} · ${ticket.order_id || "—"} (${ticket.sku || "—"})`),
      element("p", `Khách: ${ticket.customer_id} · Giá trị: ${amount}`),
      element("p", `Lý do: ${ticket.reason || ticket.summary}`),
      element("small", `Căn cứ: ${(ticket.citation_ids || []).join(", ") || "—"}`, "muted"),
    );
    const actions = element("div", undefined, "queue-actions");
    const approveBtn = element("button", "Duyệt", "approve-btn");
    const rejectBtn = element("button", "Từ chối", "reject-btn");
    approveBtn.type = "button";
    rejectBtn.type = "button";
    const handle = async (decision) => {
      approveBtn.disabled = true;
      rejectBtn.disabled = true;
      try {
        await apiRequest(`/api/staff/tickets/${encodeURIComponent(ticket.ticket_id)}/decision`, {
          method: "POST",
          headers: staffHeaders(),
          body: { decision, staff_name: staffNameInput.value.trim() || "NV01", note: `Xử lý trên web (${decision})` },
        });
        await loadStaffQueue();
      } catch (error) {
        staffStatus.textContent = error.message;
        staffStatus.classList.add("error");
      }
    };
    approveBtn.addEventListener("click", () => handle("approve"));
    rejectBtn.addEventListener("click", () => handle("reject"));
    actions.append(approveBtn, rejectBtn);
    card.append(actions);
    approvalList.append(card);
  });
}

function renderSupport(items) {
  supportList.replaceChildren();
  if (!items.length) {
    supportList.append(element("p", "Không có ca cần hỗ trợ.", "muted"));
    return;
  }
  items.forEach((ticket) => {
    const card = element("article", undefined, "queue-card");
    card.append(
      element("strong", `${ticket.ticket_id} · Khách ${ticket.customer_id}`),
      element("p", ticket.summary),
      element("small", `Lý do chuyển: ${ticket.reason || "—"}`, "muted"),
    );
    const evidence = ticket.evidence && ticket.evidence[0];
    if (evidence && evidence.draft) {
      card.append(
        element("p", `Bản nháp bị chặn: ${evidence.draft}`, "muted"),
        element("small", `Căn cứ: ${(evidence.chunk_ids || []).join(", ") || "—"}`, "muted"),
      );
    }
    const input = element("input");
    input.type = "text";
    input.placeholder = "Nhập phản hồi cho khách…";
    const sendBtn = element("button", "Gửi phản hồi", "send-button");
    sendBtn.type = "button";
    sendBtn.addEventListener("click", async () => {
      const text = input.value.trim();
      if (!text) return;
      sendBtn.disabled = true;
      try {
        await apiRequest(`/api/staff/tickets/${encodeURIComponent(ticket.ticket_id)}/reply`, {
          method: "POST",
          headers: staffHeaders(),
          body: { text, staff_name: staffNameInput.value.trim() || "NV01" },
        });
        await loadStaffQueue();
      } catch (error) {
        staffStatus.textContent = error.message;
        staffStatus.classList.add("error");
        sendBtn.disabled = false;
      }
    });
    const actions = element("div", undefined, "queue-actions");
    actions.append(input, sendBtn);
    card.append(actions);
    supportList.append(card);
  });
}

refreshQueueBtn.addEventListener("click", loadStaffQueue);
updateSessionLabel();
