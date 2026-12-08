/**
 * One definition per carrier kind.
 *
 * Speech, thought, narration and plain lettering differ only in this table:
 * the comicaljs style, whether the carrier has white paper, and the widest
 * box it may become. The renderer and the authoring pass both read this, so a
 * new rule does not have to be repeated in three branches.
 */

export type CarrierKind = "speech" | "thought" | "narration" | "plain";

export interface CarrierSpec {
  kind: CarrierKind;
  /** the comicaljs carrier style */
  comical: "speech" | "thought" | "caption";
  /** white paper behind the words */
  filled: boolean;
  /** widest allowed box, width / height; Infinity = unconstrained */
  maxAspect: number;
  /** human label, used by diagnostics */
  label: string;
}

const SPECS: Record<CarrierKind, CarrierSpec> = {
  speech: { kind: "speech", comical: "speech", filled: true, maxAspect: 3, label: "말풍선" },
  thought: { kind: "thought", comical: "thought", filled: true, maxAspect: 2.5, label: "생각 말풍선" },
  narration: { kind: "narration", comical: "caption", filled: true, maxAspect: 4, label: "내레이션" },
  plain: { kind: "plain", comical: "speech", filled: false, maxAspect: Infinity, label: "아트 레터링" },
};

/** Read the carrier from the preview shape's own style. */
export function carrierKind(style: string | undefined): CarrierKind {
  if (style === "thought") return "thought";
  if (style === "rect") return "narration";
  if (style === "plain") return "plain";
  return "speech";
}

export function carrierSpec(style: string | undefined): CarrierSpec {
  return SPECS[carrierKind(style)];
}
