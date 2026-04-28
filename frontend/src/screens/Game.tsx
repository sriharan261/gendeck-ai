import { useAppStore } from "../store";
import { Seat } from "../components/Seat";
import { Die } from "../components/Die";
import { Chronicle } from "../components/Chronicle";
import { Button } from "../components/Button";
import { ProgressBar } from "../components/ProgressBar";

export function Game() {
  const game = useAppStore((s) => s.game);
  const phase = useAppStore((s) => s.phase);
  const rollDice = useAppStore((s) => s.rollDice);
  const endTurn = useAppStore((s) => s.endTurn);
  const pushToast = useAppStore((s) => s.pushToast);

  if (!game) return <main><p>Loading game…</p></main>;

  const isHumanTurn = game.current_player_index === 0;
  const canRoll = game.phase === "roll" && isHumanTurn;
  const canCommit = game.phase === "card" && isHumanTurn;

  const handleRoll = async () => {
    try { await rollDice(); }
    catch { pushToast({ id: crypto.randomUUID(), level: "error", message: "Roll failed." }); }
  };

  const handleEndTurn = async () => {
    try { await endTurn(); }
    catch { pushToast({ id: crypto.randomUUID(), level: "error", message: "Turn failed." }); }
  };

  return (
    <main>
      <h1>{game.chapter_title}</h1>
      <p>Chapter {game.chapter} · Round {game.round_number}</p>
      <div style={{ display: "flex", gap: "1rem", flexWrap: "wrap" }}>
        {game.players.map((p, i) => (
          <div key={p.id}>
            <Seat player={p} isCurrent={i === game.current_player_index} lastOutcome={p.last_outcome} />
            <ProgressBar value={p.story_points} label={p.name} />
          </div>
        ))}
      </div>
      <div style={{ margin: "2rem 0" }}>
        <Die
          value={game.pending_dice?.value ?? null}
          rolling={phase === "rolling"}
          resultType={game.pending_dice?.result_type}
          onClick={canRoll ? () => void handleRoll() : undefined}
        />
        {canRoll && <Button variant="primary" loading={phase === "rolling"} onClick={() => void handleRoll()}>Roll</Button>}
        {canCommit && <Button variant="primary" loading={phase === "committing"} onClick={() => void handleEndTurn()}>Commit to Story</Button>}
      </div>
      <Chronicle events={game.turn_events} autoScrollToLatest />
    </main>
  );
}
