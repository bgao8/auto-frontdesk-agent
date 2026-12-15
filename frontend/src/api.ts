// The only file that knows where data comes from. Everything here is mocked:
// to go live, replace the two function bodies with fetch() calls and set
// USING_SAMPLE_DATA to false. The components don't need to change.

import { mockAppointments, mockReply } from "./mock";

export const USING_SAMPLE_DATA = true;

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

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Send one customer message and resolve with the agent's reply.
 *  A retry reuses clientMessageId, so the backend can return the stored turn. */
export async function sendMessage(text: string, _clientMessageId: string): Promise<string> {
  await wait(900);
  return mockReply(text);
}

/** Appointments that start in [from, to), both "YYYY-MM-DD". */
export async function getAppointments(from: string, to: string): Promise<Appointment[]> {
  await wait(150);
  return mockAppointments().filter((a) => a.start_at >= from && a.start_at < to);
}
