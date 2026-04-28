import { useState, useEffect } from "react";
import { useAppStore } from "../store";
import { Button } from "../components/Button";

export function Login() {
  const login = useAppStore((s) => s.login);
  const verify = useAppStore((s) => s.verify);
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const token = params.get("token");
    if (token) { void verify(token); }
  }, [verify]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true); setError(null);
    try { await login(email); setSent(true); }
    catch { setError("Couldn't send the email. Try again."); }
    finally { setLoading(false); }
  };

  if (sent) return <main><h1>Check your email</h1><p>We sent a magic link to {email}.</p></main>;

  return (
    <main>
      <h1>Sign in</h1>
      <form onSubmit={(e) => void handleSubmit(e)}>
        <label htmlFor="email">Email</label>
        <input id="email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        {error && <p role="alert">{error}</p>}
        <Button variant="primary" type="submit" loading={loading}>Send magic link</Button>
      </form>
    </main>
  );
}
