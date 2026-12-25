"use client";

import Image from "next/image";
import Link from "next/link";
import { useEffect, useState } from "react";
import { useShow, type ShowSetup, type ShowState } from "./useShow";
import { READOUT_SOURCE } from "./smileReadout";
import { REACTIONS, isPauseKey, keyInput, ratingFor, reactionKeyFor, type Room } from "./reactionKeys";
import Waveform from "./Waveform";
import TonightPanel, { TOKEN_SHAPE } from "./TonightPanel";
import Lyrics from "./Lyrics";
import FaceMonitor from "./FaceMonitor";
import { FACE_LOST_TEXT, PRESENCE_TEXT } from "./monitorBars";
import ShowSummary from "./ShowSummary";
import RoomStrip from "./RoomStrip";
import WriterPicker, { type Writer } from "./WriterPicker";
import { DEFAULT_PRESET, FACE_LIMITS, PRESETS, type Preset } from "./setupPresets";
import { API, DEMO, REQUEST_URL, TRIAL_TOKEN, VIDEO_URL } from "./config";
import InfoIcon from "./icons/InfoIcon";
import PauseIcon from "./icons/PauseIcon";
import PlayIcon from "./icons/PlayIcon";
import robot from "./icon.svg";
import styles from "./page.module.css";

// [value the backend expects, what a first-time operator reads]
const VENUES: [string, string][] = [["bar", "Bar"], ["company_event", "Work event"], ["showcase", "Comedy showcase"]];
const ENERGIES: [string, string][] = [["low", "Quiet"], ["normal", "Normal"], ["high", "Lively"]];
const AGES: [string, string][] = [["teens", "Teens"], ["young_adults", "Young adults"], ["mixed", "Mixed ages"]];

// A bit takes about a minute (median 8.1 min for 8 bits over 32 laptop shows).
const LENGTHS: [number, string][] = [[3, "3 bits, 3 min"], [5, "5 bits, 5 min"], [8, "8 bits, 8 min"]];

const PRESET_CHOICES: [Preset, string][] = [["classic", "Classic"], ["face", "Face reward"]];

const label = (options: [string, string][], value: string) => options.find(([v]) => v === value)?.[1] ?? value;

const ROOMS: { value: Room; title: string; body: string }[] = [
  { value: "sim", title: "Practice", body: "A pretend audience laughs on its own. Nothing to press. Best for a first try." },
  { value: "live", title: "Real audience", body: "People are watching. After each joke you press a key for how they reacted, then once more for the whole bit." },
];

const TRIAL_USED = "trial-used"; // localStorage key

const STATUS: Record<ShowState, string> = {
  idle: "",
  connecting: DEMO
    ? "Waking the robot up. This can take a few minutes."
    : "Getting the robot ready. The first show can take a minute.",
  speaking: "",
  done: "That's the show!",
  error: DEMO
    ? "Can't reach the robot right now. Please try again in a few minutes."
    : "Can't reach the show server. Start the backend (see the README), then try again.",
};

// A visitor is a one-person live room on their own device: no recording, one rating per bit, camera only if asked for.
const DEMO_SETUP: Partial<ShowSetup> = { operator: "visitor", room: "live", bits: 5, face: false, rateLines: false, code: TRIAL_TOKEN };

