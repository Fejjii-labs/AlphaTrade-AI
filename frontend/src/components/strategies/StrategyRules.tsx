import { Row } from "@/components/ui/row";
import { ruleLines } from "@/lib/strategy-rules";

/** A strategy spec as plain rule lines with units and a short explanation. */
export function StrategyRules({ spec }: { spec: object }) {
  const lines = ruleLines(spec);
  if (lines.length === 0) return <p className="text-sm text-text-muted">No rules recorded.</p>;
  return (
    <dl className="divide-y divide-border-subtle" data-testid="strategy-rules">
      {lines.map((line, index) => (
        <Row
          key={`${line.label}-${index}`}
          definition
          label={line.label}
          value={
            <>
              {line.value}
              {line.hint ? <span className="block text-xs text-text-muted">{line.hint}</span> : null}
            </>
          }
        />
      ))}
    </dl>
  );
}
