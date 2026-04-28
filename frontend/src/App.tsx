import { useEffect } from "react";
import { useAppStore } from "./store";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { ToastHost } from "./components/ToastHost";
import { Landing } from "./screens/Landing";
import { Login } from "./screens/Login";
import { PromptEntry } from "./screens/PromptEntry";
import { Generating } from "./screens/Generating";
import { Game } from "./screens/Game";
import { Victory } from "./screens/Victory";

function GameCrashedFallback() {
  const setScreen = useAppStore((s) => s.setScreen);
  return (
    <main style={{ padding: "2rem", textAlign: "center" }}>
      <h1>Something went wrong in the game.</h1>
      <button onClick={() => setScreen("landing")}>Return to Landing</button>
    </main>
  );
}

export default function App() {
  const screen = useAppStore((s) => s.screen);
  const hydrate = useAppStore((s) => s.hydrate);

  useEffect(() => {
    void hydrate();
  }, [hydrate]);

  return (
    <ErrorBoundary>
      <ToastHost />
      {screen === "landing" && <Landing />}
      {screen === "login" && <Login />}
      {screen === "prompt" && <PromptEntry />}
      {screen === "generating" && <Generating />}
      {screen === "game" && (
        <ErrorBoundary fallback={<GameCrashedFallback />}>
          <Game />
        </ErrorBoundary>
      )}
      {screen === "victory" && <Victory />}
    </ErrorBoundary>
  );
}
