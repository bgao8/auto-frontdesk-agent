import { useState } from "react";
import { USING_SAMPLE_DATA } from "./api";
import Calendar from "./Calendar";
import Chat from "./Chat";

type Screen = "chat" | "calendar";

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
        {USING_SAMPLE_DATA && <span className="sample-tag">Sample data</span>}
      </header>
      <main>
        {/* Chat stays mounted so the conversation survives a screen switch.
            Calendar remounts each time, so it always loads fresh bookings. */}
        <Chat visible={screen === "chat"} />
        {screen === "calendar" && <Calendar />}
      </main>
    </div>
  );
}
