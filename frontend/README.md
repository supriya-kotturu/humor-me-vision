# frontend/

Next.js UI for the live show: a single operator screen.

- **Voice wave**: full-width frequency bars from the robot's TTS audio, mirrored from the centre and tapered to the edges, lilac at the centre to electric blue at the edges; one solid line when silent. Its colours never depend on the comedy mode.
- **Look**: lilac-tinted dark theme in JetBrains Mono; audience mode shows only the wave (D-138). Screenshots: [audience mode](../reports/figures/operator-ui.png), [debug mode](../reports/figures/operator-ui-debug.png) (the lines as synced lyrics; amber is a placeholder line).
- **Before a show**: three numbered steps in plain words: who is in the audience (venue, mood, ages as buttons), who reacts (Practice = simulated room, Real audience = live), and the operator's name. A consent box ("Record the audience's sound. Tick only if they were told and said yes.") turns on room recording for that show only; without it nothing is recorded. A Real audience show lists the keys and asks for confirmation first, because key presses are recorded as the room's reaction. The joke writer (D-127), writing style and "avoid sounding repetitive" box (both D-129, off by default) sit under a closed "More options" box with the Tonight panel; the writer fields are hidden unless the backend uses a local writer.
- **Tonight panel (D-119)**: shown unless the backend runs with `TONIGHT=0`. It lists the S&P 500 line (ticked), one checkbox per headline gist (all unticked), and one optional single-line input for a fact about tonight with a Check button (the safety verdict). Only what is ticked or typed goes in the `start` message as `tonight`. Hidden when the backend is off or unreachable.
- **Lines are hidden by default (D-138)**: the audience should hear the jokes, not read them. A checkbox in the setup form and a "Lines" switch in the show screen's top-right corner turn on debug mode: previous line greyed above, current line lit, next line greyed below, and lines that were not written for this show (filler, bank, earlier show) in amber with a legend. No key toggles it, because keys are reactions. A Where / Mood / Ages strip shows in both modes.
- **During a show**: the current line (debug mode only), a status line ("Now! How did the room react?" while a `reaction_window` is open) and four buttons (Big laugh W, Laugh K, Chuckle Space, Silence D) with the rubric meaning from the plan's "Reaction labels".
- **Never shown**: the director's mode (the backend doesn't send it).
- **After a show** (finished or aborted): "How did the room rate the set?" with buttons 1 to 5 and Skip. Keys 1 to 5 work only while the prompt is up and never while typing. The rating goes over the same connection as `{type: "rating", value}`; a refusal shows as a notice and the prompt stays.
- **Planned**: pairwise "which bit was better?" votes.

## Keys

Rules live in `src/app/reactionKeys.ts` (pure, one function). Keys use `event.code` (`KeyW`, `KeyK`, `Space`, `KeyD`), ignore repeats and typing in inputs, and only act in a Live show while a window is open. Space is `preventDefault`-ed so the page doesn't scroll.

**Pause:** the Pause button or `P` pauses the show; press again to resume. It suspends playback and sends `{type: "pause"}` / `{type: "resume"}`; the server logs both on the show clock and answers `pause_state`, or an `error` (shown as a notice, and the button goes back; other errors do not change it) when no show is running or it has ended. **What it does to the data:** only a joke whose line was interrupted by the pause is not counted toward the bit's reward, whatever you press for it, and its audio is left out of laugh-detector training. The show holds while paused: no new line starts, and the reaction window and the hold freeze and carry on with the time left after Resume, so you can press a key while paused or after. A pause between lines or in the reaction window therefore costs nothing (unless it is pressed within milliseconds of a line ending, which can drop that line). A show you paused or cut short is rated as usual, but its rating is not counted in the reported rating. The microphone keeps recording while paused.

- **Live:** a press sends `{type: "reaction", bit, joke, key}`; the button stays lit until the window closes and a later press moves the highlight.
- **Simulated:** buttons send nothing; the one matching `sim_reaction` lights briefly.
- **No double fire:** buttons take `tabIndex={-1}` and ignore mouse-down focus, the handler blurs whatever has focus, and a keyboard-generated click (`detail === 0`) is ignored.

## Setup and run

```sh
cd frontend
npm install
npm run dev        # http://localhost:3000
npm run build      # production build check
```

**Face reward (D-145, optional):** `npm run face:model` fetches the face model into `public/mediapipe/` once (sha256 checked; gitignored). The MediaPipe WASM is copied there from `node_modules` on install, dev and build, so nothing loads from a CDN. Ticking "Read my face" opens the camera for that show only; frames stay in the browser and only numeric `face` rows (10 a second) go over the socket. The CPU/GPU delegate is under More options (CPU default; which is faster is unmeasured). Debug view shows the camera's fps and median inference ms. `npm run test:face` checks the window summary.

The backend must be running on `http://localhost:8000` for the websocket (CORS allows
`http://localhost:3000`).

Build-time variables (set them before `npm run build`):

| Variable | Effect |
|---|---|
| `NEXT_PUBLIC_API_URL` | Backend address, default `http://localhost:8000`; the websocket address is derived (`https` gives `wss`). |
| `NEXT_PUBLIC_DEMO=1` | Public demo screen, see below. The build also fetches the face model. Set it in the environment, not only in `.env.local`, or the model is not fetched. |
| `NEXT_PUBLIC_REQUEST_URL` | Demo only: form-to-email endpoint (such as Formspree) behind the "Request a token" form. No form when unset. |
| `NEXT_PUBLIC_VIDEO_URL` | Demo only: video of a show. No link when unset. |

**Demo screen.** Demo token (masked), where, mood, ages, joke writer, today's news with one typed line, writing style and "avoid repetition" under More options, and "Track my smile". Whole-bit ratings, a live room, no sound recording, no operator name.

- A link ending `#code=...` fills the token in, then drops it from the address bar (kept in `sessionStorage` for a reload).
- News loads only once a whole token is in; it goes in the `X-Demo-Token` header. There is no refresh.
- "Track my smile" is off by default and asked again for every show. It uses the face path above: the video stays in the browser, only the numeric `face` rows are sent. The Lines switch shows the score and monitor, and the end screen a smile chart.
- What a visitor's browser may ask for is still the server's decision.

## Stack

Next.js 15.5 (App Router, TypeScript, `src/` dir, ESLint, no Tailwind). Pinned to a patched
15.5.x release (CVE-2025-66478); upgrade within 15.5 with `npm install next@15.5 eslint-config-next@15.5`.

## Structure

| Path | Role |
|---|---|
| `src/app/page.tsx` | Setup form, live-show confirmation, reaction buttons, global key listener |
| `src/app/useShow.ts` | Websocket client and show state (window, highlight, notice, end status) |
| `src/app/reactionKeys.ts` | Key mapping and the "should this key send?" rule, and the 1 to 5 rating keys |
| `src/app/Lyrics.tsx`, `RoomStrip.tsx` | Debug-mode lyrics view with source colours; the Where / Mood / Ages strip |
| `src/app/Waveform.tsx` | Canvas wave: mirrored, tapered, jagged bars with the lilac-to-blue gradient and a solid idle line |
| `src/app/recorder.ts`, `public/capture.js`, `public/resampler.js` | Room recording on the mic's capture clock, resampled to 16 kHz |
