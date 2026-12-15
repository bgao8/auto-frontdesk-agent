import { useState } from "react";
import Calendar from "./Calendar";
import Chat from "./Chat";
import Profile from "./Profile";

type Screen = "chat" | "calendar" | "profile";

export default function App() {
  const [screen, setScreen] = useState<Screen>("chat");

  const navButton = (target: Screen, label: string) => (
    <button
      type="button"
      aria-current={screen === target ? "page" : undefined}
      onClick={() => setScreen(target)}
    >
      {label}
    </button>
  );

  return (
    <div className="app">
      <header className="topbar">
        <h1>Main Street Auto</h1>
        <nav aria-label="Screens">
          {navButton("chat", "Chat")}
          {navButton("calendar", "Calendar")}
        </nav>
        <button
          type="button"
          className="profile-button"
          aria-label="Profile"
          title="Profile"
          aria-current={screen === "profile" ? "page" : undefined}
          onClick={() => setScreen("profile")}
        >
          <svg viewBox="0 0 24 24" width="26" height="26" fill="currentColor" aria-hidden="true">
            <circle cx="12" cy="8" r="4" />
            <path d="M4 20c0-4 3.6-6 8-6s8 2 8 6z" />
          </svg>
        </button>
      </header>
      <main>
        {/* Chat stays mounted so the conversation survives a screen switch.
            Calendar remounts each time, so it always loads fresh bookings. */}
        <Chat visible={screen === "chat"} />
        {screen === "calendar" && <Calendar />}
        {screen === "profile" && <Profile />}
      </main>
    </div>
  );
}
