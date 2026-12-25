// Next inlines NEXT_PUBLIC_* at build time, only where each is named in full.
export const API = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/+$/, "");
export const WS_URL = `${API.replace(/^http/, "ws")}/ws`;
// Public on purpose: the demo's plain address (the resume link) starts with it, for one show per browser. Unset: no free show.
export const TRIAL_TOKEN = process.env.NEXT_PUBLIC_TRIAL_TOKEN ?? "";
export const DEMO = process.env.NEXT_PUBLIC_DEMO === "1";
export const REQUEST_URL = process.env.NEXT_PUBLIC_REQUEST_URL;
export const VIDEO_URL = process.env.NEXT_PUBLIC_VIDEO_URL;
