// The setup form's show types. A preset sets the face and the rating rule; "Rate every line too" in More options overrides the latter.
export type Preset = "classic" | "face";

export type PresetSetup = { face: boolean; rateLines: boolean };

export const PRESETS: Record<Preset, PresetSetup> = {
  classic: { face: false, rateLines: true },
  face: { face: true, rateLines: false },
};

export const DEFAULT_PRESET: Preset = "face";
