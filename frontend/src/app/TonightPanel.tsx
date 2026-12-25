"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { API, DEMO } from "./config";
import styles from "./page.module.css";

const MAX_FACTS = 1; // mirrors MAX_TONIGHT_FACTS in backend/app/tonight.py
// mirrors MAX_GISTS: the server refuses a start message with more, and the fetch can offer up to 40
const MAX_GISTS = 10;
export const TOKEN_SHAPE = /^[a-z0-9-]{1,32}\.\d{1,12}\.[0-9a-f]{64}$/; // mirrors TOKEN in backend/app/demo.py

type Fetched = { enabled: boolean; market?: { line: string } | null; gists?: string[]; people?: Record<string, string[]>; errors?: string[] };
export type Approved = { facts: string[]; market: string | null; gists: string[] };

// The pre-show panel (D-119): the market line, one checkbox per headline gist, and one optional line. Everything starts
// unchecked (D-148): ticked by default, the market line went into every bit and the writer kept using it.
// Renders nothing when the backend has TONIGHT off or cannot be reached, so the show starts as it always did.
// In the demo the news is for token holders, so it waits for a whole token rather than asking on every keystroke.
// There each picked headline also gets a bit of its own, so `bits` is the most that can be picked.
type Props = { bits: number; onChange: (approved: Approved | undefined) => void; token?: string };

export default function TonightPanel({ bits, onChange, token = "" }: Props) {
  const most = DEMO ? bits : MAX_GISTS;
  // "" outside the demo (load at once, no header); null while the demo's token is incomplete.
  const key = !DEMO ? "" : TOKEN_SHAPE.test(token.trim()) ? token.trim() : null;
  const [data, setData] = useState<Fetched | null>(null);
  const [loading, setLoading] = useState(true);
  const [useMarket, setUseMarket] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [fact, setFact] = useState("");
  const [verdict, setVerdict] = useState("");

  // The parent passes a new function on every render; calling it through a ref keeps the effect below from looping.
  const report = useRef(onChange);
  useEffect(() => {
    report.current = onChange;
  }, [onChange]);

  const load = useCallback((refresh: boolean) => {
    setLoading(true);
    fetch(`${API}/tonight${refresh ? "?refresh=true" : ""}`, { headers: key ? { "X-Demo-Token": key } : {} })
      .then((r) => r.json())
      .then((d: Fetched) => {
        setData(d);
        setPicked(new Set());
      })
      .catch(() => setData(null))
      .finally(() => setLoading(false));
  }, [key]);
  useEffect(() => {
    if (key !== null) load(false);
  }, [load, key]);

  useEffect(() => {
    if (!data?.enabled) return;
    const facts = fact.trim() ? [fact.trim()].slice(0, MAX_FACTS) : [];
    const market = useMarket && data.market ? data.market.line : null;
    const gists = (data.gists ?? []).filter((g) => picked.has(g)).slice(0, most);
    report.current(facts.length || market || gists.length ? { facts, market, gists } : undefined);
  }, [data, useMarket, picked, fact, most]);

  const check = () => {
    if (!fact.trim()) return;
    fetch(`${API}/tonight/check`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ facts: [fact.trim()] }),
    })
      .then((r) => r.json())
      .then((d: { verdicts: { ok: boolean; reason: string }[] }) => {
        const v = d.verdicts[0];
        setVerdict(v ? (v.ok ? "OK to use." : `Will be left out: ${v.reason}`) : "");
      })
      .catch(() => setVerdict("Could not check."));
  };

  // A first fetch can take a minute or more (several feeds, a slow market source, the gist step); the show can start meanwhile.
  if (key === null && !data) return <p className={styles.tonight}>Today&apos;s news shows here once your demo token is in.</p>;
  if (loading && !data?.enabled) return <p className={styles.tonight}>Loading today&apos;s news (you can start without it)…</p>;
  if (!data?.enabled) return DEMO ? <p className={styles.tonight}>No news to pick right now; you can start without it.</p> : null;
  const toggle = (g: string) =>
    setPicked((s) => {
      const next = new Set(s);
      if (next.has(g)) next.delete(g);
      else if (next.size < most) next.add(g);
      return next;
    });

  return (
    <fieldset className={styles.tonight}>
      <legend>Today&apos;s news the robot may joke about</legend>
      {data.market ? (
        <label>
          <input type="checkbox" checked={useMarket} onChange={(e) => setUseMarket(e.target.checked)} />
          {data.market.line}
        </label>
      ) : (
        <span>No stock market news today.</span>
      )}
      {DEMO && !!data.gists?.length && (
        <span role="status">
          Bits are about everyday life. Each headline you tick takes over one of them, at random: {Math.min(picked.size, bits)}{" "}
          of {bits} so far.
        </span>
      )}
      {(data.gists ?? []).map((g) => (
        <label key={g}>
          <input
            type="checkbox"
            checked={picked.has(g)}
            disabled={!picked.has(g) && picked.size >= most}
            onChange={() => toggle(g)}
          />
          {g}
          {data.people?.[g]?.length ? <em> (names: {data.people[g].join(", ")})</em> : null}
        </label>
      ))}
      {!data.gists?.length && <span>No headlines today.</span>}
      <div className={styles.factRow}>
        <input
          value={fact}
          maxLength={120}
          placeholder="Anything about tonight? e.g. it's a hackathon"
          onChange={(e) => {
            setFact(e.target.value);
            setVerdict("");
          }}
          // The demo has no confirm step, so Enter here would start a show.
          onKeyDown={(e) => {
            if (DEMO && e.key === "Enter") e.preventDefault();
          }}
        />
        {!DEMO && (
          <button type="button" className={styles.start} onClick={check} disabled={!fact.trim()}>
            Is it OK?
          </button>
        )}
      </div>
      {DEMO && <span>Your line is checked when the show starts, and left out if it isn&apos;t safe to joke about.</span>}
      {verdict && <span role="status">{verdict}</span>}
      {!DEMO && (data.gists?.length ?? 0) > MAX_GISTS && <span>Tick up to {MAX_GISTS}.</span>}
      {!DEMO && (
        <button type="button" className={styles.start} onClick={() => load(true)} disabled={loading}>
          {loading ? "Loading…" : "Refresh news"}
        </button>
      )}
    </fieldset>
  );
}
