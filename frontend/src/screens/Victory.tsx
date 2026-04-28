import { useAppStore } from "../store";
import { Button } from "../components/Button";
import { ProgressBar } from "../components/ProgressBar";

export function Victory() {
  const game = useAppStore((s) => s.game);
  const setScreen = useAppStore((s) => s.setScreen);

  if (!game) return <main><h1>Victory!</h1></main>;

  const winner = game.players.find((p) => p.id === game.winner_id);

  return (
    <main>
      <h1>Victory!</h1>
      {winner && <p><strong>{winner.avatar} {winner.name}</strong> wins the tale!</p>}
      <section>
        {game.players.map((p) => (
          <div key={p.id}><ProgressBar value={p.story_points} label={p.name} /></div>
        ))}
      </section>
      <Button variant="primary" onClick={() => setScreen("landing")}>Return to the realm</Button>
    </main>
  );
}
