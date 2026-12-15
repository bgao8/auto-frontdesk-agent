export function addDays(d: Date, days: number): Date {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate() + days);
}

/** "YYYY-MM-DD" in local time (toISOString would shift it to UTC). */
export function isoDate(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** Monday of the week to show. On Sunday the shop is closed, so show the coming week. */
export function workWeekStart(d: Date): Date {
  return d.getDay() === 0 ? addDays(d, 1) : addDays(d, 1 - d.getDay());
}

/** Minutes since midnight, from "YYYY-MM-DDTHH:MM:SS". */
export function minutesOf(stamp: string): number {
  return Number(stamp.slice(11, 13)) * 60 + Number(stamp.slice(14, 16));
}

export function formatTime(stamp: string): string {
  return new Date(stamp).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
}
