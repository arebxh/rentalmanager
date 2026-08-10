const API_BASE_URL = window.BLUELEASE_API_BASE_URL || "";

async function request(path, options = {}) {
  const headers = new Headers(options.headers || {});
  const isFormData = options.body instanceof FormData;
  if (!isFormData && options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    credentials: "include",
    ...options,
    headers,
  });

  const contentType = response.headers.get("content-type") || "";
  const data = contentType.includes("application/json")
    ? await response.json()
    : await response.text();

  if (!response.ok) {
    const message = typeof data === "object" && data && data.error ? data.error : "Request failed";
    throw new Error(message);
  }

  return data;
}

export const apiConfig = {
  baseUrl: API_BASE_URL,
};

export const rentalApi = {
  health: () => request("/api/health"),
  me: () => request("/api/auth/me"),
  login: (credentials) => request("/api/auth/login", {
    method: "POST",
    body: JSON.stringify(credentials),
  }),
  logout: () => request("/api/auth/logout", {
    method: "POST",
    body: JSON.stringify({}),
  }),
  resetDemoData: () => request("/api/demo/reset", {
    method: "POST",
    body: JSON.stringify({}),
  }),
  dashboard: (month) => request(`/api/dashboard${month ? `?month=${encodeURIComponent(month)}` : ""}`),
  tenants: () => request("/api/tenants"),
  createTenant: (tenant) => request("/api/tenants", {
    method: "POST",
    body: JSON.stringify(tenant),
  }),
  rentPayments: () => request("/api/rent-payments"),
  rentPayment: (id) => request(`/api/rent-payments/${id}`),
  updateRentPayment: (id, payment) => request(`/api/rent-payments/${id}`, {
    method: "PUT",
    body: JSON.stringify(payment),
  }),
  deposits: () => request("/api/deposits"),
  updateDeposit: (id, deposit) => request(`/api/deposits/${id}`, {
    method: "PUT",
    body: JSON.stringify(deposit),
  }),
  leases: () => request("/api/leases"),
  uploadLease: (formData) => request("/api/leases", {
    method: "POST",
    body: formData,
  }),
  leaseDownloadUrl: (id) => `${API_BASE_URL}/api/leases/${id}/download`,
  generateReminders: () => request("/api/reminders/generate", {
    method: "POST",
    body: JSON.stringify({ include_overdue: true }),
  }),
  sendTestReminder: (recipient) => request("/api/reminders/test", {
    method: "POST",
    body: JSON.stringify({ recipient }),
  }),
  messages: () => request("/api/messages"),
  monthlyIncomeCsvUrl: (month) => `${API_BASE_URL}/api/reports/monthly-income.csv?month=${encodeURIComponent(month)}`,
};
