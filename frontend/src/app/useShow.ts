"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { RATING_WAIT_MS, ratingAfterWait, ratingOnSaved, type ReactionKey, type RatingState, type Room } from "./reactionKeys";
import { DEMO, WS_URL } from "./config";
import { startRecorder } from "./recorder";
import { median, readoutText, summarizeBit } from "./smileReadout";
import { parseEnd, ratedBits, type EndBit, type EndSummary, type FaceSample, type Span } from "./endCharts";
import { startFaceCapture, type FaceDelegate, type FaceHandle, type FaceStats } from "./faceCapture";
import type { FaceRow } from "./faceWindow";
import { faceLost, presenceState, PRESENCE_WINDOW_S, type Presence } from "./monitorBars";

const FLASH_MS = 700;

export type ShowState = "idle" | "connecting" | "speaking" | "done" | "error";
export type EndStatus = "finished" | "aborted";
export type { RatingState };
// Who wrote a line (D-138): generated is the only one the writer made for this show; the rest are placeholders.
export type LineSource = "generated" | "bridge" | "bank" | "cached";
// `bit` is the joke line's bit, 0-based; null for filler, when `lastBit` is the bit played before it (null before the
// first); undefined from an old server that does not say.
export type Lyrics = {
  prev: string;
  current: string;
  next: string | null;
  source: LineSource;
  bit?: number | null;
  lastBit: number | null;
};
const NO_LYRICS: Lyrics = { prev: "", current: "", next: null, source: "generated", bit: null, lastBit: null };
const SOURCES: LineSource[] = ["generated", "bridge", "bank", "cached"];

// joke is null for the whole-bit rating asked after a bit's last line (D-136).
export type ReactionWindow = { bit: number; joke: number | null };

// What the end screen draws (D-145 addendum). `face` is null unless the smile readout was on: showing the operator their
// smile is what the readout setting is about, so a show without it must not show one afterwards either.
export type ShowSummary = EndSummary & { face: { rows: FaceSample[]; spans: Span[]; bits: EndBit[] } | null };

export type ShowSetup = {
  venue: string;
  energy: string;
  age: string;
  operator: string;
  room: Room;
  consent: boolean;
  bits: number; // how many bits the show plays, 1 to 8
  code?: string; // the demo token; the server ignores it outside demo mode
  // Read the operator's face in the browser for the reward (D-145); numbers only, never an image.
  face?: boolean;
  faceDelegate?: FaceDelegate;
  // Ask for a key after every line (default). Off: only the whole-bit rating, so the face is a natural reaction (D-145).
  rateLines?: boolean;
  // The joke writer the operator picked (D-127); left out when the backend offers no choice.
  writer?: string;
  // The writer version and the distinct pick (D-129); left out when the backend offers no choice.
  prompt?: string;
  distinct?: boolean;
  // What the operator approved on the pre-show panel (D-119); left out when nothing was approved.
  // Show the lines on screen (D-138), and with them the smile readout. Its state at Start is logged as
  // `show_start.smile_readout`; later flips are sent as `view` messages.
  debug?: boolean;
  tonight?: { facts: string[]; market: string | null; gists: string[] };
};

