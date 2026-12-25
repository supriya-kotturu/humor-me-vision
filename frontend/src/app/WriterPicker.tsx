"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { API, DEMO } from "./config";
import styles from "./page.module.css";

export type Writer = { model: string; label: string; installed: boolean };
type Prompt = { id: string; label: string };
type Listing = {
  enabled: boolean;
  default: string | null;
  writers: Writer[];
  prompts?: Prompt[];
  default_prompt?: string;
  distinct_default?: boolean;
};
export type WriterChoice = { writer?: string; prompt?: string; distinct?: boolean };

// Which local model writes tonight's jokes (D-127), which writer version it runs and whether the show picks the most
// different thread (D-129). Renders nothing when the backend has no local writer or cannot be reached: the show then
// starts with the server's own defaults.
// In the demo, `children` sit between the writer and the rest, which folds under "More options"; the writer's row and that
// fold are held while the list loads, so nothing below moves when it arrives. The request also wakes the sleeping backend.
type Props = { onChange: (choice: WriterChoice) => void; onList?: (writers: Writer[]) => void; children?: ReactNode };

export default function WriterPicker({ onChange, onList, children }: Props) {
  const [data, setData] = useState<Listing | null>(null);
  const [loading, setLoading] = useState(true);
  const [value, setValue] = useState("");
  const [prompt, setPrompt] = useState("");
  const [distinct, setDistinct] = useState(false);

  // The parent passes a new function on every render; calling it through a ref keeps the effects below from looping.
  const report = useRef(onChange);
  const listed = useRef(onList);
  useEffect(() => {
    report.current = onChange;
    listed.current = onList;
  }, [onChange, onList]);

  useEffect(() => {
    fetch(`${API}/writers`)
      .then((r) => r.json())
      .then((d: Listing) => {
        if (!d.enabled) return;
        const installed = d.writers.filter((w) => w.installed);
        const first = installed.find((w) => w.model === d.default) ?? installed[0];
        setData(d);
        const p = d.default_prompt ?? d.prompts?.[0]?.id;
        const x = d.distinct_default ?? false;
        setValue(first?.model ?? "");
        setPrompt(p ?? "");
        setDistinct(x);
        listed.current?.(d.writers);
        report.current({ writer: first?.model, prompt: p, distinct: d.prompts ? x : undefined });
      })
      .catch(() => setData(null))
      .finally(() => setLoading(false));
  }, []);

  const send = (next: { writer?: string; prompt?: string; distinct?: boolean }) => {
    const c = { writer: value, prompt, distinct, ...next };
    report.current({ writer: c.writer || undefined, prompt: c.prompt || undefined, distinct: data?.prompts ? c.distinct : undefined });
  };
  const pick = (model: string) => {
    setValue(model);
    send({ writer: model });
  };
  const picker = data ? (
    <label className={styles.field}>
      <span>Joke writer</span>
      <select value={value} onChange={(e) => pick(e.target.value)}>
        {!value && <option value="" disabled />}
        {data.writers.map((w) => (
          <option key={w.model} value={w.model} disabled={!w.installed}>
            {w.label}
            {w.installed ? "" : " (not installed)"}
          </option>
        ))}
      </select>
    </label>
  ) : (
    DEMO &&
    loading && (
      <label className={styles.field}>
        <span>Joke writer</span>
        <select disabled>
          <option>Waking the robot...</option>
        </select>
      </label>
    )
  );
  const style = data?.prompts && (
    <>
      <label className={styles.field}>
        <span>Writing style</span>
        <select
          value={prompt}
          onChange={(e) => {
            setPrompt(e.target.value);
            send({ prompt: e.target.value });
          }}
        >
          {data.prompts.map((p) => (
            <option key={p.id} value={p.id}>
              {p.label}
            </option>
          ))}
        </select>
      </label>
      <label className={styles.consent}>
        <input
          type="checkbox"
          checked={distinct}
          onChange={(e) => {
            setDistinct(e.target.checked);
            send({ distinct: e.target.checked });
          }}
        />
        Avoid sounding repetitive
      </label>
      <p className={styles.help}>The robot writes a few versions of each joke and plays the one least like what it already said.</p>
    </>
  );

  // One shape for every state in the demo, so `children` are never remounted (and their picks lost) when the list arrives.
  if (DEMO)
    return (
      <>
        {picker}
        {children}
        {(loading || style) && (
          <details className={styles.more}>
            <summary>More options</summary>
            {style}
          </details>
        )}
      </>
    );
  if (!data) return null;
  return (
    <>
      {picker}
      {style}
      {!value && <p className={styles.help}>No joke writer installed. In data/dpo/train/gguf, run: ollama create humor-qwen3-B -f Modelfile.B</p>}
    </>
  );
}
