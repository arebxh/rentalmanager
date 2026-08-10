import { apiConfig, rentalApi } from "./api.js";

const state = {
  admin: null,
  dashboard: null,
  tenants: [],
  payments: [],
  deposits: [],
  leases: [],
  messages: [],
};

const elements = {
  loginView: document.querySelector("#loginView"),
  appView: document.querySelector("#appView"),
  loginForm: document.querySelector("#loginForm"),
  loginMessage: document.querySelector("#loginMessage"),
  adminEmail: document.querySelector("#adminEmail"),
  refreshButton: document.querySelector("#refreshButton"),
  logoutButton: document.querySelector("#logoutButton"),
  resetDemoButton: document.querySelector("#resetDemoButton"),
  resetDemoStatus: document.querySelector("#resetDemoStatus"),
  dashboardMetrics: document.querySelector("#dashboardMetrics"),
  totalRevenue: document.querySelector("#totalRevenue"),
  occupancyRate: document.querySelector("#occupancyRate"),
  outstandingRent: document.querySelector("#outstandingRent"),
  pendingPayments: document.querySelector("#pendingPayments"),
  generateRemindersButton: document.querySelector("#generateRemindersButton"),
  generateRemindersButtonAlt: document.querySelector("#generateRemindersButtonAlt"),
  reminderStatus: document.querySelector("#reminderStatus"),
  testReminderForm: document.querySelector("#testReminderForm"),
  testReminderRecipient: document.querySelector("#testReminderRecipient"),
  testReminderStatus: document.querySelector("#testReminderStatus"),
  tenantsList: document.querySelector("#tenantsList"),
  tenantSearch: document.querySelector("#tenantSearch"),
  tenantForm: document.querySelector("#tenantForm"),
  rentPaymentsList: document.querySelector("#rentPaymentsList"),
  incomeCsvLink: document.querySelector("#incomeCsvLink"),
  depositTotal: document.querySelector("#depositTotal"),
  depositMeta: document.querySelector("#depositMeta"),
  depositsList: document.querySelector("#depositsList"),
  leasesList: document.querySelector("#leasesList"),
  leaseUploadForm: document.querySelector("#leaseUploadForm"),
  leaseTenantSelect: document.querySelector("#leaseTenantSelect"),
  messagesList: document.querySelector("#messagesList"),
};

const currentMonth = new Date().toISOString().slice(0, 7);

function money(value) {
  return Number(value || 0).toLocaleString(undefined, {
    style: "currency",
    currency: "USD",
  });
}

function dateLabel(value) {
  if (!value) return "No date";
  const date = new Date(`${value}T00:00:00`);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

function initials(name = "") {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0].toUpperCase())
    .join("") || "BL";
}

function statusClass(status = "") {
  if (["paid", "active"].includes(status)) return "status-good";
  if (["late", "unpaid", "pending"].includes(status)) return "status-warn";
  return "status-neutral";
}

function showAuthenticated(admin) {
  state.admin = admin;
  elements.adminEmail.textContent = admin.email;
  elements.loginView.hidden = true;
  elements.appView.hidden = false;
}

function showLoggedOut() {
  state.admin = null;
  elements.loginView.hidden = false;
  elements.appView.hidden = true;
}

async function loadAll() {
  const [dashboard, tenants, payments, deposits, leases, messages] = await Promise.all([
    rentalApi.dashboard(currentMonth),
    rentalApi.tenants(),
    rentalApi.rentPayments(),
    rentalApi.deposits(),
    rentalApi.leases(),
    rentalApi.messages(),
  ]);

  Object.assign(state, { dashboard, tenants, payments, deposits, leases, messages });
  renderAll();
}

function renderAll() {
  renderDashboard();
  renderTenants();
  renderRentPayments();
  renderLeasesAndDeposits();
  renderMessages();
  elements.incomeCsvLink.href = rentalApi.monthlyIncomeCsvUrl(currentMonth);
}

function renderDashboard() {
  const data = state.dashboard;
  if (!data) return;
  const occupied = Number(data.properties?.occupied || 0);
  const vacant = Number(data.properties?.vacant || 0);
  const occupancy = occupied + vacant > 0 ? Math.round((occupied / (occupied + vacant)) * 100) : 0;

  elements.totalRevenue.textContent = money(data.rent_collected);
  elements.occupancyRate.textContent = `${occupancy}%`;
  elements.outstandingRent.textContent = money(data.rent_outstanding);
  elements.dashboardMetrics.innerHTML = [
    ["Expected", money(data.total_rent_expected), "home_work"],
    ["Collected", money(data.rent_collected), "payments"],
    ["Outstanding", money(data.rent_outstanding), "pending_actions"],
    ["Unpaid/Late", data.unpaid_or_late_count, "warning"],
    ["Deposits Pending", data.deposits_pending?.length || 0, "account_balance_wallet"],
  ].map(([label, value, icon]) => `
    <article class="metric-card glass-card">
      <span class="material-symbols-outlined">${icon}</span>
      <p>${label}</p>
      <strong>${value}</strong>
    </article>
  `).join("");

  elements.pendingPayments.innerHTML = (data.unpaid_or_late || []).map((payment) => `
    <article class="data-card glass-card">
      <div class="avatar">${initials(payment.tenant_name)}</div>
      <div class="card-main">
        <h3>${payment.tenant_name}</h3>
        <p>${payment.unit_number || "No unit"} · Due ${dateLabel(payment.due_date)}</p>
      </div>
      <div class="card-side">
        <strong>${money(payment.amount_due)}</strong>
        <span class="pill ${statusClass(payment.status)}">${payment.status}</span>
      </div>
    </article>
  `).join("") || emptyState("No pending payments for this month.");
}

