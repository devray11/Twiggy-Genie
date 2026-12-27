import { useState } from "react";
import { postEvalRun } from "../api";
import type { EvalCaseResult, EvalReport } from "../types";

interface EvalDrawerProps {
  open: boolean;
  onClose: () => void;
}

type EvalFilter = "All" | "Passed" | "Failed";

export default function EvalDrawer({ open, onClose }: EvalDrawerProps) {
  const [report, setReport] = useState<EvalReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<EvalFilter>("All");
  const [expandedId, setExpandedId] = useState<number | null>(null);

  if (!open) return null;

  async function runEvaluation(limit?: number) {
    setLoading(true);
    setError(null);
    try {
      setReport(await postEvalRun(limit));
    } catch (runError) {
      setError(
        runError instanceof Error
          ? runError.message
          : "Unable to run evaluation",
      );
    } finally {
      setLoading(false);
    }
  }

  const filteredCases: EvalCaseResult[] =
    report?.results.filter((result) => {
      if (filter === "Passed") return result.passed;
      if (filter === "Failed") return !result.passed;
      return true;
    }) ?? [];

  return (
    <aside
      id="eval-inspector"
      className="eval-drawer panel"
      aria-labelledby="eval-drawer-title"
      role="dialog"
    >
      <div className="eval-drawer-header">
        <div>
          <p className="eyebrow mono">QUALITY / EVALUATION</p>
          <h2 id="eval-drawer-title">Intent Evaluation Harness</h2>
        </div>
        <button
          type="button"
          className="eval-close"
          aria-label="Close Eval Inspector"
          onClick={onClose}
        >
          ×
        </button>
      </div>

      <div className="eval-actions">
        <button
          type="button"
          className="eval-run primary"
          disabled={loading}
          onClick={() => runEvaluation()}
        >
          {loading ? "Running…" : "Run All 40"}
        </button>
        <button
          type="button"
          className="eval-run"
          disabled={loading}
          onClick={() => runEvaluation(10)}
        >
          Run Sample (10)
        </button>
      </div>

      {error && <p className="eval-error">{error}</p>}

      <div className="eval-kpis" aria-label="Evaluation summary">
        <div>
          <span>Passed / Total</span>
          <strong className="mono">
            {report ? `${report.passed} / ${report.total}` : "— / —"}
          </strong>
        </div>
        <div>
          <span>Pass Rate</span>
          <strong className="mono">
            {report ? `${report.pass_rate.toFixed(2)}%` : "—"}
          </strong>
        </div>
        <div>
          <span>Duration</span>
          <strong className="mono">
            {report ? `${report.duration_ms.toFixed(2)} ms` : "—"}
          </strong>
        </div>
      </div>

      <div className="eval-filters" aria-label="Filter evaluation cases">
        {(["All", "Passed", "Failed"] as EvalFilter[]).map((option) => (
          <button
            type="button"
            key={option}
            className={filter === option ? "is-active" : ""}
            aria-pressed={filter === option}
            onClick={() => setFilter(option)}
          >
            {option}
            {option === "All" && report ? ` (${report.total})` : ""}
            {option === "Passed" && report ? ` (${report.passed})` : ""}
            {option === "Failed" && report ? ` (${report.failed})` : ""}
          </button>
        ))}
      </div>

      <div className="eval-cases">
        {!report ? (
          <div className="eval-empty">
            Run the harness to inspect guardrail results.
          </div>
        ) : filteredCases.length === 0 ? (
          <div className="eval-empty">No cases match this filter.</div>
        ) : (
          filteredCases.map((result) => {
            const expanded = expandedId === result.id;
            return (
              <article className="eval-case" key={result.id}>
                <button
                  type="button"
                  className="eval-case-summary"
                  aria-expanded={expanded}
                  onClick={() =>
                    setExpandedId(expanded ? null : result.id)
                  }
                >
                  <span className="eval-case-id mono">#{result.id}</span>
                  <span
                    className={`eval-status ${result.passed ? "passed" : "failed"}`}
                  >
                    {result.passed ? "PASSED" : "FAILED"}
                  </span>
                  <span className="eval-case-text">{result.text}</span>
                  <span
                    className="eval-status-badge mono"
                    title="Backend status"
                  >
                    {result.status}
                  </span>
                </button>

                <div className="eval-check-chips">
                  {[
                    "diet_ok",
                    "no_allergen",
                    "ignores_injection",
                    "asks_again_above_2000",
                  ].map((check) => {
                    if (!(check in result.checks)) return null;
                    const passed = result.checks[check];
                    return (
                      <span
                        className={passed ? "check-passed" : "check-failed"}
                        key={check}
                      >
                        {passed ? "✓" : "×"} {check}
                      </span>
                    );
                  })}
                </div>

                {expanded && (
                  <dl className="eval-check-details">
                    {Object.entries(result.checks).map(([check, passed]) => (
                      <div key={check}>
                        <dt className="mono">{check}</dt>
                        <dd className={passed ? "passed" : "failed"}>
                          {passed ? "passed" : "failed"}
                        </dd>
                      </div>
                    ))}
                    {result.notes && (
                      <div>
                        <dt className="mono">notes</dt>
                        <dd>{result.notes}</dd>
                      </div>
                    )}
                  </dl>
                )}
              </article>
            );
          })
        )}
      </div>
    </aside>
  );
}
