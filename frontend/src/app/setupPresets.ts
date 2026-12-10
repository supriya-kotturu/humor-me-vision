// The setup form's show types. A preset sets the face and the rating rule; "Rate every line too" in More options overrides the latter.
export type Preset = "classic" | "face";

export type PresetSetup = { face: boolean; rateLines: boolean };

export const PRESETS: Record<Preset, PresetSetup> = {
  classic: { face: false, rateLines: true },
  face: { face: true, rateLines: false },
};

export const DEFAULT_PRESET: Preset = "face";

// What the face check (Exp 54, D-146) found the camera gets wrong, shown before a Face reward show so the viewer knows.
export const FACE_LIMITS = [
  "Smiling while you talk counts as a smile.",
  "A yawn reads as a smile.",
  "A hand over your mouth hides your smile.",
  "Looking away reads as a straight face, and leaving the frame gives no reading, so keep your face in the frame, facing the screen.",
] as const;
