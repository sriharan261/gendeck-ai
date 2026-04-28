import { useAppStore } from "../store";
import { Card } from "../components/Card";

export function Generating() {
  const generation = useAppStore((s) => s.generation);
  const cards = generation?.cards ?? [];
  const titles = generation?.titles ?? null;
  const companions = generation?.companions ?? null;
  const progress = generation?.progress ?? 0;

  return (
    <main aria-busy="true">
      <h1>Weaving your tale…</h1>
      <progress value={progress} max={1} />
      {titles && (
        <section>
          <h2>Chapters</h2>
          <ol>{titles.map((t, i) => <li key={i}>{t}</li>)}</ol>
        </section>
      )}
      <section>
        {cards.map((c) => <Card key={c.id} card={c} state="revealed" />)}
      </section>
      {companions && (
        <section>
          <h2>Companions</h2>
          {companions.map((c) => <div key={c.id}>{c.avatar} {c.name} — {c.epithet}</div>)}
        </section>
      )}
    </main>
  );
}
