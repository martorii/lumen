import { useEffect, useState } from "react";
import { Browser } from "./Browser";

type Health = "loading" | "ok" | "error";

export function App() {
  const [health, setHealth] = useState<Health>("loading");

  useEffect(() => {
    fetch("/api/health")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((body: { status: string }) => setHealth(body.status === "ok" ? "ok" : "error"))
      .catch(() => setHealth("error"));
  }, []);

  return (
    <main>
      <h1>Lumen</h1>
      <p data-testid="health">{health}</p>
      {health === "ok" && <Browser />}
    </main>
  );
}
