import type { BrainFamily, BrainKind, BrainStrategy } from "@/lib/api/brain-types";

export interface StrategyFamily {
  id: string;
  name: string;
  /** Every spec kind the family uses. */
  kinds: readonly BrainKind[];
  detectionFamily: BrainFamily;
}

/**
 * The strategy families on the Strategies page. A family can hold several spec
 * kinds: D-line's live strategies are `d_line/v2`, its first research drafts `d_line/v1`.
 */
export const STRATEGY_FAMILIES: readonly StrategyFamily[] = [
  {
    id: "nested",
    name: "Nested Continuation",
    kinds: ["operational_nested_continuation/v1"],
    detectionFamily: "nested_continuation",
  },
  { id: "sfp", name: "SFP", kinds: ["swing_failure_pattern/v1"], detectionFamily: "sfp" },
  { id: "dline", name: "D-line", kinds: ["d_line/v1", "d_line/v2"], detectionFamily: "d_line" },
];

/** The strategies of one family, across every spec kind it uses. */
export function familyStrategies(strategies: readonly BrainStrategy[], family: StrategyFamily): BrainStrategy[] {
  return strategies.filter((s) => family.kinds.includes(s.spec.kind));
}
