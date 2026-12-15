// Sample data, copied from frontdesk/db/seed.py (same customers, prices, and times).
// Delete this file once api.ts talks to the real backend.

import type { Appointment } from "./api";
import { addDays, isoDate } from "./dates";

export function mockAppointments(): Appointment[] {
  const today = new Date();
  // Like the seed data: the next Thursday strictly after today, and the Friday after it.
  const daysToThursday = ((4 - today.getDay() + 6) % 7) + 1;
  const thu = isoDate(addDays(today, daysToThursday));
  const fri = isoDate(addDays(today, daysToThursday + 1));

  const book = (
    id: number, customer: string, vehicle: string, services: string[],
    day: string, start: string, end: string, dollars: number,
  ): Appointment => ({
    id, customer, vehicle, services,
    start_at: `${day}T${start}:00`, end_at: `${day}T${end}:00`,
    status: "confirmed", total_cents: dollars * 100,
  });

  return [
    book(1, "Tom Reilly", "2017 Ford F-150", ["Brake pads, front axle"], thu, "09:00", "11:00", 295),
    book(2, "Sam Ortiz", "2016 Honda Accord", ["Diagnostic"], thu, "09:00", "10:00", 110),
    book(3, "Dee Park", "2019 Subaru Outback", ["State inspection"], thu, "09:00", "09:45", 50),
    book(4, "James Chen", "2018 Honda Civic", ["Diagnostic", "Brake pads, front axle"], thu, "13:00", "16:00", 370),
    book(5, "Maria Lopez", "2020 Toyota Camry", ["Wheel alignment"], fri, "10:00", "11:00", 120),
  ];
}

// First match wins, so the discount rule comes before the services it might mention.
const REPLIES: [RegExp, string][] = [
  [/discount|cheaper|% off|deal/i,
    "I can't change prices myself. The owner will follow up with you about that."],
  [/oil/i,
    "An oil change for your 2020 Camry is $70, filter included. The filter is in stock and it takes about 45 minutes."],
  [/brake|grind|squeal/i,
    "Front brake pads for your 2020 Camry come to $265: $200 labor plus $65 for the pads, which are in stock. It takes about 2 hours."],
  [/engine|warning light|noise|leak/i,
    "That needs a diagnostic first. It's $110 and takes about an hour. Any repairs would be quoted separately once we know the cause."],
];

export function mockReply(text: string): string {
  const match = REPLIES.find(([pattern]) => pattern.test(text));
  return match?.[1] ??
    "The agent isn't connected yet, so I only have a few sample answers. Try asking about an oil change, brakes, or a check engine light.";
}