function renderTenants() {
  const search = elements.tenantSearch.value.trim().toLowerCase();
  const rows = state.tenants.filter((tenant) => {
    const text = `${tenant.name} ${tenant.email || ""} ${tenant.unit_number || ""}`.toLowerCase();
    return text.includes(search);
  });

  elements.tenantsList.innerHTML = rows.map((tenant) => `
    <article class="data-card glass-card">
      <div class="avatar">${initials(tenant.name)}</div>
      <div class="card-main">
        <h3>${tenant.name}</h3>
        <p>${tenant.unit_number || tenant.property_address || "No unit"} · ${money(tenant.rent_amount)} rent</p>
        <p>Lease ${dateLabel(tenant.lease_start_date)} to ${dateLabel(tenant.lease_end_date)}</p>
      </div>
      <div class="card-side">
        <span class="pill ${statusClass(tenant.status)}">${tenant.status}</span>
        <a href="mailto:${tenant.email || ""}" class="text-link">${tenant.email || "No email"}</a>
      </div>
    </article>
  `).join("") || emptyState("No tenants found.");

  elements.leaseTenantSelect.innerHTML = state.tenants.map((tenant) => `
    <option value="${tenant.id}">${tenant.name} ${tenant.unit_number ? `(${tenant.unit_number})` : ""}</option>
  `).join("");
}

function renderRentPayments() {
  elements.rentPaymentsList.innerHTML = state.payments.map((payment) => `
    <article class="data-card glass-card">
      <div class="avatar">${initials(payment.tenant_name)}</div>
      <div class="card-main">
        <h3>${payment.tenant_name}</h3>
        <p>${payment.rent_month} · ${payment.unit_number || "No unit"} · Due ${dateLabel(payment.due_date)}</p>
        <p>${payment.payment_method || "No method"} ${payment.payment_date ? `· Paid ${dateLabel(payment.payment_date)}` : ""}</p>
      </div>
      <div class="card-side">
        <strong>${money(payment.amount_paid)} / ${money(payment.amount_due)}</strong>
        <span class="pill ${statusClass(payment.status)}">${payment.status}</span>
        ${payment.status !== "paid" ? `<button class="small-button" type="button" data-mark-paid="${payment.id}">Mark paid</button>` : ""}
      </div>
    </article>
  `).join("") || emptyState("No rent payments found.");
}

function renderLeasesAndDeposits() {
  const total = state.deposits.reduce((sum, deposit) => sum + Number(deposit.amount || 0), 0);
  const pending = state.deposits.filter((deposit) => deposit.status === "pending").length;
  elements.depositTotal.textContent = money(total);
  elements.depositMeta.textContent = `${state.deposits.length} deposits tracked · ${pending} pending`;

  elements.leasesList.innerHTML = state.leases.map((lease) => `
    <article class="data-card glass-card">
      <div class="document-icon">
        <span class="material-symbols-outlined">picture_as_pdf</span>
      </div>
      <div class="card-main">
        <h3>${lease.tenant_name}</h3>
        <p>${lease.original_filename} · ${Math.ceil(Number(lease.file_size || 0) / 1024)} KB</p>
        <p>Uploaded ${lease.uploaded_at || "recently"}</p>
      </div>
      <a class="small-button" href="${rentalApi.leaseDownloadUrl(lease.id)}" target="_blank" rel="noreferrer">Download</a>
    </article>
  `).join("") || emptyState("No lease documents uploaded.");

  elements.depositsList.innerHTML = state.deposits.map((deposit) => `
    <article class="data-card glass-card">
      <div class="avatar">${initials(deposit.tenant_name)}</div>
      <div class="card-main">
        <h3>${deposit.tenant_name}</h3>
        <p>${deposit.unit_number || "No unit"} · ${deposit.notes || "No notes"}</p>
      </div>
      <div class="card-side">
        <strong>${money(deposit.amount)}</strong>
        <select data-deposit-status="${deposit.id}" aria-label="Deposit status for ${deposit.tenant_name}">
          ${["pending", "paid", "refunded", "deducted"].map((status) => `
            <option value="${status}" ${deposit.status === status ? "selected" : ""}>${status}</option>
          `).join("")}
        </select>
      </div>
    </article>
  `).join("") || emptyState("No deposits found.");
}

