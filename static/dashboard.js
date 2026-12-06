const state = {
  cases: [],
  selectedCaseId: null,
  caseType: "",
  reviewStatus: "",
  page: 0,
  pageSize: 50,
  filteredTotal: 0,
  aiEvaluatingCaseId: null,
  aiReviewMessageCaseId: null,
  aiReviewMessage: "",
};

const rowsElement = document.getElementById("caseRows");
const detailsEmpty = document.getElementById("detailsEmpty");
const detailsContent = document.getElementById("detailsContent");
const viewDetailsButton = document.getElementById("viewDetailsButton");
const pageNotice = document.getElementById("pageNotice");
const chatWindow = document.getElementById("chatWindow");
const chatInput = document.getElementById("chatInput");
const chatLauncherInput = document.getElementById("chatLauncherInput");
let chatConversationId = null;

function makeElement(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function addCell(row, content) {
  const cell = document.createElement("td");
  if (content instanceof Node) cell.append(content);
  else cell.textContent = content;
  row.append(cell);
  return cell;
}

function statusLabel(status) {
  if (!status) return "Not recorded";
  return status.toLowerCase().replace(/_/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function statusBadge(status) {
  const normalized = String(status || "unknown").toLowerCase().replace(/_/g, "-");
  return makeElement("span", `badge badge-${normalized}`, statusLabel(status));
}

function dateLabel(value, includeTime = false) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString([], includeTime
    ? { dateStyle: "medium", timeStyle: "short" }
    : { dateStyle: "medium" });
}

function queryUrl() {
  const query = new URLSearchParams({
    page: String(state.page),
    case_type: state.caseType,
    review_status: state.reviewStatus,
  });
  return `/api/cases?${query.toString()}`;
}

function renderRows() {
  rowsElement.replaceChildren();
  document.getElementById("emptyQueue").hidden = state.cases.length > 0;
  if (!state.cases.length) {
    const row = document.createElement("tr");
    const cell = makeElement("td", "table-empty", "No cases match these filters.");
    cell.colSpan = 6;
    row.append(cell);
    rowsElement.append(row);
    return;
  }

  for (const record of state.cases) {
    const row = document.createElement("tr");
    row.dataset.caseId = record.case_id;
    if (record.case_id === state.selectedCaseId) row.classList.add("selected");

    const caseCell = document.createElement("td");
    const caseButton = makeElement("button", "case-link", record.case_id);
    caseButton.type = "button";
    caseButton.dataset.selectCase = record.case_id;
    caseCell.append(
      caseButton,
      makeElement("span", "order-id", record.order_id || "No order ID"),
    );
    row.append(caseCell);

    const typeCell = document.createElement("td");
    typeCell.append(
      makeElement("span", "product-name", statusLabel(record.case_type)),
      makeElement("span", "issue-name", record.product || "Product not linked"),
    );
    row.append(typeCell);

    const issueCell = document.createElement("td");
    issueCell.append(
      makeElement("span", "product-name", statusLabel(record.issue_type)),
      statusBadge(record.evidence_status),
    );
    row.append(issueCell);

    addCell(row, dateLabel(record.received_at, true));
    addCell(row, statusBadge(record.review_status));

    const reviewCell = document.createElement("td");
    if (record.review_id) {
      reviewCell.append(
        statusBadge(record.decision),
        makeElement(
          "span",
          "order-id",
          `${record.reviewer_role || "Reviewer"} · ${dateLabel(record.reviewed_at, true)}`,
        ),
      );
    } else {
      reviewCell.textContent = "No review yet";
    }
    row.append(reviewCell);
    rowsElement.append(row);
  }
}

function renderSummary(summary) {
  const statuses = summary.review_statuses || {};
  document.getElementById("activeCount").textContent = Number(summary.total || 0).toLocaleString();
  document.getElementById("openCount").textContent = Number(statuses.PENDING || 0).toLocaleString();
  document.getElementById("needsInfoCount").textContent = Number(statuses.APPROVED || 0).toLocaleString();
  document.getElementById("blockedCount").textContent = Number(statuses.REJECTED || 0).toLocaleString();
  document.getElementById("queueTotal").textContent = Number(summary.total || 0).toLocaleString();

  const typeFilter = document.getElementById("typeFilter");
  const selectedType = typeFilter.value;
  typeFilter.replaceChildren(new Option("All types", ""));
  for (const item of summary.case_types || []) {
    typeFilter.add(new Option(`${statusLabel(item.case_type)} (${Number(item.count).toLocaleString()})`, item.case_type));
  }
  typeFilter.value = selectedType;
}

function renderSource(payload) {
  document.getElementById("dataSourceLabel").textContent = `Unity Catalog · ${payload.source}`;
  const freshness = payload.freshness || {};
  const banner = document.querySelector(".source-banner");
  const indicator = document.getElementById("sourceIndicator");
  banner.classList.toggle("stale", Boolean(freshness.stale));
  indicator.classList.toggle("stale", Boolean(freshness.stale));
  if (freshness.latest_extract) {
    const latest = dateLabel(freshness.latest_extract, true);
    const staleText = freshness.stale
      ? `Stale extract · latest ${latest} · check validation rule VR-008`
      : `Latest extract ${latest}`;
    document.getElementById("freshnessLabel").textContent = staleText;
  } else {
    document.getElementById("freshnessLabel").textContent = "No extract timestamp is available.";
  }

  const rules = payload.validation_rules || [];
  document.getElementById("ruleCount").textContent = String(rules.length);
  const ruleList = document.getElementById("ruleList");
  ruleList.replaceChildren();
  for (const rule of rules) {
    const item = document.createElement("li");
    item.append(
      makeElement("strong", "", `${rule.rule_id} · ${rule.rule_type}`),
      document.createTextNode(`${rule.condition_text} · Route: ${rule.failure_route}`),
    );
    ruleList.append(item);
  }
}

function renderPagination(payload) {
  const pagination = payload.pagination || {};
  state.pageSize = Number(pagination.limit || 50);
  state.filteredTotal = Number(pagination.filtered_total || 0);
  const start = state.filteredTotal ? Number(pagination.offset || 0) + 1 : 0;
  const end = Math.min(Number(pagination.offset || 0) + state.cases.length, state.filteredTotal);
  document.getElementById("pageSummary").textContent =
    `Showing ${start.toLocaleString()}–${end.toLocaleString()} of ${state.filteredTotal.toLocaleString()} matching cases`;
  document.getElementById("previousPage").disabled = state.page === 0;
  document.getElementById("nextPage").disabled = end >= state.filteredTotal;
}

function setCases(payload) {
  state.cases = payload.cases || [];
  state.page = Number(payload.page || 0);
  renderSummary(payload.summary || {});
  renderSource(payload);
  renderRows();
  renderPagination(payload);

  if (payload.last_refreshed) {
    document.getElementById("lastRefreshed").textContent =
      `Last refreshed ${new Date(payload.last_refreshed).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
  }

  if (state.selectedCaseId) {
    const selected = state.cases.find((record) => record.case_id === state.selectedCaseId);
    if (selected) {
      if (!detailsContent.hidden) openCaseDetails();
    } else {
      state.selectedCaseId = null;
      viewDetailsButton.disabled = true;
      document.getElementById("selectionNote").textContent = "Select a row for case and review details";
      detailsContent.hidden = true;
      detailsEmpty.hidden = false;
    }
  }
}

function showNotice(message, isError = false) {
  pageNotice.textContent = message;
  pageNotice.classList.toggle("error", isError);
}

async function loadCases() {
  try {
    const response = await fetch(queryUrl());
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Could not load cases.");
    setCases(payload);
    showNotice("");
  } catch (error) {
    showNotice(error.message, true);
    rowsElement.replaceChildren();
    const row = document.createElement("tr");
    const cell = makeElement("td", "table-empty", error.message);
    cell.colSpan = 6;
    row.append(cell);
    rowsElement.append(row);
  }
}

async function refreshCases() {
  const button = document.getElementById("refreshButton");
  const label = document.getElementById("refreshLabel");
  button.disabled = true;
  button.classList.add("is-refreshing");
  label.textContent = "Refreshing…";
  showNotice("Refreshing the case and review tables from Databricks.");
  try {
    const response = await fetch(`/api/refresh?${new URLSearchParams({
      page: "0",
      case_type: state.caseType,
      review_status: state.reviewStatus,
    })}`, { method: "POST" });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Could not refresh the catalog tables.");
    state.page = 0;
    setCases(payload);
    const stale = payload.freshness && payload.freshness.stale;
    showNotice(
      stale
        ? "Refresh complete, but the latest source extract is older than 24 hours (validation rule VR-008)."
        : "Refresh complete. Cases, issues, orders, and latest human reviews are current.",
      Boolean(stale),
    );
  } catch (error) {
    showNotice(error.message, true);
  } finally {
    button.disabled = false;
    button.classList.remove("is-refreshing");
    label.textContent = "Refresh cases";
  }
}

function selectCase(caseId) {
  const detailsAreOpen = !detailsContent.hidden;
  state.selectedCaseId = caseId;
  viewDetailsButton.disabled = false;
  document.getElementById("selectionNote").textContent = `${caseId} selected`;
  renderRows();
  if (detailsAreOpen) openCaseDetails();
}

function addDetailSection(container, label, value) {
  container.append(makeElement("p", "detail-label", label));
  container.append(makeElement("p", "detail-value", value || "Not recorded"));
}

function openCaseDetails() {
  const record = state.cases.find((item) => item.case_id === state.selectedCaseId);
  if (!record) return;
  detailsContent.replaceChildren();

  const heading = makeElement("div", "detail-heading");
  const headingText = document.createElement("div");
  headingText.append(
    makeElement("h3", "", record.case_id),
    makeElement("span", "", record.order_id || "No order linked"),
  );
  const closeButton = makeElement("button", "detail-close", "×");
  closeButton.type = "button";
  closeButton.setAttribute("aria-label", "Close case details");
  closeButton.addEventListener("click", closeCaseDetails);
  heading.append(headingText, closeButton);
  detailsContent.append(heading);

  if (record.review_status === "PENDING") {
    const isEvaluating = state.aiEvaluatingCaseId === record.case_id;
    const hasReview = Boolean(record.ai_review_status);
    const evaluateButton = makeElement(
      "button",
      "ai-review-button",
      isEvaluating
        ? "⏳ Evaluating…"
        : hasReview
          ? "🤖 Re-evaluate with AI"
          : "🤖 Evaluate with AI",
    );
    evaluateButton.type = "button";
    evaluateButton.disabled = isEvaluating;
    evaluateButton.addEventListener("click", () => evaluateCase(record.case_id));
    detailsContent.append(evaluateButton);

    if (state.aiReviewMessageCaseId === record.case_id && state.aiReviewMessage) {
      detailsContent.append(
        makeElement("p", "ai-review-notice", state.aiReviewMessage),
      );
    }
  }

  if (record.ai_review_status) {
    const result = makeElement("section", "ai-review-result");
    addDetailSection(result, "AI review status", statusLabel(record.ai_review_status));
    addDetailSection(result, "AI draft reply", record.ai_draft_reply);
    addDetailSection(
      result,
      "Policy evidence",
      record.ai_evidence_refs && record.ai_evidence_refs.length
        ? record.ai_evidence_refs.join(", ")
        : "None",
    );
    addDetailSection(
      result,
      "Missing information",
      record.ai_missing_information && record.ai_missing_information.length
        ? record.ai_missing_information.join(", ")
        : "None",
    );
    addDetailSection(result, "Model", record.ai_model);
    addDetailSection(result, "Evaluated at", dateLabel(record.ai_evaluated_at, true));
    detailsContent.append(result);
  }

  const facts = makeElement("div", "detail-facts");
  for (const [label, value] of [
    ["Case type", statusLabel(record.case_type)],
    ["Review status", statusLabel(record.review_status)],
    ["Received", dateLabel(record.received_at, true)],
    ["Latest review", record.decision ? statusLabel(record.decision) : "No review yet"],
    ["Product", record.product],
    ["Order date", dateLabel(record.order_date)],
    ["Delivery date", dateLabel(record.delivery_date)],
    ["Payment status", statusLabel(record.payment_status)],
    ["Evidence status", statusLabel(record.evidence_status)],
    ["Reviewer", record.reviewer_role],
    ["Reviewed at", dateLabel(record.reviewed_at, true)],
    ["Triggered rule", record.triggered_rule_id],
  ]) {
    const fact = makeElement("div", "detail-fact");
    fact.append(makeElement("small", "", label), makeElement("span", "", value || "Not recorded"));
    facts.append(fact);
  }
  detailsContent.append(facts);
  addDetailSection(detailsContent, "Issue", record.issue_type);
  addDetailSection(detailsContent, "Issue details", record.issue_details);
  addDetailSection(detailsContent, "Customer question", record.customer_question);
  addDetailSection(detailsContent, "Reported delivery date", dateLabel(record.reported_delivery_date));
  addDetailSection(detailsContent, "Order delivery date", dateLabel(record.delivery_date));
  addDetailSection(detailsContent, "Human review reason", record.decision_reason);
  detailsEmpty.hidden = true;
  detailsContent.hidden = false;
}

async function evaluateCase(caseId) {
  state.aiEvaluatingCaseId = caseId;
  state.aiReviewMessageCaseId = caseId;
  state.aiReviewMessage = "Running the configured model and saving the review…";
  if (state.selectedCaseId === caseId) openCaseDetails();

  try {
    const response = await fetch(
      `/api/cases/${encodeURIComponent(caseId)}/ai-review`,
      { method: "POST" },
    );
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "AI evaluation failed.");
    if (payload.case_id !== caseId || !payload.ai_review) {
      throw new Error("The AI review response was incomplete.");
    }

    const record = state.cases.find((item) => item.case_id === caseId);
    if (record) {
      record.ai_review_status = payload.ai_review.review_status;
      record.ai_draft_reply = payload.ai_review.draft_reply;
      record.ai_evidence_refs = payload.ai_review.evidence_refs;
      record.ai_missing_information = payload.ai_review.missing_information;
      record.ai_model = payload.ai_review.model;
      record.ai_evaluated_at = payload.ai_review.evaluated_at;
      record.ai_source_fingerprint = payload.ai_review.source_fingerprint;
    }
    state.aiReviewMessage = "AI evaluation saved. A human must review the draft.";
    showNotice(state.aiReviewMessage);
  } catch (error) {
    state.aiReviewMessage = error.message;
    showNotice(error.message, true);
  } finally {
    state.aiEvaluatingCaseId = null;
    if (state.selectedCaseId === caseId) openCaseDetails();
  }
}

function closeCaseDetails() {
  detailsContent.hidden = true;
  detailsEmpty.hidden = false;
}

function openChat(prefill = "") {
  chatWindow.hidden = false;
  if (prefill) chatInput.value = prefill;
  chatInput.focus();
}

function appendInlineMarkdown(parent, text) {
  const pattern = /\\*\[([^\]]+)\]\((https?:\/\/[^\s)]+)\\*\)|\*\*(.+?)\*\*|`([^`]+)`/g;
  let lastIndex = 0;
  let match;
  while ((match = pattern.exec(text))) {
    parent.append(document.createTextNode(text.slice(lastIndex, match.index)));
    if (match[2] !== undefined) {
      const href = match[2].replace(/\\+$/, "");
      try {
        const url = new URL(href);
        if (url.protocol === "http:" || url.protocol === "https:") {
          const link = makeElement("a", "", match[1]);
          link.href = url.href;
          link.target = "_blank";
          link.rel = "noopener noreferrer";
          parent.append(link);
        } else {
          parent.append(document.createTextNode(match[0]));
        }
      } catch {
        parent.append(document.createTextNode(match[0]));
      }
    } else if (match[3] !== undefined) {
      parent.append(makeElement("strong", "", match[3]));
    } else {
      parent.append(makeElement("code", "", match[4]));
    }
    lastIndex = pattern.lastIndex;
  }
  parent.append(document.createTextNode(text.slice(lastIndex)));
}

function markdownTableCells(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => cell.trim());
}

function isMarkdownTableDivider(line) {
  const cells = markdownTableCells(line);
  return cells.length > 1 && cells.every((cell) => /^:?-{3,}:?$/.test(cell));
}

function renderAssistantMarkdown(container, text) {
  container.replaceChildren();
  const lines = String(text).replace(/\r\n?/g, "\n").split("\n");
  let paragraph = [];
  let list = null;

  function flushParagraph() {
    if (!paragraph.length) return;
    const block = document.createElement("p");
    appendInlineMarkdown(block, paragraph.join(" "));
    container.append(block);
    paragraph = [];
  }

  function flushList() {
    list = null;
  }

  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    const heading = line.match(/^\s{0,3}(#{1,4})\s+(.+?)\s*#*\s*$/);
    const listItem = line.match(/^\s*([-*+]|\d+[.)])\s+(.+)$/);

    if (!line.trim()) {
      flushParagraph();
      flushList();
      continue;
    }

    if (heading) {
      flushParagraph();
      flushList();
      const headingElement = document.createElement(heading[1].length <= 2 ? "h3" : "h4");
      appendInlineMarkdown(headingElement, heading[2]);
      container.append(headingElement);
      continue;
    }

    if (index + 1 < lines.length && isMarkdownTableDivider(lines[index + 1])) {
      flushParagraph();
      flushList();
      const table = makeElement("table", "chat-response-table");
      const header = document.createElement("thead");
      const headerRow = document.createElement("tr");
      for (const cellText of markdownTableCells(line)) {
        const cell = document.createElement("th");
        appendInlineMarkdown(cell, cellText);
        headerRow.append(cell);
      }
      header.append(headerRow);
      table.append(header);
      const body = document.createElement("tbody");
      index += 2;
      while (index < lines.length && lines[index].includes("|")) {
        const row = document.createElement("tr");
        for (const cellText of markdownTableCells(lines[index])) {
          const cell = document.createElement("td");
          appendInlineMarkdown(cell, cellText);
          row.append(cell);
        }
        body.append(row);
        index += 1;
      }
      table.append(body);
      container.append(table);
      index -= 1;
      continue;
    }

    if (listItem) {
      flushParagraph();
      const listType = /^\d/.test(listItem[1]) ? "ol" : "ul";
      if (!list || list.tagName.toLowerCase() !== listType) {
        flushList();
        list = document.createElement(listType);
        container.append(list);
      }
      const item = document.createElement("li");
      appendInlineMarkdown(item, listItem[2]);
      list.append(item);
      continue;
    }

    flushList();
    paragraph.push(line);
  }
  flushParagraph();
}

function addChatMessage(text, role) {
  const message = makeElement("div", `chat-message ${role === "user" ? "user-message" : "assistant-message"}`);
  if (role !== "user") message.append(makeElement("span", "message-avatar", "✦"));
  const body = makeElement(role === "user" ? "p" : "div", "message-body");
  if (role === "user") body.textContent = text;
  else renderAssistantMarkdown(body, text);
  message.append(body);
  document.getElementById("chatMessages").append(message);
  message.scrollIntoView({ block: "end", behavior: "smooth" });
  return message;
}

async function sendChatMessage(event) {
  event.preventDefault();
  const message = chatInput.value.trim();
  if (!message) return;
  addChatMessage(message, "user");
  chatInput.value = "";
  const pending = addChatMessage("", "assistant");
  const pendingBody = pending.querySelector(".message-body");
  pendingBody.classList.add("chat-loading");
  pendingBody.setAttribute("role", "status");
  pendingBody.setAttribute("aria-label", "Checking with Genie");
  for (let index = 0; index < 2; index += 1) {
    const shimmerLine = makeElement("span", "shimmer-line");
    shimmerLine.setAttribute("aria-hidden", "true");
    pendingBody.append(shimmerLine);
  }
  pendingBody.lastElementChild.classList.add("short");
  document.querySelector(".send-button").disabled = true;
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message,
        conversation_id: chatConversationId,
      }),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Genie could not answer.");
    chatConversationId = payload.conversation_id || chatConversationId;
    pendingBody.classList.remove("chat-loading");
    pendingBody.removeAttribute("role");
    pendingBody.removeAttribute("aria-label");
    renderAssistantMarkdown(
      pendingBody,
      payload.answer || "Genie returned an empty response.",
    );
  } catch (error) {
    pendingBody.classList.remove("chat-loading");
    pendingBody.removeAttribute("role");
    pendingBody.removeAttribute("aria-label");
    pendingBody.textContent = error.message || "Could not reach the Genie service.";
  } finally {
    document.querySelector(".send-button").disabled = false;
  }
}

document.getElementById("refreshButton").addEventListener("click", refreshCases);
document.getElementById("typeFilter").addEventListener("change", (event) => {
  state.caseType = event.target.value;
  state.page = 0;
  loadCases();
});
document.getElementById("reviewFilter").addEventListener("change", (event) => {
  state.reviewStatus = event.target.value;
  state.page = 0;
  loadCases();
});
document.getElementById("previousPage").addEventListener("click", () => {
  if (state.page > 0) {
    state.page -= 1;
    loadCases();
  }
});
document.getElementById("nextPage").addEventListener("click", () => {
  if ((state.page + 1) * state.pageSize < state.filteredTotal) {
    state.page += 1;
    loadCases();
  }
});
rowsElement.addEventListener("click", (event) => {
  const button = event.target.closest("[data-select-case]");
  const row = event.target.closest("tr[data-case-id]");
  if (button) selectCase(button.dataset.selectCase);
  else if (row) selectCase(row.dataset.caseId);
});
viewDetailsButton.addEventListener("click", openCaseDetails);
document.getElementById("openChat").addEventListener("click", () => openChat(chatLauncherInput.value));
chatLauncherInput.addEventListener("focus", () => openChat(chatLauncherInput.value));
chatLauncherInput.addEventListener("input", () => {
  if (chatWindow.hidden) openChat();
  chatInput.value = chatLauncherInput.value;
});
chatLauncherInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    openChat(chatLauncherInput.value);
    chatLauncherInput.value = "";
  }
});
document.getElementById("closeChat").addEventListener("click", () => {
  chatWindow.hidden = true;
});
document.getElementById("chatForm").addEventListener("submit", sendChatMessage);
chatInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    document.getElementById("chatForm").requestSubmit();
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") chatWindow.hidden = true;
});

loadCases();
