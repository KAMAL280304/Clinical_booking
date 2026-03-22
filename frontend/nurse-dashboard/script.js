/**
 * script.js – Nurse Dashboard
 * Connects to FastAPI backend for NEXT / SKIP / RECALL + auto-refresh
 */

// ── Config ────────────────────────────────────────────────────────
// Change this to your Render.com URL once deployed
const API_BASE = "http://localhost:8000";
const REFRESH_INTERVAL_MS = 5000;

// ── State ─────────────────────────────────────────────────────────
let selectedDoctorId = "";
let refreshTimer = null;
let isLoading = false;

// ── DOM refs ──────────────────────────────────────────────────────
const doctorSelect     = document.getElementById("doctor-select");
const currentToken     = document.getElementById("current-token");
const lastIssued       = document.getElementById("last-issued");
const statusBar        = document.getElementById("status-bar");
const queueBody        = document.getElementById("queue-body");

const btnNext          = document.getElementById("btn-next");
const btnSkip          = document.getElementById("btn-skip");
const btnRecall        = document.getElementById("btn-recall");
const recallSection    = document.getElementById("recall-section");
const recallInput      = document.getElementById("recall-input");
const btnRecallConfirm = document.getElementById("btn-recall-confirm");
const btnRecallCancel  = document.getElementById("btn-recall-cancel");


// ─────────────────────────────────────────────────────────────────
// Utilities
// ─────────────────────────────────────────────────────────────────

function setStatus(msg) { statusBar.textContent = msg; }

function setLoading(on) {
  isLoading = on;
  btnNext.disabled = btnSkip.disabled = btnRecall.disabled = btnRecallConfirm.disabled = on;
  setStatus(on ? "Updating..." : "Ready");
}

function showError(msg) {
  setStatus("⚠ " + msg);
  alert("Error: " + msg);
}

async function apiFetch(path, options = {}) {
  const res = await fetch(API_BASE + path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `HTTP ${res.status}`);
  }
  return res.json();
}


// ─────────────────────────────────────────────────────────────────
// Doctor Dropdown
// ─────────────────────────────────────────────────────────────────

async function loadDoctors() {
  try {
    const doctors = await apiFetch("/queue/doctors").catch(() => null);
    if (doctors && doctors.length > 0) {
      doctorSelect.innerHTML = `<option value="">-- Select Doctor --</option>`;
      doctors.forEach(doc => {
        const opt = document.createElement("option");
        opt.value = doc.doctor_id;
        opt.textContent = `${doc.doctor_id} – ${doc.name}`;
        doctorSelect.appendChild(opt);
      });
    } else {
      // Static fallback — edit to match your actual doctor IDs
      doctorSelect.innerHTML = `
        <option value="">-- Select Doctor --</option>
        <option value="DR001">DR001 – Doctor 1</option>
        <option value="DR002">DR002 – Doctor 2</option>
      `;
      setStatus("Using static doctor list");
    }
  } catch (e) {
    doctorSelect.innerHTML = `<option value="">-- Could not load --</option>`;
    setStatus("⚠ Could not load doctors");
  }
}

doctorSelect.addEventListener("change", () => {
  selectedDoctorId = doctorSelect.value;
  if (selectedDoctorId) {
    fetchQueue();
    startAutoRefresh();
  } else {
    stopAutoRefresh();
    resetDisplay();
  }
});


// ─────────────────────────────────────────────────────────────────
// Queue Fetch + Display
// ─────────────────────────────────────────────────────────────────

async function fetchQueue() {
  if (!selectedDoctorId) return;
  try {
    const data = await apiFetch(`/queue/list/${selectedDoctorId}`);
    updateDisplay(data);
  } catch (e) {
    setStatus("⚠ Refresh failed");
  }
}

function updateDisplay(data) {
  const calling = data.current_calling_token || 0;
  currentToken.textContent = calling > 0 ? `#${calling}` : "–";
  lastIssued.textContent   = `Last issued: #${data.last_token_issued || 0}`;

  const tokens = data.tokens || [];
  if (tokens.length === 0) {
    queueBody.innerHTML = `<tr><td colspan="3" class="empty-row">No tokens today.</td></tr>`;
    return;
  }

  queueBody.innerHTML = tokens.map(t => {
    const isCalling = t.token_number === calling;
    const rowClass  = isCalling ? "row-calling" : "";
    const prefix    = isCalling ? "📢 " : "";
    return `
      <tr class="${rowClass}">
        <td>${t.token_number}</td>
        <td>${prefix}${escapeHtml(t.patient_name || "–")}</td>
        <td>${statusBadge(t.status)}</td>
      </tr>`;
  }).join("");

  setStatus("Ready");
}

function statusBadge(status) {
  const map = { pending:"badge-pending", called:"badge-called", cancelled:"badge-cancelled", skipped:"badge-skipped" };
  return `<span class="badge ${map[status] || "badge-pending"}">${status}</span>`;
}

function escapeHtml(str) {
  return str.replace(/[&<>"']/g, c =>
    ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c])
  );
}

function resetDisplay() {
  currentToken.textContent = "–";
  lastIssued.textContent = "";
  queueBody.innerHTML = `<tr><td colspan="3" class="empty-row">Select a doctor to load queue.</td></tr>`;
  setStatus("Idle");
}

function startAutoRefresh() {
  stopAutoRefresh();
  refreshTimer = setInterval(fetchQueue, REFRESH_INTERVAL_MS);
}

function stopAutoRefresh() {
  if (refreshTimer) { clearInterval(refreshTimer); refreshTimer = null; }
}


// ─────────────────────────────────────────────────────────────────
// NEXT / SKIP / RECALL
// ─────────────────────────────────────────────────────────────────

async function callQueueAction(endpoint, body) {
  if (!selectedDoctorId) { alert("Please select a doctor first."); return; }
  setLoading(true);
  try {
    const result = await apiFetch(endpoint, { method: "POST", body: JSON.stringify(body) });
    setStatus(result.message || "Done");
    await fetchQueue();
  } catch (e) {
    showError(e.message);
  } finally {
    setLoading(false);
  }
}

btnNext.addEventListener("click", () =>
  callQueueAction("/queue/next", { doctor_id: selectedDoctorId })
);

btnSkip.addEventListener("click", () =>
  callQueueAction("/queue/skip", { doctor_id: selectedDoctorId })
);

// RECALL — show inline input
btnRecall.addEventListener("click", () => {
  recallSection.classList.remove("hidden");
  recallInput.value = "";
  recallInput.focus();
});

btnRecallCancel.addEventListener("click", () =>
  recallSection.classList.add("hidden")
);

btnRecallConfirm.addEventListener("click", () => {
  const tokenNum = parseInt(recallInput.value, 10);
  if (!tokenNum || tokenNum < 1) { alert("Enter a valid token number."); return; }
  recallSection.classList.add("hidden");
  callQueueAction("/queue/recall", { doctor_id: selectedDoctorId, token_number: tokenNum });
});

recallInput.addEventListener("keydown", e => {
  if (e.key === "Enter")  btnRecallConfirm.click();
  if (e.key === "Escape") btnRecallCancel.click();
});


// ─────────────────────────────────────────────────────────────────
// Init
// ─────────────────────────────────────────────────────────────────

loadDoctors();
setStatus("Select a doctor to begin");
