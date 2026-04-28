import { useAppStore } from "../store";
import { Button } from "../components/Button";

export function Landing() {
  const user = useAppStore((s) => s.user);
  const setScreen = useAppStore((s) => s.setScreen);
  const loadGame = useAppStore((s) => s.loadGame);

  return (
    <main>
      <h1>DeckGen RPG</h1>
      <Button variant="primary" onClick={() => setScreen("prompt")}>Start new adventure</Button>
      {(!user || user.is_guest) && (
        <Button variant="secondary" onClick={() => setScreen("login")}>Sign in</Button>
      )}
      {user && user.active_games.length > 0 && (
        <section>
          <h2>Your adventures</h2>
          {user.active_games.map((g) => (
            <div key={g.id}>
              <span>{g.theme_summary}</span>
              <Button variant="ghost" onClick={() => void loadGame(g.id)}>Continue</Button>
            </div>
          ))}
        </section>
      )}
    </main>
  );
}
