import { Navigate, NavLink, Route, Routes, useLocation } from "react-router";
import Calendar from "./Calendar";
import Chat from "./Chat";
import Profile from "./Profile";

export default function App() {
  const { pathname } = useLocation();

  return (
    <div className="app">
      <header className="topbar">
        <h1>Zoomies Auto</h1>
        <nav aria-label="Screens">
          <NavLink to="/" end>Chat</NavLink>
          <NavLink to="/calendar">Calendar</NavLink>
        </nav>
        <NavLink to="/profile" className="profile-button" aria-label="Profile" title="Profile">
          <svg viewBox="0 0 24 24" width="26" height="26" fill="currentColor" aria-hidden="true">
            <circle cx="12" cy="8" r="4" />
            <path d="M4 20c0-4 3.6-6 8-6s8 2 8 6z" />
          </svg>
        </NavLink>
      </header>
      <main>
        {/* Chat stays mounted outside the routes so the conversation survives a page switch.
            Calendar remounts each visit, so it always loads fresh bookings. */}
        <Chat visible={pathname === "/"} />
        <Routes>
          <Route path="/" element={null} />
          <Route path="/calendar" element={<Calendar />} />
          <Route path="/profile" element={<Profile />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}