export function useShow() {
  const [state, setState] = useState<ShowState>("idle");
  const [lyrics, setLyrics] = useState<Lyrics>(NO_LYRICS);
  const [analyser, setAnalyser] = useState<AnalyserNode | null>(null);
  const [room, setRoom] = useState<Room | null>(null);
  const [reactionWindow, setReactionWindow] = useState<ReactionWindow | null>(null);
  const [pressed, setPressed] = useState<ReactionKey | null>(null);
  const [flash, setFlash] = useState<ReactionKey | null>(null);
  const [notice, setNotice] = useState("");
  const [writer, setWriter] = useState("");
  const [endStatus, setEndStatus] = useState<EndStatus | null>(null);
  const [rating, setRating] = useState<RatingState | null>(null);
  const [paused, setPaused] = useState(false);
  const [faceOn, setFaceOn] = useState(false);
  const [faceStats, setFaceStats] = useState<FaceStats | null>(null);
  // Its own state, not the shared notice, which every line clears: the operator must see it for the whole show.
  const [faceError, setFaceError] = useState("");
  // Shown only once the bit rating window has closed, so it can't anchor or correct the rating.
  const [smileLine, setSmileLine] = useState("");
  const [summary, setSummary] = useState<ShowSummary | null>(null);
  const ratingTimer = useRef<ReturnType<typeof setTimeout> | null>(null); // the wait for `rating_saved`
  // Kept whenever the face is on, for the end chart; numbers already in the browser, nothing new is captured.
  const faceKept = useRef({ rows: [] as FaceSample[], spans: new Map<number, Span>(), keys: new Map<number, string>() });
  const smile = useRef({ bit: null as number | null, rows: [] as { smile: number; present: boolean }[], means: [] as number[], held: "" });
  // What the browser last asked for and the server has not answered yet, so a refusal can be undone.
  const pendingPauseRef = useRef<"pause" | "resume" | null>(null);
  const pausedRef = useRef(false);
  useEffect(() => {
    pausedRef.current = paused;
  }, [paused]);
  const socketRef = useRef<WebSocket | null>(null);
  const contextRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  // Mirrors of state so `react` reads the current window without waiting for a re-render.
  const windowRef = useRef<ReactionWindow | null>(null);
  const roomRef = useRef<Room | null>(null);
  const flashTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const stopMicRef = useRef<(() => void) | null>(null);
  const [soundOff, setSoundOff] = useState(false); // the browser stopped the audio, not the operator's pause
  const checkSound = useCallback(() => setSoundOff(contextRef.current?.state !== "running" && !pausedRef.current), []);

  const micToken = useRef(0);
  const stopFaceRef = useRef<(() => void) | null>(null);
  // Debug view's face monitor (D-146 addendum): the latest row and the bit's running smile, the landmarks to draw and the
  // camera stream to show. All stay in this tab; nothing here is sent, logged or stored.
  const [monitor, setMonitor] = useState<{ row: FaceRow; bitMean: number | null } | null>(null);
  const [faceView, setFaceView] = useState<{ stream: MediaStream; contours: number[] } | null>(null);
  const landmarks = useRef<Float32Array | null>(null);
  // Whether a face is being found, from the last few seconds of rows; shown while the show gets ready, in both views.
  const [presence, setPresence] = useState<Presence>("missing");
  const recent = useRef<{ t: number; present: boolean }[]>([]);
  // Mid-show: no face for FACE_LOST_S, from this tab's clock, so rows that stop coming count as no face too.
  const [faceMissing, setFaceMissing] = useState(false);
  const lastSeen = useRef<number | null>(null);
  const lostTimer = useRef<ReturnType<typeof setInterval> | null>(null);
  const monitorOn = useRef(false);
  const faceHandle = useRef<FaceHandle | null>(null);
  const faceToken = useRef(0);

  const stopFace = useCallback(() => {
    faceToken.current++; // a camera still opening must stop as soon as it opens
    stopFaceRef.current?.();
    stopFaceRef.current = null;
    faceHandle.current = null;
    landmarks.current = null;
    setFaceView(null);
    setMonitor(null);
    recent.current = [];
    setPresence("missing");
    if (lostTimer.current) clearInterval(lostTimer.current);
    lostTimer.current = null;
    lastSeen.current = null;
    setFaceMissing(false);
    setFaceOn(false);
    setFaceStats(null);
  }, []);

  const stopMic = useCallback(() => {
    micToken.current++; // a microphone still opening must stop as soon as it opens
    stopMicRef.current?.();
    stopMicRef.current = null;
  }, []);

  useEffect(
    () => () => {
      stopMicRef.current?.();
      faceToken.current++; // a camera still opening must not start after the page is gone
      stopFaceRef.current?.();
      const socket = socketRef.current;
      if (socket) {
        socket.onclose = null;
        socket.close();
      }
      contextRef.current?.close();
      if (flashTimer.current) clearTimeout(flashTimer.current);
      if (ratingTimer.current) clearTimeout(ratingTimer.current);
      if (lostTimer.current) clearInterval(lostTimer.current);
    },
    [],
  );

  // A call, a locked screen or an app switch can suspend the audio. The line then never ends, `played` is never sent and
  // the server waits for good, so the audio is resumed on return or on any tap. The demo also keeps the screen awake,
  // since a visitor only watches; the browser drops that lock when the page is hidden.
  const running = state === "connecting" || state === "speaking";
  useEffect(() => {
    const context = contextRef.current;
    if (!running || !context) return;
    let lock: WakeLockSentinel | undefined;
    let over = false;
    const stayAwake = () => {
      if (!DEMO) return;
      navigator.wakeLock?.request("screen").then(
        (held) => {
          if (over) void held.release();
          else lock = held;
        },
        () => {}, // refused (low battery, say): the show still works
      );
    };
    const resume = () => {
      if (!pausedRef.current) void context.resume();
    };
    const onVisibility = () => {
      if (document.visibilityState !== "visible") return;
      resume();
      stayAwake();
    };
    stayAwake();
    context.addEventListener("statechange", checkSound);
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pointerdown", resume);
    return () => {
      over = true;
      void lock?.release();
      context.removeEventListener("statechange", checkSound);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pointerdown", resume);
    };
  }, [running, checkSound]);

  // Whether the operator could see the lines, and so the smile score, from now on; the log keeps it (invariant 6).
  const sendView = useCallback((lines: boolean) => {
    const socket = socketRef.current;
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "view", lines }));
  }, []);

  const setMonitorOn = useCallback((on: boolean) => {
    monitorOn.current = on;
    faceHandle.current?.setLandmarks(on);
    if (!on) {
      landmarks.current = null;
      setMonitor(null);
    }
  }, []);

  const closeWindow = useCallback(() => {
    windowRef.current = null;
    setReactionWindow(null);
    setPressed(null);
  }, []);

  const start = useCallback(
    (setup: ShowSetup) => {
      // Without this an iPhone's silent switch mutes Web Audio. Only Safari has it.
      const session = (navigator as Navigator & { audioSession?: { type: string } }).audioSession;
      if (DEMO && session) session.type = "playback";
      // Browsers only allow audio that begins from a click, so the context is created here.
      const context = contextRef.current ?? new AudioContext();
      contextRef.current = context;
      void context.resume();
      let node = analyserRef.current;
      if (!node) {
        node = context.createAnalyser();
        node.fftSize = 2048;
        node.smoothingTimeConstant = 0.75;
        node.connect(context.destination);
        analyserRef.current = node;
      }
      setAnalyser(node);
      setLyrics(NO_LYRICS);
      setNotice("");
      setWriter("");
      setEndStatus(null);
      if (ratingTimer.current) clearTimeout(ratingTimer.current);
      setRating(null);
      setFlash(null);
      setPaused(false);
      setSoundOff(false);
      pendingPauseRef.current = null;
      smile.current = { bit: null, rows: [], means: [], held: "" };
      faceKept.current = { rows: [], spans: new Map(), keys: new Map() };
      setSummary(null);
      setSmileLine("");
      closeWindow();
      roomRef.current = setup.room;
      setRoom(setup.room);
      setState("connecting");

      // A late close from the previous show must not touch this one's window or state.
      stopMic();
      stopFace();
      const old = socketRef.current;
      if (old) {
        old.onopen = old.onclose = old.onerror = old.onmessage = null;
        old.close();
      }
      const socket = new WebSocket(WS_URL);
      socket.binaryType = "arraybuffer";
      socketRef.current = socket;
      let finished = false;
      let failed = false;

      // Opened at launch, not at the first line, so the model and camera are ready before the neutral-face baseline
      // starts. Rows sent before the server opens the show's log are dropped there, harmlessly.
      setFaceError("");
      // Told to the server so the log says why a show has no face rows; sent once the socket is open.
      const faceReports: object[] = [];
      const reportFace = (state: "failed" | "stopped", error: unknown) => {
        const report = { type: "face_status", state, reason: error instanceof Error ? error.message : String(error) };
        if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(report));
        else faceReports.push(report);
      };
      if (setup.face) {
        const token = ++faceToken.current;
        const why = (error: unknown) => (error instanceof Error ? error.message : String(error));
        startFaceCapture(setup.faceDelegate ?? "CPU", {
          onRow: (row) => {
            if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(row));
            if (smile.current.bit !== null) smile.current.rows.push(row);
            if (row.present) lastSeen.current = Date.now();
            recent.current = [...recent.current.filter((r) => r.t > row.t - PRESENCE_WINDOW_S), { t: row.t, present: row.present }];
            setPresence(presenceState(recent.current.map((r) => r.present)));
            if (monitorOn.current) setMonitor({ row, bitMean: summarizeBit(smile.current.rows)?.mean ?? null });
            faceKept.current.rows.push({ t: row.t, smile: row.smile, present: row.present });
          },
          onStats: setFaceStats,
          onLandmarks: (points) => (landmarks.current = points),
          onError: (error) => {
            if (token !== faceToken.current) return;
            reportFace("stopped", error);
            stopFaceRef.current = null;
            faceHandle.current = null;
            landmarks.current = null;
            setFaceView(null);
            setMonitor(null);
            setFaceOn(false);
            setFaceError(
              DEMO ? "Smile tracking stopped. The show goes on." : `Face reading stopped (${why(error)}). No face rows from here on.`,
            );
          },
        }).then(
          (stop) => {
            const live = socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING;
            if (token === faceToken.current && live) {
              stopFaceRef.current = stop;
              faceHandle.current = stop;
              stop.setLandmarks(monitorOn.current);
              setFaceView({ stream: stop.stream, contours: stop.contours });
              setFaceOn(true);
              const since = Date.now();
              lastSeen.current = null;
              if (lostTimer.current) clearInterval(lostTimer.current);
              lostTimer.current = setInterval(() => setFaceMissing(faceLost(lastSeen.current, since, Date.now())), 1000);
            } else stop();
          },
          (error) => {
            if (token !== faceToken.current) return;
            reportFace("failed", error);
            setFaceError(
              DEMO
                ? "Couldn't use your camera, so no smile tracking this show. The show goes on."
                : `Couldn't read your face (${why(error)}). The show goes on without face rows.`,
            );
          },
        );
      }

      socket.onopen = () => {
        socket.send(
          JSON.stringify({
            type: "start",
            context: { venue: setup.venue, energy: setup.energy, age: setup.age },
            room: setup.room,
            operator: setup.operator.trim(),
            consent: setup.consent,
            bits: setup.bits,
            ...(setup.code ? { code: setup.code.trim() } : {}),
            rate_lines: setup.rateLines ?? true,
            face: !!setup.face,
            smile_readout: !!setup.face && !!setup.debug,
            show_learnt: true, // the end screen always shows what the robot learnt (D-145)
            face_delegate: setup.faceDelegate ?? "CPU",
            ...(setup.writer ? { writer: setup.writer } : {}),
            ...(setup.prompt ? { prompt: setup.prompt } : {}),
            ...(setup.distinct !== undefined ? { distinct: setup.distinct } : {}),
            ...(setup.tonight ? { tonight: setup.tonight } : {}),
          }),
        );
        for (const report of faceReports) socket.send(JSON.stringify(report));
      };
      socket.onerror = () => {
        failed = true;
        setState("error");
      };
      socket.onclose = () => {
        stopMic();
        stopFace();
        pendingPauseRef.current = null;
        setPaused(false); // nobody is left to resume the show, and the context must not stay suspended
        void context.resume();
        closeWindow();
        if (finished) {
          setRating((r) => (r === "ask" || r === "saving" ? "skipped" : r)); // nobody left to take the rating
          return;
        }
        if (failed) return;
        // The server logs a dropped show as aborted; the operator must see that too.
        setEndStatus("aborted");
        setNotice(DEMO ? "Lost the connection to the robot. Please try again." : "Lost the connection to the backend.");
        setState("done");
      };
      socket.onmessage = async (event) => {
        if (typeof event.data === "string") {
          const msg = JSON.parse(event.data);
          if (msg.type === "line") {
            // Old servers send only `text`; a source we don't know is shown as a placeholder, not as written for the show.
            const source: LineSource = msg.source === undefined ? "generated" : SOURCES.includes(msg.source) ? msg.source : "bank";
            const next = typeof msg.next_text === "string" ? msg.next_text : null;
            const bit: number | null | undefined = typeof msg.bit === "number" || msg.bit === null ? msg.bit : undefined;
            if (typeof bit === "number" && bit !== smile.current.bit) {
              const now = Date.now() / 1000;
              if (!faceKept.current.spans.has(bit)) faceKept.current.spans.set(bit, { bit, start: now, end: now });
              smile.current.bit = bit; // the bit's span starts at its first line and ends when its rating window opens
              smile.current.rows = [];
              smile.current.held = "";
            }
            setLyrics((old) => ({ prev: old.current, current: msg.text, next, source, bit, lastBit: bit ?? old.lastBit }));
            setNotice("");
            setState("speaking");
            checkSound();
          } else if (msg.type === "reaction_window" || msg.type === "bit_window") {
            if (msg.type === "bit_window") {
              const s = smile.current;
              if (msg.state === "open") {
                const span = faceKept.current.spans.get(msg.bit);
                if (span) span.end = Date.now() / 1000;
                setSmileLine(""); // the last bit's score stays up through this bit, but never while it is being rated
                const bit = summarizeBit(s.rows);
                s.held = readoutText(msg.bit, bit, median(s.means));
                if (bit) s.means.push(bit.mean);
                s.bit = null; // rows between this window and the next bit's first line belong to no bit
                s.rows = [];
              } else if (s.held) {
                // On close, not on the press: the hold after a press still takes a corrected key, and a score seen
                // then could change the rating it is meant to stay independent of.
                setSmileLine(s.held);
                s.held = "";
              }
            }
            if (msg.state === "open") {
              windowRef.current = { bit: msg.bit, joke: msg.type === "bit_window" ? null : msg.joke };
              setReactionWindow(windowRef.current);
              setPressed(null);
            } else {
              closeWindow();
            }
          } else if (msg.type === "writer") {
            setWriter(msg.model);
          } else if (msg.type === "sim_reaction") {
            if (msg.joke === null) faceKept.current.keys.set(msg.bit, msg.key);
            setFlash(msg.key);
            if (flashTimer.current) clearTimeout(flashTimer.current);
            flashTimer.current = setTimeout(() => setFlash(null), FLASH_MS);
          } else if (msg.type === "record") {
            // The server asked because the operator ticked consent; it waits for the first chunk before the show.
            const token = ++micToken.current;
            const send = (msg: object) => {
              if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(msg));
            };
            startRecorder({
              onChunk: (pcm) => {
                if (socket.readyState === WebSocket.OPEN) socket.send(pcm);
              },
              onStart: (start) => send({ type: "audio_start", ...start }),
              onHealth: (health) => send({ type: "audio_health", ...health }),
              onFail: (reason) =>
                send({ type: "audio_failed", reason: `Recording failed (${reason}), so the rest of this show is not recorded.` }),
            }).then(
              (stop) => {
                if (token === micToken.current && socket.readyState === WebSocket.OPEN) stopMicRef.current = stop;
                else stop(); // the server gave up or the show ended while the microphone was opening
              },
              (error) => {
                if (token !== micToken.current || socket.readyState !== WebSocket.OPEN) return;
                const why = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
                socket.send(JSON.stringify({ type: "audio_failed", reason: `Couldn't record (${why}), so this show is not recorded.` }));
              },
            );
          } else if (msg.type === "record_stop") {
            stopMic();
            if (msg.reason) setNotice(String(msg.reason));
          } else if (msg.type === "error") {
            setNotice(String(msg.message));
            if (msg.about === "start") {
              finished = true; // refused, so no show ran: back to the form, not the "lost connection" path
              setState("idle");
              socket.close();
              return;
            }
            if (ratingTimer.current) clearTimeout(ratingTimer.current);
            setRating((r) => (r === "saving" || r === "unconfirmed" ? "ask" : r)); // a refused rating can be tried again
            // Only the server's refusal of our own pause or resume (`about: "pause"`) undoes it; any other error
            // arriving meanwhile must not flip the state.
            const refused = msg.about === "pause" ? pendingPauseRef.current : null;
            if (msg.about === "pause") pendingPauseRef.current = null;
            if (refused) {
              setPaused(refused === "resume");
              void (refused === "resume" ? context.suspend() : context.resume());
            }
          } else if (msg.type === "pause_state") {
            pendingPauseRef.current = null;
            setPaused(msg.paused === true);
            void (msg.paused === true ? context.suspend() : context.resume());
          } else if (msg.type === "rating_saved") {
            if (ratingTimer.current) clearTimeout(ratingTimer.current);
            setRating(ratingOnSaved);
            socket.close();
          } else if (msg.type === "show_end") {
            finished = true;
            pendingPauseRef.current = null;
            setPaused(false);
            void context.resume();
            stopMic();
            stopFace();
            closeWindow();
            setEndStatus(msg.status === "aborted" ? "aborted" : "finished");
            const kept = faceKept.current;
            const parsed = parseEnd(msg);
            setSummary({
              ...parsed,
              face: setup.face ? { rows: kept.rows, spans: [...kept.spans.values()], bits: ratedBits(kept.keys, parsed.bits) } : null,
            });
            setState("done");
            // The socket stays open for the rating row, unless the show died before it had a log: then there is
            // nothing to rate, and the failure notice must stay on screen.
            if (msg.ratable === true) setRating("ask");
            else socket.close();
          }
          return;
        }
        const played = () => {
          if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ type: "played" }));
        };
        try {
          const audio = await context.decodeAudioData(event.data);
          const source = context.createBufferSource();
          source.buffer = audio;
          source.connect(node);
          source.onended = played;
          source.start();
        } catch {
          // The server waits for `played` before the next line; without it the show hangs.
          setNotice("Couldn't play that line, so it was skipped.");
          played();
        }
      };
    },
    [closeWindow, stopMic, stopFace, checkSound],
  );

  // Pausing freezes playback: the line in progress stops mid-word, and the server waits for its `played` without a
  // time limit, so nothing new starts. A reaction window already open still closes on the server's clock. The room
  // recording keeps running, since it has its own capture path. The server logs the pause on the show clock and drops
  // the label of any joke that was playing (D-92); it answers `pause_state`, or `error` when the show can't pause.
  const togglePause = useCallback(() => {
    const context = contextRef.current;
    const socket = socketRef.current;
    if (!context || socket?.readyState !== WebSocket.OPEN || pendingPauseRef.current) return;
    const kind = pausedRef.current ? "resume" : "pause";
    pendingPauseRef.current = kind;
    pausedRef.current = kind === "pause";
    setPaused(pausedRef.current);
    void (kind === "pause" ? context.suspend() : context.resume());
    socket.send(JSON.stringify({ type: kind }));
  }, []);

  // Only a Live show with an open window sends; a simulated room answers for itself.
  const react = useCallback((key: ReactionKey) => {
    const open = windowRef.current;
    const socket = socketRef.current;
    if (roomRef.current !== "live" || !open || socket?.readyState !== WebSocket.OPEN) return false;
    socket.send(
      JSON.stringify(
        open.joke === null
          ? { type: "bit_label", bit: open.bit, key }
          : { type: "reaction", bit: open.bit, joke: open.joke, key },
      ),
    );
    if (open.joke === null) faceKept.current.keys.set(open.bit, key); // the last press wins, as on the server
    setPressed(key);
    return true;
  }, []);

  const rate = useCallback((value: number | null) => {
    const socket = socketRef.current;
    if (value === null || socket?.readyState !== WebSocket.OPEN) {
      setRating("skipped");
      socket?.close();
      return;
    }
    setRating("saving");
    socket.send(JSON.stringify({ type: "rating", value }));
    if (ratingTimer.current) clearTimeout(ratingTimer.current);
    ratingTimer.current = setTimeout(() => setRating(ratingAfterWait), RATING_WAIT_MS);
  }, []);

  return {
    state, lyrics, analyser, start, room, reactionWindow, pressed, flash, notice, endStatus, rating, rate, react,
    paused, togglePause, writer, faceOn, faceStats, faceError, smileLine, summary, sendView,
    monitor, faceView, landmarks, setMonitorOn, presence, faceMissing, soundOff,
  };
}
