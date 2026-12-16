// The only file that talks to the backend (frontdesk/api.py).
// In dev, Vite proxies /api to it; see vite.config.js.

async function request(path, init) {
  const response = await fetch(`/api${path}`, init);
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return response.json();
}

function post(path, body = {}) {
  return request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// One conversation per page load, created on the first message.
let conversationId = null;

/** Send one customer message and resolve with the agent's reply.
 *  A retry reuses clientMessageId, so the backend returns the stored turn instead of running it again. */
export async function sendMessage(text, clientMessageId) {
  conversationId ??= (await post("/conversations")).id;
  const turn = await post(`/conversations/${conversationId}/messages`, {
    message_id: clientMessageId,
    text,
  });
  return turn.reply;
}

/** The customer this app is chatting as: { name, vehicles: [{ id, year, make, model, trim }] }. */
export function getProfile() {
  return request("/me");
}

/** Appointments that start in [from, to), both "YYYY-MM-DD". Resolves with { mine, busy }:
 *  mine: this customer's bookings, each { id, vehicle, services, start_at, end_at, status, total_cents }
 *        (vehicle can be null).
 *  busy: other customers' bookings as merged { start_at, end_at } ranges, with no details.
 *  Times are shop-local "YYYY-MM-DDTHH:MM:SS", same as the database. Cancelled bookings are left out. */
export function getAppointments(from, to) {
  return request(`/appointments?from=${from}&to=${to}`);
}
