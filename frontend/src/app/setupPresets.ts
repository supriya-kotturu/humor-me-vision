// The setup form's show types. A preset is a set of the four show toggles; hand-editing any of them makes it "custom".
export type Preset = "classic" | "face" | "custom";

export type Toggles = { face: boolean; smileReadout: boolean; rateLines: boolean; showLearnt: boolean };

export const PRESETS: Record<Exclude<Preset, "custom">, Toggles> = {
  classic: { face: false, smileReadout: false, rateLines: true, showLearnt: true },
  face: { face: true, smileReadout: true, rateLines: false, showLearnt: true },
};

export const DEFAULT_PRESET: Exclude<Preset, "custom"> = "face";

export const presetToggles = (preset: Preset): Partial<Toggles> => (preset === "custom" ? {} : PRESETS[preset]);

// Ticking the face also ticks its readout (still untickable); unticking it clears the readout, which needs a face.
export function editToggle(patch: Partial<Toggles>): { preset: Preset; patch: Partial<Toggles> } {
  const out = { ...patch };
  if (patch.face !== undefined) out.smileReadout = patch.face;
  return { preset: "custom", patch: out };
}
