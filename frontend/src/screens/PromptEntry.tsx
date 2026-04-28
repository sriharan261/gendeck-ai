import { useState } from "react";
import { useAppStore } from "../store";
import { Button } from "../components/Button";
import type { ThemeInput, Tone } from "../types/api";

const TONES: Tone[] = ["epic", "gritty", "whimsical", "horror", "noir", "cozy", "surreal"];

export function PromptEntry() {
  const createGame = useAppStore((s) => s.createGame);
  const user = useAppStore((s) => s.user);
  const [prompt, setPrompt] = useState("");
  const [tone, setTone] = useState<Tone | "">("");
  const [motifs, setMotifs] = useState<string[]>([]);
  const [motifInput, setMotifInput] = useState("");
  const [setting, setSetting] = useState("");
  const [playerName, setPlayerName] = useState(user?.email?.split("@")[0] ?? "");
  const [loading, setLoading] = useState(false);

  const addMotif = () => {
    const m = motifInput.trim();
    if (m && motifs.length < 5 && !motifs.includes(m)) { setMotifs([...motifs, m]); setMotifInput(""); }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    const theme: ThemeInput = {
      prompt,
      motifs,
      ...(tone ? { tone } : {}),
      ...(setting ? { setting } : {}),
    };
    try { await createGame(theme, playerName); }
    finally { setLoading(false); }
  };

  return (
    <main>
      <h1>Begin your adventure</h1>
      <form onSubmit={(e) => void handleSubmit(e)}>
        <label htmlFor="prompt">Your theme</label>
        <textarea id="prompt" value={prompt} onChange={(e) => setPrompt(e.target.value)} minLength={0} maxLength={500} rows={4} />
        <label htmlFor="tone">Tone</label>
        <select id="tone" value={tone} onChange={(e) => setTone(e.target.value as Tone | "")}>
          <option value="">Any</option>
          {TONES.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        <div>
          <label htmlFor="motif">Motifs (up to 5)</label>
          <input id="motif" value={motifInput} onChange={(e) => setMotifInput(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addMotif(); } }} />
          <Button variant="ghost" type="button" onClick={addMotif}>Add</Button>
          {motifs.map((m) => <span key={m}>{m} <button type="button" onClick={() => setMotifs(motifs.filter(x => x !== m))}>×</button></span>)}
        </div>
        <label htmlFor="setting">Setting</label>
        <input id="setting" value={setting} onChange={(e) => setSetting(e.target.value)} maxLength={100} />
        <label htmlFor="name">Your name</label>
        <input id="name" value={playerName} onChange={(e) => setPlayerName(e.target.value)} minLength={1} maxLength={40} required />
        <Button variant="primary" type="submit" loading={loading}>Begin</Button>
      </form>
    </main>
  );
}