export default function Home() {
  const {
    state, lyrics, analyser, start, room, reactionWindow, pressed, flash, notice, endStatus, rating, rate, react,
    paused, togglePause, writer, faceOn, faceStats, faceError, smileLine, summary, sendView,
    monitor, faceView, landmarks, setMonitorOn, presence, faceMissing, soundOff,
  } = useShow();
  const [setup, setSetup] = useState<ShowSetup>({
    venue: "bar",
    energy: "normal",
    age: "mixed",
    operator: "",
    room: "sim",
    consent: false,
    bits: 8,
    faceDelegate: "CPU",
    ...PRESETS[DEFAULT_PRESET],
    debug: false,
    ...(DEMO ? DEMO_SETUP : {}),
  });
  // Survives launch()'s reset of face, so one click on it re-arms the show's settings.
  const [preset, setPreset] = useState<Preset>(DEFAULT_PRESET);
  const [debug, setDebug] = useState(false); // the show screen's Lines switch; always off at Start
  const [confirming, setConfirming] = useState(false);
  const [tokenFromLink, setTokenFromLink] = useState(!!TRIAL_TOKEN); // so the page never opens on "you need a token"
  const [trialUsed, setTrialUsed] = useState(false);
  const [writers, setWriters] = useState<Writer[]>([]); // demo only, for the writer's label on the show screen
  const busy = state === "connecting" || state === "speaking";
  // Display only; whether a press sends is decided in `react`. A simulated room opens windows too.
  const canReact = room === "live" && reactionWindow !== null;

  // A shared link carries the token in the fragment, which browsers never send to a server. It is then taken out of the
  // address bar, since visitors record and share their screens; sessionStorage keeps it across a reload.
  // `hashchange` covers a link pasted into the tab that is already open, which does not reload the page.
  useEffect(() => {
    if (!DEMO) return;
    const readCode = () => {
      const linked = new URLSearchParams(window.location.hash.slice(1)).get("code");
      if (linked) {
        sessionStorage.setItem("code", linked);
        window.history.replaceState(null, "", window.location.pathname + window.location.search);
      }
      const code = linked ?? sessionStorage.getItem("code") ?? (localStorage.getItem(TRIAL_USED) ? "" : TRIAL_TOKEN);
      setTrialUsed(!!localStorage.getItem(TRIAL_USED));
      setSetup((s) => ({ ...s, code }));
      setTokenFromLink(!!code);
    };
    readCode();
    window.addEventListener("hashchange", readCode);
    return () => window.removeEventListener("hashchange", readCode);
  }, []);

  // One show per browser on the public trial token, used from the first rating on, so a reload near the end is not a new
  // show and one that fails to start doesn't count. A private window gets round it; the server's limits hold.
  const onTrial = !!TRIAL_TOKEN && setup.code === TRIAL_TOKEN;
  const trialSpent = onTrial && (pressed !== null || (state === "done" && endStatus === "finished"));
  useEffect(() => {
    if (!trialSpent) return;
    localStorage.setItem(TRIAL_USED, "1");
    setTrialUsed(true);
  }, [trialSpent]);
  const trialOver = onTrial && trialUsed && !busy;
  useEffect(() => {
    if (!trialOver) return;
    setTokenFromLink(false);
    setSetup((s) => ({ ...s, code: "" }));
  }, [trialOver]);

  // Asked again after every show; nothing is shown while it is unknown.
  const [left, setLeft] = useState<{ today?: number; token?: number | null; per_token?: number; free?: number; at_once?: number }>({});
  const code = setup.code?.trim() ?? "";
  useEffect(() => {
    if (!DEMO || busy) return;
    let current = true;
    let again: ReturnType<typeof setTimeout>;
    const ask = () =>
      fetch(`${API}/shows-left`, { headers: TOKEN_SHAPE.test(code) ? { "X-Demo-Token": code } : {} })
        .then((r) => r.json())
        .then((d) => {
          if (!current) return;
          setLeft(d);
          if (d.free === 0) again = setTimeout(ask, 20_000); // only while all are taken: asking keeps the paid server awake
        })
        .catch(() => {});
    ask();
    return () => {
      current = false;
      clearTimeout(again);
      setLeft({});
    };
  }, [busy, code]);

  // Debug view (the Lines switch) also shows the face monitor; the hook draws and keeps landmarks only while it is on.
  useEffect(() => {
    setMonitorOn(busy && debug);
  }, [busy, debug, setMonitorOn]);

  // Keys are read only during a show. No control can hold focus then (the form and dialog are gone and the
  // reaction buttons never take it), so a key press can't also click a button.
  useEffect(() => {
    if (!busy) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const input = keyInput(event);
      if (isPauseKey(input)) {
        event.preventDefault();
        togglePause();
        return;
      }
      const key = reactionKeyFor(input);
      if (!key) return;
      event.preventDefault(); // Space would scroll the page
      react(key);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [busy, react, togglePause]);

  // The prompt owns the digit keys only while it is up; the form's fields are not on screen then.
  const ratingOpen = rating === "ask";
  useEffect(() => {
    if (!ratingOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const value = ratingFor(keyInput(event));
      if (value === null) return;
      event.preventDefault();
      rate(value);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [ratingOpen, rate]);

  const launch = (patch: Partial<ShowSetup> = {}) => {
    const run = { ...setup, ...patch };
    setConfirming(false);
    setDebug(!!run.debug);
    start(run);
    // The demo's form is only hidden, and a field left focused in it would swallow the rating keys.
    if (DEMO) (document.activeElement as HTMLElement | null)?.blur();
    set({ consent: false, face: false }); // consent is for one show; the next one asks again
  };

  const onSubmit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!setup.operator.trim()) return;
    // The live-room check is for operators; a visitor's page already says their ratings teach the robot.
    if (DEMO) return launch();
    // A Face reward show with the camera off would look counted but have no face rows, so it is asked about first.
    if (setup.room === "live" || faceStale) setConfirming(true);
    else launch();
  };

  const set = (patch: Partial<ShowSetup>) => setSetup((s) => ({ ...s, ...patch }));
  const pick = (next: Preset) => {
    setPreset(next);
    set(PRESETS[next]);
  };
  const faceStale = preset === "face" && !setup.face; // launch() cleared the camera but kept the preset

  // A row of buttons rather than a dropdown, so every option is visible at once.
  const choice = (name: "venue" | "energy" | "age", text: string, options: [string, string][]) => (
    <fieldset className={styles.choice}>
      <legend>{text}</legend>
      <div className={styles.chips}>
        {options.map(([value, shown]) => (
          <label key={value} className={setup[name] === value ? styles.chipOn : styles.chip}>
            <input type="radio" name={name} checked={setup[name] === value} onChange={() => set({ [name]: value })} />
            {shown}
          </label>
        ))}
      </div>
    </fieldset>
  );

  const roomChoices = (
    <>
      {choice("venue", "Where", VENUES)}
      {choice("energy", "Mood", ENERGIES)}
      {choice("age", "Ages", AGES)}
      {DEMO && (
        <fieldset className={styles.choice}>
          <legend>Length</legend>
          <div className={styles.chips}>
            {LENGTHS.map(([value, shown]) => (
              <label key={value} className={setup.bits === value ? styles.chipOn : styles.chip}>
                <input type="radio" name="bits" checked={setup.bits === value} onChange={() => set({ bits: value })} />
                {shown}
              </label>
            ))}
          </div>
        </fieldset>
      )}
    </>
  );
  const delegateChoice = (
    <label className={styles.consent}>
      Face reader runs on
      <select value={setup.faceDelegate} onChange={(e) => set({ faceDelegate: e.target.value === "GPU" ? "GPU" : "CPU" })}>
        <option value="CPU">CPU</option>
        <option value="GPU">GPU</option>
      </select>
      {!DEMO && "(unmeasured which is better: the GPU is full with the writer, the CPU with speech)"}
    </label>
  );
  const faceLimits = (
    <div className={styles.limits}>
      <p>What the camera gets wrong:</p>
      <ul>
        {FACE_LIMITS.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
  const startLabel = state === "done" ? "Start another show" : "Start the show";

  // A linked token can be wrong or expired; the server's refusal then says "token". A busy stage does not.
  const askForToken = !tokenFromLink || /token|reach out/.test(notice);

  // A visitor is shown the writer's label, never a model id.
  const writerName = DEMO ? writers.find((w) => w.model === writer)?.label : writer;

  const ratingUp = rating === "ask" || rating === "saving";
  const showing = busy || ratingUp;
  const monitorUp = busy && debug && faceOn && !!faceView;
  const status = state === "done" && endStatus === "aborted" ? "The show ended early." : STATUS[state];

  return (
    <main className={showing ? styles.stage : styles.setupStage} data-demo={DEMO || undefined}>
      {!showing && (
        <header className={styles.header}>
          <h1>
            {DEMO && <Image className={styles.robot} src={robot} alt="" unoptimized priority />}
            humor-me
          </h1>
          <p>
            {DEMO
              ? "A nervous robot does stand-up, just for you. Turn your volume up and tell it what made you laugh: it learns from every show."
              : "A robot comedian that listens to the room. Pick a few settings, press Start, and it performs."}
          </p>
          {DEMO && (
            <details className={styles.info}>
              <summary>
                <InfoIcon />
                What we save
              </summary>
              <ul>
                <li>Your ratings, your picks, and your note about tonight if you add one</li>
                <li>With your camera on: numbers for your smile, blinks and head turns</li>
                <li>Never your video</li>
              </ul>
            </details>
          )}
        </header>
      )}
      {/* Debug drops the wave: the lines are what the operator is reading, and both at once is too much. */}
      {!(showing && debug) && (
        <div className={showing ? styles.wave : styles.waveSmall} aria-hidden="true">
          <Waveform analyser={analyser} />
        </div>
      )}
      {busy && (
        // Under the wave because it stops the audio. Never takes focus, like the reaction buttons, so Space can't press it.
        <button
          type="button"
          tabIndex={-1}
          className={styles.pause}
          aria-pressed={paused}
          aria-label={paused ? "Resume (P)" : "Pause (P)"}
          title={paused ? "Resume (P)" : "Pause (P)"}
          onMouseDown={(e) => e.preventDefault()}
          onClick={togglePause}
        >
          {paused ? <PlayIcon /> : <PauseIcon />}
        </button>
      )}
      {busy && (
        // A setting, not an action, so it sits in the corner. A switch, never a key: keys are reactions.
        <button
          type="button"
          role="switch"
          tabIndex={-1}
          className={styles.modeSwitch}
          aria-checked={debug}
          title="Show the spoken lines (debug). Keep off for an audience."
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => {
            setDebug(!debug);
            sendView(!debug);
          }}
        >
          <span className={styles.modeLabel}>Lines</span>
          <span className={debug ? styles.trackOn : styles.track}>
            <span className={styles.thumb} />
          </span>
        </button>
      )}
      {busy && faceOn && (
        <p className={`${styles.camera} ${styles.cameraOn}`} role="status">
          camera on
          {faceStats &&
            ` · ${faceStats.fps.toFixed(1)} fps · worker ${faceStats.workerMs.toFixed(0)} ms · main ${faceStats.mainMs.toFixed(1)} ms` +
              (faceStats.dropped > 0 ? ` · ${faceStats.dropped} dropped` : "") +
              (faceStats.late > 0 ? ` · ${faceStats.late} late` : "") +
              (faceStats.cameraGaps > 0 ? ` · ${faceStats.cameraGaps} camera gap` : "")}
        </p>
      )}
      {monitorUp && faceView && (
        <FaceMonitor
          stream={faceView.stream}
          contours={faceView.contours}
          landmarks={landmarks}
          row={monitor?.row ?? null}
          bitMean={monitor?.bitMean ?? null}
          stats={faceStats}
        />
      )}
      {busy && faceError && (
        <p className={styles.camera} role="alert">
          {faceError}
        </p>
      )}
      {showing && (
        <RoomStrip
          items={[
            ["Where", label(VENUES, setup.venue)],
            ["Mood", label(ENERGIES, setup.energy)],
            ["Ages", label(AGES, setup.age)],
            // The model actually speaking, as the server reports it (D-136), so a show on the wrong writer is caught on screen.
            ...(writerName ? [["Writer", writerName] as [string, string]] : []),
          ]}
        />
      )}
      {busy ? (
        // One fixed-size slot from "getting ready" to the last line, so the reaction buttons below never move.
        // Audience mode: no line text anywhere in the page, only the wave.
        <div className={`${debug ? styles.linesSlot : styles.lineSlot} ${monitorUp ? styles.besideMonitor : ""}`}>
          {soundOff ? (
            // In the lines' slot, so the buttons below don't move.
            <p className={styles.line} role="alert">
              Tap the screen to turn the sound on.
            </p>
          ) : state === "speaking" ? (
            debug && <Lyrics lyrics={lyrics} />
          ) : (
            <p className={styles.line} aria-live="polite">
              {status}
            </p>
          )}
        </div>
      ) : (
        status && (
          <p className={styles.line} aria-live="polite">
            {status}
          </p>
        )
      )}
      {state === "connecting" && faceOn && (
        // Presence only, never the score, so it is safe in the audience view too.
        <p className={presence === "found" ? styles.presenceOk : styles.presenceWarn} role="status">
          {PRESENCE_TEXT[presence]}
        </p>
      )}
      {state === "speaking" && faceOn && faceMissing && (
        // Same fixed slot as the getting-ready status, so the buttons never move (D-144); presence only, no score.
        <p className={styles.presenceWarn} role="alert">
          {FACE_LOST_TEXT}
        </p>
      )}
      {rating === "unconfirmed" && (
        <p className={styles.notice} role="status">
          The server didn&apos;t confirm your show rating, so it may not be saved.
        </p>
      )}
      {notice && (
        <p className={styles.notice} role="alert">
          {notice}
        </p>
      )}

      {/* After the show rating, not before: the smile chart could otherwise colour how the show is rated. */}
      {state === "done" && !ratingUp && summary && <ShowSummary summary={summary} />}

      {busy ? (
        <section className={styles.panel} aria-label="Reactions">
          <p className={canReact ? styles.windowOpen : styles.windowIdle} role="status">
            {paused
              ? "Paused. Press P or Resume to carry on."
              : room === "sim"
                ? "Practice show: the pretend audience reacts by itself. Just watch."
                : canReact
                  ? DEMO
                    ? `How much did that ${reactionWindow?.joke === null ? "whole bit" : "joke"} make you laugh? Tap one.`
                    : reactionWindow?.joke === null
                      ? "Rate the whole bit. How was it, start to finish? Press one key."
                      : "Now! How did the room react? Press one key."
                  : DEMO
                    ? `Listen. You'll rate ${setup.rateLines ? "each joke and each bit" : "the bit"} when it ends.`
                    : "Listen. Wait for the joke to finish."}
          </p>
          {debug && faceOn && (
            // Always rendered while on, so its line's height is kept and the buttons below never move (D-144).
            <p className={styles.smileReadout} role="status" title={READOUT_SOURCE}>
              {smileLine || " "}
            </p>
          )}
          <div className={styles.buttons}>
            {REACTIONS.map(({ key, hint, name, meaning }) => {
              const lit = room === "live" ? pressed === key : flash === key;
              return (
                <button
                  key={key}
                  type="button"
                  tabIndex={-1}
                  className={`${styles.reaction} ${lit ? styles.lit : ""}`}
                  aria-pressed={lit}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => react(key)}
                >
                  <span className={styles.reactionName}>{name}</span>
                  <kbd className={styles.key}>{hint}</kbd>
                  {!DEMO && <span className={styles.meaning}>{meaning}</span>}
                </button>
              );
            })}
          </div>
        </section>
      ) : ratingUp ? (
        <section className={styles.panel} aria-label="Rating">
          <h2 className={styles.question}>{DEMO ? "How much did you enjoy the show?" : "How much did the audience enjoy the show?"}</h2>
          <div className={styles.row}>
            {[1, 2, 3, 4, 5].map((n) => (
              <button
                key={n}
                type="button"
                className={styles.rate}
                disabled={rating === "saving"}
                onMouseDown={(e) => e.preventDefault()}
                onClick={() => rate(n)}
              >
                {n}
              </button>
            ))}
          </div>
          <p className={styles.scale}>
            <span>1 = not at all</span>
            <span>5 = loved it</span>
          </p>
          <button type="button" className={styles.secondary} disabled={rating === "saving"} onClick={() => rate(null)}>
            Skip
          </button>
        </section>
      ) : confirming ? (
        <section className={styles.dialog} role="alertdialog" aria-label="Confirm the show">
          {faceStale && (
            <p className={styles.question} role="alert">
              Face reward is selected, but the camera is off: it turns off after every show. Turn it back on for this show?
            </p>
          )}
          {setup.room === "live" && (
            <>
              <h2 className={styles.question}>Before you start a real show</h2>
              <ul>
                <li>
                  {setup.rateLines === false ? "After each bit's last joke" : "After each joke"}, press one key for what the room did:{" "}
                  <kbd>W</kbd> big laugh, <kbd>K</kbd> laugh, <kbd>Space</kbd> chuckle, <kbd>D</kbd> silence.
                </li>
                <li>Every press is saved and teaches the robot, so press only what really happened.</li>
                <li>
                  <kbd>P</kbd> pauses the show.
                </li>
              </ul>
            </>
          )}
          <div className={styles.row}>
            <button type="button" className={styles.secondary} onClick={() => setConfirming(false)}>
              Back
            </button>
            {faceStale ? (
              <>
                <button type="button" className={styles.secondary} onClick={() => launch()}>
                  Start without the camera
                </button>
                <button type="button" className={styles.go} onClick={() => launch(PRESETS.face)} autoFocus>
                  Turn the camera on and start
                </button>
              </>
            ) : (
              <button type="button" className={styles.go} onClick={() => launch()} autoFocus>
                Got it, start
              </button>
            )}
          </div>
        </section>
      ) : DEMO ? null : (
        <form className={styles.form} onSubmit={onSubmit}>
          <section className={styles.step}>
            <h2>
              <span className={styles.num}>1</span> Who is in the audience?
            </h2>
            {roomChoices}
          </section>

          <section className={styles.step}>
            <h2>
              <span className={styles.num}>2</span> How should the show run?
            </h2>
            <fieldset className={styles.choice}>
              <legend>Show type</legend>
              <div className={styles.chips}>
                {PRESET_CHOICES.map(([value, shown]) => (
                  <label key={value} className={preset === value ? styles.chipOn : styles.chip}>
                    {/* onClick, not onChange: a click on the chosen preset re-applies it. */}
                    <input type="radio" name="preset" checked={preset === value} onChange={() => {}} onClick={() => pick(value)} />
                    {shown}
                  </label>
                ))}
              </div>
            </fieldset>
            <p className={styles.help}>
              {preset === "face"
                ? setup.rateLines
                  ? "Face reward: the camera reads your smile. You also rate every line (changed in More options)."
                  : "Face reward: the camera reads your smile and you rate whole bits only."
                : "Classic: press a key after every line."}
            </p>
            {preset === "face" && faceLimits}
            {faceStale && <p className={styles.help}>The camera was turned off after the last show. Click Face reward again to turn it on.</p>}

            <label className={styles.consent}>
              <input type="checkbox" checked={setup.consent} onChange={(e) => set({ consent: e.target.checked })} />
              Record the audience&apos;s sound. Tick only if they were told and said yes.
            </label>
          </section>

          <section className={styles.step}>
            <h2>
              <span className={styles.num}>3</span> Who reacts to the jokes?
            </h2>
            <div className={styles.rooms}>
              {ROOMS.map(({ value, title, body }) => (
                <label key={value} className={setup.room === value ? styles.roomOn : styles.room}>
                  <input type="radio" name="room" checked={setup.room === value} onChange={() => set({ room: value })} />
                  <strong>{title}</strong>
                  {/* Follows the Rating choice, so a whole-bits-only show doesn't promise a key after every joke. */}
                  <span>{value === "live" && setup.rateLines === false ? "People are watching. After each bit you press one key for how the room took the whole bit." : body}</span>
                </label>
              ))}
            </div>
          </section>

          <section className={styles.step}>
            <h2>
              <span className={styles.num}>4</span> Your name
            </h2>
            <input
              className={styles.text}
              value={setup.operator}
              onChange={(e) => set({ operator: e.target.value })}
              placeholder="e.g. Jane Doe"
              aria-label="Your name"
              required
            />
            <p className={styles.help}>The comic or producer running this show. Saved with the show so we know who ran it.</p>
          </section>

          {/* Closed by default; both panels still mount, so their defaults reach the setup unopened. */}
          <details className={styles.more}>
            <summary>More options (you can skip these)</summary>
            <label className={styles.consent}>
              <input type="checkbox" checked={setup.rateLines !== false} onChange={(e) => set({ rateLines: e.target.checked })} />
              Rate every line too (overrides the show type; face-reward shows rate whole bits only).
            </label>
            {delegateChoice}
            <WriterPicker onChange={(choice) => set(choice)} />
            <TonightPanel bits={setup.bits} onChange={(tonight) => set({ tonight })} />
          </details>

          <button type="submit" className={styles.go} disabled={!setup.operator.trim()}>
            {startLabel}
          </button>
          <Link href="/face-check" className={styles.help}>Face check (Exp 54)</Link>
          {!setup.operator.trim() && <p className={styles.help}>Type your name in step 4 to start.</p>}
        </form>
      )}

      {DEMO && (
        // Hidden, not unmounted, during a show: the picks survive it and the news is not fetched again.
        <div className={styles.form} hidden={showing}>
          <form className={styles.form} onSubmit={onSubmit}>
            <section className={styles.step}>
              {askForToken && (
                <p className={styles.help}>
                  {trialUsed ? "That was your free show, thanks for watching!" : "You need a token to play."}{" "}
                  {VIDEO_URL && (
                    <>
                      <a href={VIDEO_URL} target="_blank" rel="noopener noreferrer">
                        Watch a video of a show
                      </a>
                      .{" "}
                    </>
                  )}
                  {REQUEST_URL &&
                    `${trialUsed ? "Want more?" : ""} Ask for a token below: ${left.per_token ? `${left.per_token} shows, ` : ""}good for 7 days.`}
                </p>
              )}
              {onTrial && !askForToken ? (
                <p className={styles.help}>This one&apos;s on us: you get one free show, no token needed.</p>
              ) : (
                <label className={styles.field}>
                  <span>Demo token</span>
                  {/* Masked: visitors record and share their screens. */}
                  <input
                    type="password"
                    value={onTrial ? "" : (setup.code ?? "")} // or a pasted token would join the built-in one
                    onChange={(e) => set({ code: e.target.value })}
                    autoCapitalize="none"
                    autoComplete="off"
                    spellCheck={false}
                    required
                  />
                </label>
              )}
              {roomChoices}
              <WriterPicker
                onChange={(choice) => set(choice)}
                onList={setWriters}
                more={
                  <>
                    <label className={styles.consent}>
                      <input type="checkbox" checked={!!setup.rateLines} onChange={(e) => set({ rateLines: e.target.checked })} />
                      Rate every joke too, not only each bit
                    </label>
                    {delegateChoice}
                  </>
                }
              >
                {/* A fixed height, so Start stays put when the news arrives. */}
                <div className={styles.news}>
                  <TonightPanel bits={setup.bits} token={setup.code} onChange={(tonight) => set({ tonight })} />
                </div>
              </WriterPicker>
              <div className={styles.smile}>
                <p>
                  <strong>Smile for the robot?</strong> It can&apos;t hear you laugh. Turn on your camera and help us find out if a
                  smile says as much as a rating. At the end, you&apos;ll see when you smiled.
                </p>
                <label className={styles.consent}>
                  <input type="checkbox" checked={!!setup.face} onChange={(e) => set({ face: e.target.checked })} />
                  Yes, use my camera
                </label>
                <p className={styles.help}>Your video stays on your device. We only keep numbers.</p>
                {setup.face && faceLimits}
              </div>
            </section>
            {left.today !== undefined && (
              <div className={styles.beforeStart} role="status">
                {left.today === 0 || left.token === 0 ? (
                  <p>
                    <strong>{left.token === 0 ? "Your token has no shows left." : "No shows left today."}</strong>
                  </p>
                ) : (
                  <>
                    <p>
                      <strong>
                        {left.today} {left.today === 1 ? "show" : "shows"} left today, shared by everyone.
                      </strong>
                      {typeof left.token === "number" && ` Your token has ${left.token} left in total.`}
                    </p>
                    {left.free === 0 ? (
                      <p>
                        {left.at_once === 1 ? "The robot is" : `All ${left.at_once} robots are`} on stage right now. One should be
                        free in a few minutes.
                      </p>
                    ) : (
                      (left.at_once ?? 1) > 1 && <p>Up to {left.at_once} people can watch at once, each with their own show.</p>
                    )}
                    <p>
                      Each one runs on a paid GPU and counts even if you leave early, so please stay for the whole show. Short on
                      time? Pick 3 bits.
                    </p>
                  </>
                )}
              </div>
            )}
            <button type="submit" className={styles.go} disabled={!setup.code?.trim()}>
              {startLabel}
            </button>
          </form>
          {/* No noreferrer: a form service may check which site a request came from. */}
          {askForToken && REQUEST_URL && (
            <form className={styles.form} action={REQUEST_URL} method="POST" target="_blank">
              <section className={styles.step}>
                <label className={styles.field}>
                  <span>Name</span>
                  <input name="name" autoComplete="name" required />
                </label>
                <label className={styles.field}>
                  <span>Email</span>
                  <input name="email" type="email" autoComplete="email" required />
                </label>
                <label className={styles.field}>
                  <span>Where did you find this? (optional)</span>
                  <input name="message" />
                </label>
                <button type="submit" className={styles.secondary}>
                  Request a token
                </button>
                <p className={styles.help}>A form service emails these to the author, who uses them only to send you a token.</p>
              </section>
            </form>
          )}
        </div>
      )}
    </main>
  );
}
