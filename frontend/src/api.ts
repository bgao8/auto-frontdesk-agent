// The only file that talks to the backend (frontdesk/api.py).
// In dev, Vite proxies /api to it; see vite.config.ts.

export type AppointmentStatus = "pending" | "confirmed" | "cancelled" | "completed";

export interface Appointment {
  id: number;
  customer: string;
  vehicle: string | null;
  services: string[];
  /** Shop-local wall-clock time, "YYYY-MM-DDTHH:MM:SS", same as the database. */
  start_at: string;
  end_at: string;
  status: AppointmentStatus;
  total_cents: number;
}

export interface Profile {
  name: string;
  vehicles: { id: number; year: number; make: string; model: string; trim: string }[];
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init);
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return response.json();
}

function post<T>(path: string, body: unknown = {}): Promise<T> {
  return request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// One conversation per page load, created on the first message.
let conversationId: number | null = null;

/** Send one customer message and resolve with the agent's reply.
 *  A retry reuses clientMessageId, so the backend returns the stored turn instead of running it again. */
export async function sendMessage(text: string, clientMessageId: string): Promise<string> {
  conversationId ??= (await post<{ id: number }>("/conversations")).id;
  const turn = await post<{ reply: string }>(`/conversations/${conversationId}/messages`, {
    message_id: clientMessageId,
    text,
  });
  return turn.reply;
}

/** The customer this app is chatting as. */
export function getProfile(): Promise<Profile> {
  return request("/me");
}

/** Appointments that start in [from, to), both "YYYY-MM-DD". */
export function getAppointments(from: string, to: string): Promise<Appointment[]> {
  return request(`/appointments?from=${from}&to=${to}`);
}
