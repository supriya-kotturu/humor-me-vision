"use client";

import { useEffect, useRef, useState } from "react";
import { API } from "./config";
import styles from "./page.module.css";


type Writer = { model: string; label: string; installed: boolean };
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
export default function WriterPicker({ onChange }: { onChange: (choice: WriterChoice) => void }) {
  const [data, setData] = useState<Listing | null>(null);
  const [value, setValue] = useState("");
  const [prompt, setPrompt] = useState("");
  const [distinct, setDistinct] = useState(false);

  // The parent passes a new function on every render; calling it through a ref keeps the effects below from looping.
  const report = useRef(onChange);
  useEffect(() => {
    report.current = onChange;
  }, [onChange]);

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
        report.current({ writer: first?.model, prompt: p, distinct: d.prompts ? x : undefined });
      })
      .catch(() => setData(null));
  }, []);

  if (!data) return null;
  const send = (next: { writer?: string; prompt?: string; distinct?: boolean }) => {
    const c = { writer: value, prompt, distinct, ...next };
    report.current({ writer: c.writer || undefined, prompt: c.prompt || undefined, distinct: data.prompts ? c.distinct : undefined });
  };
  const pick = (model: string) => {
    setValue(model);
    send({ writer: model });
  };
  return (
    <>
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
      {data.prompts && (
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
      )}
      {!value && <p className={styles.help}>No joke writer installed. In data/dpo/train/gguf, run: ollama create humor-qwen3-B -f Modelfile.B</p>}
    </>
  );
}
