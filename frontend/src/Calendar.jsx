import { useEffect, useState } from "react";
import { getAppointments } from "./api";
import { addDays, formatTime, isoDate, minutesOf, workWeekStart } from "./dates";

const OPEN = 8; // first and last hour drawn
const CLOSE = 18;
const HOUR_PX = 58;
const HOURS = Array.from({ length: CLOSE - OPEN }, (_, i) => OPEN + i);

const toPx = (minutes) => ((minutes - OPEN * 60) / 60) * HOUR_PX;
const hourLabel = (h) => `${h % 12 || 12} ${h < 12 ? "AM" : "PM"}`;

/** Put overlapping bookings side by side. Each group of overlapping bookings shares one lane count.
 *  Returns [{ appt, lane, lanes }]. */
function layOut(appts) {
  const placed = [];
  let group = [];
  let laneEnds = [];
  const closeGroup = () => {
    group.forEach((p) => (p.lanes = laneEnds.length));
    placed.push(...group);
    group = [];
    laneEnds = [];
  };
  for (const appt of [...appts].sort((a, b) => a.start_at.localeCompare(b.start_at))) {
    if (laneEnds.every((end) => end <= appt.start_at)) closeGroup();
    const free = laneEnds.findIndex((end) => end <= appt.start_at);
    const lane = free === -1 ? laneEnds.length : free;
    laneEnds[lane] = appt.end_at;
    group.push({ appt, lane, lanes: 1 });
  }
  closeGroup();
  return placed;
}

export default function Calendar() {
  const [monday, setMonday] = useState(() => workWeekStart(new Date()));
  const [week, setWeek] = useState({ mine: [], busy: [] });
  const [failed, setFailed] = useState(false);
  const [selected, setSelected] = useState(null);

  useEffect(() => {
    let stale = false; // ignore a slow response for a week we've already left
    setWeek({ mine: [], busy: [] });
    setSelected(null);
    setFailed(false);
    getAppointments(isoDate(monday), isoDate(addDays(monday, 7)))
      .then((data) => { if (!stale) setWeek(data); })
      .catch(() => { if (!stale) setFailed(true); });
    return () => { stale = true; };
  }, [monday]);

  const today = isoDate(new Date());
  const days = Array.from({ length: 6 }, (_, i) => {
    const date = addDays(monday, i);
    const iso = isoDate(date);
    const onDay = (a) => a.start_at.startsWith(iso);
    return { date, iso, placed: layOut(week.mine.filter(onDay)), busy: week.busy.filter(onDay) };
  });

  // Busy days get wider columns so side-by-side bookings stay readable.
  const widths = days.map((d) => 1 + 0.85 * (Math.max(1, ...d.placed.map((p) => p.lanes)) - 1));
  const columns = `3.5rem ${widths.map((w) => `minmax(0, ${w}fr)`).join(" ")}`;

  const short = (d) => d.toLocaleDateString("en-US", { month: "short", day: "numeric" });

  return (
    <section className="calendar" aria-label="Calendar">
      <div className="calendar-bar">
        <h2>{short(monday)} – {short(addDays(monday, 5))}</h2>
        <div className="week-nav">
          <button type="button" onClick={() => setMonday(addDays(monday, -7))}>Previous</button>
          <button type="button" onClick={() => setMonday(workWeekStart(new Date()))}>This week</button>
          <button type="button" onClick={() => setMonday(addDays(monday, 7))}>Next</button>
        </div>
        <p className="details" aria-live="polite">
          {failed ? "Couldn't load bookings. Switch weeks to try again."
            : selected ? (
              <>
                <strong>{selected.services.join(" + ")}</strong>
                {selected.vehicle && `, ${selected.vehicle}`},{" "}
                {formatTime(selected.start_at)} to {formatTime(selected.end_at)}.{" "}
                ${(selected.total_cents / 100).toFixed(2)}, {selected.status}.
              </>
            ) : (
              <>
                <span className="key mine" /> Your bookings (select one for details){" "}
                <span className="key busy" /> Booked by other customers
              </>
            )}
        </p>
      </div>

      <div className="week-scroll">
        <div className="week" style={{ gridTemplateColumns: columns, "--hour": `${HOUR_PX}px` }}>
          <div className="gutter">
            <div className="day-head" />
            <div className="hours">
              {HOURS.map((h) => (
                <span key={h} style={{ top: toPx(h * 60) }}>{hourLabel(h)}</span>
              ))}
            </div>
          </div>
          {days.map(({ date, iso, placed, busy }) => (
            <div key={iso} className="day">
              <div className={`day-head${iso === today ? " today" : ""}`}>
                {date.toLocaleDateString("en-US", { weekday: "short" })} <b>{date.getDate()}</b>
              </div>
              <div className="day-body" style={{ height: HOURS.length * HOUR_PX }}>
                {date.getDay() === 6 && ( // Saturday hours are 9 to 2
                  <>
                    <div className="closed" style={{ top: 0, height: toPx(9 * 60) }} />
                    <div className="closed" style={{ top: toPx(14 * 60), bottom: 0 }} />
                  </>
                )}
                {busy.map((b) => {
                  const top = toPx(minutesOf(b.start_at));
                  return (
                    <div
                      key={b.start_at}
                      className="busy"
                      title={`Booked by another customer, ${formatTime(b.start_at)} to ${formatTime(b.end_at)}`}
                      style={{ top, height: toPx(minutesOf(b.end_at)) - top }}
                    />
                  );
                })}
                {placed.map(({ appt, lane, lanes }) => {
                  const top = toPx(minutesOf(appt.start_at));
                  return (
                    <button
                      key={appt.id}
                      type="button"
                      className={`booking ${appt.status}`}
                      aria-pressed={selected?.id === appt.id}
                      onClick={() => setSelected(appt)}
                      style={{
                        top: top + 1,
                        height: toPx(minutesOf(appt.end_at)) - top - 2,
                        left: `calc(${(lane / lanes) * 100}% + 2px)`,
                        width: `calc(${100 / lanes}% - 4px)`,
                      }}
                    >
                      <strong>{appt.services.join(" + ")}</strong>
                      <span>{formatTime(appt.start_at)} to {formatTime(appt.end_at)}</span>
                    </button>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