function renderMessages() {
  elements.messagesList.innerHTML = state.messages.map((message) => `
    <article class="data-card glass-card">
      <div class="document-icon">
        <span class="material-symbols-outlined">mail</span>
      </div>
      <div class="card-main">
        <h3>${message.subject}</h3>
        <p>${message.tenant_name || "No tenant"} · ${message.recipient || "No recipient"}</p>
        <p>${message.created_at || ""}</p>
      </div>
      <span class="pill ${statusClass(message.status)}">${message.status}</span>
    </article>
  `).join("") || emptyState("No reminder messages yet.");
}

function emptyState(text) {
  return `<div class="empty-state glass-card">${text}</div>`;
}

function testReminderMessage(result) {
  if (result.status === "sent") {
    return `Test reminder sent to ${result.recipient}.`;
  }
  if (result.status === "queued") {
    const detail = result.error ? ` ${result.error}.` : "";
    return `Test reminder queued, but no email was sent.${detail} Check the backend .env email settings and restart the backend.`;
  }
  if (result.status === "failed") {
    const detail = result.error ? ` ${result.error}` : " The email provider rejected or could not complete the request.";
    return `Test reminder failed:${detail}`;
  }
  return `Test reminder returned status "${result.status}".`;
}

function formEntries(form) {
  return Object.fromEntries(new FormData(form).entries());
}

async function markPaymentPaid(id) {
  const payment = await rentalApi.rentPayment(id);
  await rentalApi.updateRentPayment(id, {
    ...payment,
    status: "paid",
    payment_date: new Date().toISOString().slice(0, 10),
    amount_paid: payment.amount_due,
    payment_method: payment.payment_method || "Manual",
    send_acknowledgment: true,
  });
  await loadAll();
}

async function generateReminders() {
  elements.reminderStatus.textContent = "Generating reminders...";
  const result = await rentalApi.generateReminders();
  elements.reminderStatus.textContent = `Created ${result.created.length} reminder${result.created.length === 1 ? "" : "s"}; skipped ${result.skipped}.`;
  await loadAll();
}

async function resetDemoData() {
  const confirmed = window.confirm("Reset demo data? This deletes added tenants, payments, deposits, leases, and messages, then restores the original demo records.");
  if (!confirmed) return;
  elements.resetDemoStatus.textContent = "Resetting demo data...";
  try {
    const result = await rentalApi.resetDemoData();
    elements.resetDemoStatus.textContent = `${result.message}. Tenants: ${result.counts.tenants}, payments: ${result.counts.rent_payments}.`;
    await loadAll();
  } catch (error) {
    elements.resetDemoStatus.textContent = error.message;
  }
}

document.querySelectorAll(".nav-button").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelectorAll(".view").forEach((view) => view.classList.remove("active-view"));
    document.querySelector(`#${button.dataset.view}`).classList.add("active-view");
    document.querySelectorAll(".nav-button").forEach((navButton) => navButton.classList.remove("active"));
    button.classList.add("active");
  });
});

elements.loginForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  elements.loginMessage.textContent = "";
  try {
    const data = await rentalApi.login(formEntries(elements.loginForm));
    showAuthenticated(data.admin);
    elements.testReminderRecipient.value = data.admin.email;
    await loadAll();
  } catch (error) {
    elements.loginMessage.textContent = error.message;
  }
});

elements.logoutButton.addEventListener("click", async () => {
  await rentalApi.logout();
  showLoggedOut();
});

elements.refreshButton.addEventListener("click", loadAll);
elements.tenantSearch.addEventListener("input", renderTenants);
elements.resetDemoButton.addEventListener("click", resetDemoData);
elements.generateRemindersButton.addEventListener("click", generateReminders);
elements.generateRemindersButtonAlt.addEventListener("click", generateReminders);

elements.testReminderForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  elements.testReminderStatus.textContent = "Sending test reminder...";
  try {
    const result = await rentalApi.sendTestReminder(elements.testReminderRecipient.value);
    elements.testReminderStatus.textContent = testReminderMessage(result);
    await loadAll();
  } catch (error) {
    elements.testReminderStatus.textContent = error.message;
  }
});

elements.tenantForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  await rentalApi.createTenant(formEntries(elements.tenantForm));
  elements.tenantForm.reset();
  await loadAll();
});

elements.rentPaymentsList.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-mark-paid]");
  if (button) await markPaymentPaid(button.dataset.markPaid);
});

elements.depositsList.addEventListener("change", async (event) => {
  const select = event.target.closest("[data-deposit-status]");
  if (!select) return;
  const deposit = state.deposits.find((row) => String(row.id) === select.dataset.depositStatus);
  await rentalApi.updateDeposit(deposit.id, { ...deposit, status: select.value });
  await loadAll();
});

elements.leaseUploadForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  await rentalApi.uploadLease(new FormData(elements.leaseUploadForm));
  elements.leaseUploadForm.reset();
  await loadAll();
});

async function boot() {
  try {
    await rentalApi.health();
    const data = await rentalApi.me();
    if (!data.admin) {
      showLoggedOut();
      return;
    }
    showAuthenticated(data.admin);
    elements.testReminderRecipient.value = data.admin.email;
    await loadAll();
  } catch (error) {
    showLoggedOut();
    elements.loginMessage.textContent = `Backend unavailable at ${apiConfig.baseUrl}: ${error.message}`;
  }
}

boot();
