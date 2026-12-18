import { Scale as SectionIcon } from "lucide-react";
import React, { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { apiRequest } from "../api/client";

export const FairnessPage: React.FC = () => {
  const [dim, setDim] = useState<"age_band" | "sex" | "payer_type">("age_band");
  const fairQ = useQuery({
    queryKey: ["fairness"],
    queryFn: () => apiRequest<any>("/api/v1/fairness"),
  });

  if (fairQ.isLoading) return <div className="panel">Loading fairness observatory...</div>;
  if (fairQ.isError) return <div className="banner banner-danger">{(fairQ.error as Error).message}</div>;

  const hold = fairQ.data.labeled_holdout_evaluation;
  const sub = hold.subgroups_cal?.[dim] || {};
  const pol = hold.policy_comparison || {};
  const policy = hold.policy_summary || {};
  const official = policy.unconstrained_top50;
  const floor8 = policy.floor8_u40;
  const testDimKey = dim === "age_band" ? "age" : dim;
  const testGroups = fairQ.data.unlabeled_test_demographic_and_prediction_summary?.groups?.[testDimKey] || [];

  return (
    <div className="workspace-stack">
      <div className="banner banner-warn">
        <span>
          Evaluation Cohort: <strong className="mono">{hold.cohort}</strong> (n={hold.n_encounters}, semi-independent due to Phase 1 aggregate exposure). This prototype has not established clinical fairness or generalizability.
        </span>
      </div>

      <div className="panel" style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
        <strong style={{ fontSize: 12.5 }}>Subgroup Dimension:</strong>
        {(["age_band", "sex", "payer_type"] as const).map((d) => (
          <button key={d} type="button" aria-pressed={dim === d} className={`btn btn-sm ${dim === d ? "btn-primary" : ""}`} onClick={() => setDim(d)}>
            {d === "age_band" ? "Age band" : d === "payer_type" ? "Payer type" : "Sex"}
          </button>
        ))}
      </div>

      <div className="panel" style={{ marginBottom: 14 }}>
        <div className="panel-header">
          <h2 className="panel-title"><SectionIcon className="section-icon" size={18} aria-hidden="true" />Labeled Validation Subgroup Metrics ({dim.replaceAll("_", " ")})</h2>
        </div>
        <div className="table-wrap">
          <table className="clinical">
            <thead>
              <tr>
                <th>Group</th>
                <th>n</th>
                <th>Unplanned</th>
                <th>Observed Rate</th>
                <th>Mean Pred</th>
                <th>AUC-PR</th>
                <th>ROC-AUC</th>
                <th>Recall@50</th>
                <th>Call Share</th>
                <th>ECE</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(sub).map(([lv, v]: [string, any]) => (
                <tr key={lv}>
                  <td><strong>{lv}</strong></td>
                  <td className="mono">{v.n}</td>
                  <td className="mono">{v.n_unplanned}</td>
                  <td className="mono">{(v.observed_rate * 100).toFixed(2)}%</td>
                  <td className="mono">{(v.mean_predicted * 100).toFixed(2)}%</td>
                  <td className="mono">{v.auc_pr?.toFixed(3) ?? "n/a"}</td>
                  <td className="mono">{v.auc_roc?.toFixed(3) ?? "n/a"}</td>
                  <td className="mono">{v.recall_at_50_pooled != null ? `${(v.recall_at_50_pooled * 100).toFixed(1)}%` : "n/a"}
                      {v.recall_at_50_pooled != null && <div className="comparison-bar" aria-hidden="true"><span style={{ width: `${100 * v.recall_at_50_pooled}%` }} /></div>}
                    </td>
                  <td className="mono">{(v.share_of_call_list * 100).toFixed(1)}%
                      {v.share_of_call_list != null && <div className="comparison-bar" aria-hidden="true"><span style={{ width: `${100 * v.share_of_call_list}%` }} /></div>}
                    </td>
                  <td className="mono">{v.ece?.toFixed(4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {dim === "age_band" && (
        <div className="panel" style={{ marginBottom: 14 }}>
          <div className="panel-header">
            <h2 className="panel-title">Simulated Allocation Policy Comparison (Reserved &lt;40 Slots vs Official Top-50)</h2>
          </div>
          {official && floor8 && (
            <p className="panel-sub">
              Reserving 8 weekly slots for patients under 40 reached {floor8.total_unplanned_readmissions_reached} of the cohort&apos;s unplanned readmissions, compared with {official.total_unplanned_readmissions_reached} for the official top 50. Under-40 recall changed from {(official.u40_recall50 * 100).toFixed(1)}% to {(floor8.u40_recall50 * 100).toFixed(1)}%. This is a retrospective simulation and is not applied to the live call list.
            </p>
          )}
          <div className="table-wrap">
            <table className="clinical">
              <thead>
                <tr>
                  <th>Age Band</th>
                  <th>Official Recall@50</th>
                  <th>5-Slot Floor Recall@50</th>
                  <th>8-Slot Floor Recall@50</th>
                  <th>Official Share</th>
                  <th>5-Slot Floor Share</th>
                  <th>8-Slot Floor Share</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(pol).map(([b, r]: [string, any]) => (
                  <tr key={b}>
                    <td><strong>{b}</strong></td>
                    <td className="mono">{(r.official_recall50 * 100).toFixed(1)}%</td>
                    <td className="mono">{(r.floor5_u40_recall50 * 100).toFixed(1)}%</td>
                    <td className="mono">{(r.floor8_u40_recall50 * 100).toFixed(1)}%</td>
                    <td className="mono">{(r.official_share * 100).toFixed(1)}%</td>
                    <td className="mono">{(r.floor5_u40_share * 100).toFixed(1)}%</td>
                    <td className="mono">{(r.floor8_u40_share * 100).toFixed(1)}%</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="panel">
        <div className="panel-header">
          <h2 className="panel-title">Unlabeled Official Test Cohort Summary (No Ground-Truth Outcomes)</h2>
        </div>
        <div className="table-wrap">
          <table className="clinical">
            <thead>
              <tr>
                <th>Group</th>
                <th>n (Test Discharges)</th>
                <th>Mean Predicted Risk</th>
              </tr>
            </thead>
            <tbody>
              {testGroups.map((g: any) => (
                <tr key={g.grp}>
                  <td><strong>{g.grp}</strong></td>
                  <td className="mono">{g.n}</td>
                  <td className="mono">{(g.mean_predicted_risk * 100).toFixed(2)}%</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
