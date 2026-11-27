"""Self-contained, printable course-method reports from saved synthetic results."""
from base64 import b64encode
from html import escape
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PARTS = {"p1": "P1 · Initial virtual representation", "p2": "P2 · Evidence and uncertainty",
         "p3": "P3 · Solved inverse update", "p4": "P4 · Decision comparison",
         "combined": "P1–P4 · Synthetic research-method demonstration"}


def _s(value):
    return escape(str(value))


def _number(value):
    if not isinstance(value, (float, int)):
        return str(value)
    formatted = f"{value:.12g}"
    return "<1" if 0 < value < 1 and formatted == "1" else formatted


def _html_number(value):
    return _s(_number(value))


def _json(value):
    return "<pre>" + escape(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False)) + "</pre>"


def _table(headers, rows):
    return "<table><thead><tr>" + "".join("<th>" + _s(h) + "</th>" for h in headers) + "</tr></thead><tbody>" + "".join(
        "<tr>" + "".join("<td>" + _s(cell) + "</td>" for cell in row) + "</tr>" for row in rows) + "</tbody></table>"


def _bars(values, title, upper=1.0):
    """Small static SVG; values are copied directly from saved arithmetic."""
    rows = list(values.items())
    height = 55 + 38 * len(rows)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{_s(title)}" viewBox="0 0 680 {height}">',
           f'<title>{_s(title)}</title><text x="12" y="22" font-size="16">{_s(title)}</text>']
    for index, (label, value) in enumerate(rows):
        y = 39 + index * 38
        width = max(0, min(370, 370 * value / max(upper, 1e-12)))
        svg += [f'<text x="12" y="{y+16}" font-size="12">{_s(label)}</text>',
                f'<rect x="208" y="{y}" width="370" height="22" rx="4" fill="#e5ece8"/>',
                f'<rect x="208" y="{y}" width="{width:.3f}" height="22" rx="4" fill="#397563"/>',
                f'<text x="590" y="{y+16}" font-size="12">{_html_number(value)}</text>']
    return "".join(svg) + "</svg>"


def _inference(run):
    return run.get("inference", run.get("bayesian", {}))


def _paired_bars(before, after, title):
    """Show the two evidence stages together without twelve separate figures."""
    rows = list(before)
    height = 78 + len(rows) * 58
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{_s(title)}" viewBox="0 0 680 {height}">',
           f'<title>{_s(title)}</title><text x="12" y="22" font-size="16">{_s(title)}</text>',
           '<rect x="208" y="36" width="12" height="12" fill="#a5bcb2"/><text x="227" y="47" font-size="12">Initial indication</text>',
           '<rect x="390" y="36" width="12" height="12" fill="#397563"/><text x="409" y="47" font-size="12">Reference added</text>']
    for index, state in enumerate(rows):
        y = 68 + index * 58
        svg.append(f'<text x="12" y="{y+21}" font-size="13">{_s(state)}</text>')
        for offset, values, color in ((0, before, "#a5bcb2"), (24, after, "#397563")):
            value = values[state]
            svg += [f'<rect x="208" y="{y+offset}" width="370" height="18" rx="3" fill="#e5ece8"/>',
                    f'<rect x="208" y="{y+offset}" width="{370*value:.3f}" height="18" rx="3" fill="{color}"/>',
                    f'<text x="588" y="{y+offset+14}" font-size="12">{_html_number(value)}</text>']
    return "".join(svg) + "</svg>"


def _arithmetic(inference):
    arithmetic = inference["arithmetic"]
    rows = []
    weights = []
    for hypothesis in arithmetic["hypotheses"]:
        for term in hypothesis["likelihood_terms"]:
            rows.append((hypothesis["state"], term["kind"].replace("_voltage", ""),
                         _number(term["observed"]), _number(term["predicted_mean"]),
                         _number(term["sigma"]), _number(term["density"])))
        weights.append((hypothesis["state"], _number(hypothesis["prior"]), _number(hypothesis["log_likelihood"]),
                        _number(hypothesis["scaled_weight"]), _number(hypothesis["posterior"])))
    first = arithmetic["hypotheses"][0]["likelihood_terms"][0]
    return (_table(["H", "Channel", "y (V)", "Mean (V)", "sigma (V)", "Density (1/V)"], rows)
            + "<p>Example substitution for the first row: z = (" + _html_number(first["observed"]) + " - " + _html_number(first["predicted_mean"]) + ") / "
            + _html_number(first["sigma"]) + " = " + _html_number(first["standardized_residual"]) + "; density = exp(-z^2/2)/(sigma sqrt(2 pi)) = "
            + _html_number(first["density"]) + " per volt. A density may exceed one; it is not a probability of an exact voltage.</p>"
            + _table(["H", "Prior", "Sum log density", "Scaled weight", "Posterior"], weights)
            + "<p>Common log-weight shift m = " + _html_number(arithmetic["log_weight_shift"]) + "; scaled normalizer Z = "
            + _html_number(arithmetic["scaled_normalizer"]) + ". Each scaled weight is exp(log prior + sum log density - m), and each posterior is scaled weight / Z. "
            + "The complete unrounded arithmetic remains in the saved experiment JSON and interface.</p>")


def _p1(experiment):
    model = experiment["model"]
    output = ["<h2>Physical counterpart and context of use</h2>",
              "<p>The represented system is an educational DC bench: a source, series/load resistance, storage capacitor and voltage indicator. It is inspired by aircraft electrical monitoring, but its component values and fault frequencies are invented. It is not a whole-aircraft digital twin or a validated operational model.</p>",
              "<p>The unknown input H is one of healthy, supply fault, or indication fault. H selects a forward equation and indicator bias. Inputs are component values, physical time, and observation uncertainty. Outputs are indicated/reference voltage likelihoods, a future low-voltage threshold probability, and research evidence-review decisions.</p>",
              "<h2>Conceptual-to-computational model</h2><p>Physical condition H → forward voltage model → noisy observed voltage → inverse estimate of H → future voltage mixture → decision losses. The agent workflow interprets and explains this model; it does not replace its mathematics.</p>",
              "<div class='equation'>Connected source: V = Vₛ Rₗ / (Rₛ + Rₗ)<br>Disconnected source: V(t) = V₀ exp[−t/(Rₗ C)]<br>Indicator mean: μᵢ(H,t) = V(H,t) + bias(H)</div>",
              "<h2>Initial representation and parameters</h2>", _json(model),
              _bars(experiment["learning"]["without_history"]["prior"], "Baseline prior over the declared condition"),
              "<h2>Baseline forward predictions</h2>"]
    first = experiment["cases"][0]["arms"]["without_history"]["stages"][0]["run"]
    prediction = _inference(first).get("predictions", {})
    by_state = prediction.get("by_state", {})
    voltages = {state: record["actual_voltage"] for state, record in by_state.items() if isinstance(record, dict) and isinstance(record.get("actual_voltage"), (int, float))}
    if voltages:
        output += [_bars(voltages, "Forward voltage at the declared future horizon (V)", upper=max(voltages.values()) * 1.1)]
    output += [_json(prediction), "<h2>Verification and bounds</h2><p>The numerical tests compare the divider and exponential-discharge predictions with hand calculations and verify probability normalization, stable likelihood arithmetic, explicit units, duplicate rejection and model-provenance admission. These are software/numerical checks. They do not validate actual aircraft component values, report accuracy, or real failure rates.</p>",
               "<p>The model assumes one declared condition at a time, fixed load and unchanged condition over the forecast horizon. Coexisting faults, source recovery, pilot action and unmodeled aircraft systems lie outside this representation.</p>"]
    return "".join(output)


def _p2(experiment):
    observations = []
    for case in experiment["cases"]:
        for stage in case["arms"]["without_history"]["stages"]:
            for observation in stage["new_evidence"]:
                observations.append((case["label"], stage["stage"], observation["kind"], observation["value"], observation["unit"], observation["uncertainty"]["stddev"], observation["time_seconds"]))
    result = ["<h2>Data provenance and partition</h2>",
              "<p>Every report, measurement and reference label in this experiment is hand-authored synthetic data. The fixed seven/three training/evaluation allocation illustrates 70/30 separation; it is not a randomized or representative sample of aviation accidents. Historical training cases and held-out query cases have disjoint IDs. Both arms receive identical query observations.</p>",
              _json(experiment["split"]),
              "<h2>Observation chain and uncertainty</h2><p>The bench generator has a declared condition and forward equation; each synthetic sensor adds its stated Gaussian error. Standard deviations below are assumptions, not measured aircraft sensor accuracies. For real narratives the chain would additionally involve a human observer, report/categorization and agent extraction; missing, ambiguous, contradictory and delayed reports would need their own uncertainty treatment. Quoting a sentence exactly does not prove it is correct.</p>",
              _table(["Case", "Release stage", "Channel", "Value", "Unit", "Assumed σ (V)", "Physical time (s)"], observations),
              "<p>Both channels refer to the same synthetic physical time. The stage number denotes when evidence is released to the experiment, not when an aircraft sensor actually recorded it. Conditional independence of channel errors is an explicit model assumption. Repeated agent statements are not extra measurements.</p>",
              "<h2>Declared measurement uncertainties</h2>",
              _bars({f"Case {row[0].split()[-1]} / {row[2].replace('_voltage','')}": row[5] for row in observations}, "Assumed channel standard deviations (V)", upper=max(row[5] for row in observations) * 1.2),
              "<h2>Whole-report coverage</h2><p>All seven full reports remain in the saved experiment JSON and the learning interface. The compact index below does not replace those processing inputs. Hash prefixes are display references; full hashes and report-to-specialist receipts are retained in the export.</p>"]
    recipients = {receipt["report_id"]: ", ".join(receipt["recipients"]) for receipt in experiment["learning"]["receipts"]}
    sources = experiment["learning"]["with_history"]["sources"]
    result += [_table(["Report", "Assigned condition", "Recipients", "SHA-256 prefix"],
                      [(source["report_id"], source["state"], recipients[source["report_id"]], source["sha256"][:12]) for source in sources]),
               "<h3>Complete example report: " + _s(sources[0]["report_id"]) + "</h3><p>" + _s(sources[0]["text"]) + "</p>"]
    result += ["<h2>Evaluation boundary</h2><p>Knowledge is published before query execution. Query calls receive observations and the arm-specific knowledge, never the evaluation reference. The complete prediction package is saved and hashed before the separate evaluator computes scores. This prevents direct answer input to the prediction call; it does not establish independence from all possible human design choices in a synthetic example.</p>"]
    return "".join(result)


def _p3(experiment):
    result = ["<h2>What is updated?</h2><p>The inverse unknown is H, the discrete condition that selects a physical forward model and bias input. New indicated/reference observations update P(H). The fixed source equations are not retrained. The updated condition distribution changes future voltage predictions.</p>",
              "<h2>Mathematical inverse formulation</h2><div class='equation'>y_j = mu_j(H,t_j) + error_j; error_j ~ Normal(0, sigma_j^2)<br>L(H) = product_j NormalPDF(y_j; mu_j(H,t_j), sigma_j^2)<br>P(H | y) = P(H)L(H) / sum_h P(h)L(h)</div>",
              "<p>The solver computes log likelihoods, subtracts the largest log weight before exponentiation, and normalizes. This finite exact enumeration is the solution method; MCMC is not needed for three states. Each stage recomputes from its frozen arm prior and unique cumulative observations, never from the previous posterior plus repeated old observations.</p>",
              "<h2>Historical learning is a separate update</h2><div class='equation'>P(H=k | historical labels) = (1 + n_k)/(3 + N)</div>",
              "<p>The synthetic historical algorithm consumes whole annotated reports, records source-backed specialist notes, and updates the categorical prevalence with a symmetric Dirichlet prior. It runs before query access. It is a deterministic statistical/knowledge update, not an actual LLM-weight training experiment.</p>",
              _table(["H", "Without history", "With history"],
                     [(state, _number(value), _number(experiment["learning"]["with_history"]["prior"][state]))
                      for state, value in experiment["learning"]["without_history"]["prior"].items()]),
              "<h2>Before/after condition estimates — first query</h2>"]
    case = experiment["cases"][0]
    for condition, arm in case["arms"].items():
        result.append(_paired_bars(_inference(arm["stages"][0]["run"])["posterior"],
                                   _inference(arm["stages"][-1]["run"])["posterior"], condition.replace("_", " ")))
    result += ["<h3>Other queries: final posterior probabilities</h3>",
               _table(["Case", "Condition", "Healthy", "Supply fault", "Indication fault"],
                      [(other["case_id"], condition, *(_number(_inference(arm["stages"][-1]["run"])["posterior"][state]) for state in ("healthy", "supply_fault", "indication_fault")))
                       for other in experiment["cases"][1:] for condition, arm in other["arms"].items()])]
    first_case = experiment["cases"][0]
    result += ["<h2>Reproducible computational details — first query</h2>"]
    for stage in first_case["arms"]["without_history"]["stages"]:
        result += ["<h3>Stage " + _s(stage["stage"]) + "</h3>", _arithmetic(_inference(stage["run"]))]
    result += ["<p>These plots show a solved synthetic inverse problem. They do not establish that the assumed likelihoods match real aircraft sensors or human accident reports. The independent reference improves identifiability within this specified three-state model; other causes and model mismatch remain possible outside it.</p>"]
    return "".join(result)


def _p4(experiment):
    result = ["<h2>Decision objective and alternatives</h2><p>The research choice is which evidence-review activity to prioritize: supply evidence, indication evidence, or additional evidence. These are classroom analysis alternatives, not instructions to operate or repair an aircraft. Costs and consequences are invented and explicit.</p>",
              "<div class='equation'>ExpectedLoss(a | evidence) = sum_h P(H=h | evidence) Loss(a,h)<br>Chosen action = argmin_a ExpectedLoss(a)</div>",
              "<p>The most probable condition is not automatically the best action. An action depends on the full distribution and the loss of each alternative. A decision may remain unchanged after an update; that is a legitimate result.</p>",
              "<h2>Declared loss model</h2>",
              _table(["Action", "Healthy", "Supply fault", "Indication fault"],
                     [(action["label"], *(action["losses"][state] for state in ("healthy", "supply_fault", "indication_fault"))) for action in experiment["model"]["decision"]["actions"]]),
              "<h2>Saved decisions and realized synthetic losses</h2>",
              _table(["Case", "Stage", "Condition", "Chosen action", "Synthetic loss", "Correct diagnosis"],
                     [(row["case_id"], row["stage"], row["condition"], row["selected_action"], _number(row["realized_loss"]), row["correct"]) for row in experiment["evaluation"]["rows"]]),
              "<h2>Expected loss and sensitivity — first query</h2>"]
    sensitivity_rows = []
    loss_rows = []
    for condition, arm in experiment["cases"][0]["arms"].items():
        for stage in arm["stages"]:
            decision = stage["run"]["decision"]
            loss_rows += [(condition, stage["stage"], action, _number(loss), "chosen" if action == decision["selected_action"] else "") for action, loss in decision["expected_losses"].items()]
            if stage["stage"] == 1:
                sensitivity_rows += [(condition, item["varied_action"], item["loss_multiplier"], item["selected_action"])
                                     for item in decision.get("sensitivity", [])]
    result += [_table(["Condition", "Stage", "Action", "Expected loss", "Selection"], loss_rows),
               "<h3>Initial-stage sensitivity</h3><p>Each row multiplies all losses for one action by the stated factor while keeping the posterior and other actions fixed. This explores assumptions; it does not estimate real costs.</p>",
               _table(["Condition", "Action varied", "Multiplier", "Preferred action"], sensitivity_rows)]
    result += ["<p>This supports the syllabus decision-making scope; the detailed P4 handout remains unverified. Loss sensitivity is a methodological addition, not a claimed verbatim rubric. Cost assumptions, imperfect measurements and small samples limit conclusions. No physical aircraft intervention was performed or recommended.</p>"]
    return "".join(result)


def _evaluation(experiment, detail=True):
    evaluation = experiment["evaluation"]
    result = ["<h2>Paired evaluation and negative results</h2><p>Predictions were locked before reference comparison. Every condition receives the same observations, forward equations, uncertainty assumptions, routing and losses. The intended difference is the historical knowledge/prior. Scores below are internally generated synthetic outcomes; they cannot establish aviation performance.</p>",
              _table(["Condition", "Independent final cases", "Accuracy", "Mean Brier", "Mean log loss", "Prognosis Brier", "Mean realized loss"],
                     [(condition, summary["independent_cases"], _number(summary["accuracy"]), _number(summary["brier"]), _number(summary["log_loss"]), _number(summary["prognosis_brier"]), _number(summary["realized_loss"])) for condition, summary in evaluation["summary"].items()]),
              _bars({condition: summary["brier"] for condition, summary in evaluation["summary"].items()}, "Final-stage mean Brier score — lower is better", upper=max(summary["brier"] for summary in evaluation["summary"].values()) * 1.2)]
    if detail:
        result += ["<h3>Effect of history on each matched stage</h3>",
              _table(["Case", "Stage", "Brier change", "Decision loss change", "Observed effect"],
                     [(row["case_id"], row["stage"], _number(row["diagnosis_brier_change"]), _number(row["decision_loss_change"]), row["outcome"]) for row in evaluation["comparisons"]]),
              "<h3>Effect of new evidence within the same case</h3>",
              _table(["Case", "Condition", "Stage", "Brier change", "Decision loss change", "Observed effect"],
                     [(row["case_id"], row["condition"], row["stage"], _number(row["diagnosis_brier_change"]), _number(row["decision_loss_change"]), row["outcome"]) for row in evaluation["updates"]])]
    result += ["<p>Negative changes in loss-based metrics indicate improvement. A history prior favoring supply faults can help a supply-fault example and harm an indication-fault example when the initial evidence cannot distinguish them. Independent reference evidence can reduce this ambiguity. These are model-conditional explanations of the saved results, not a claim that history universally helps. Detailed paired stage scores remain in the saved JSON and P3/P4 reports.</p>",
              "<p>Software failures are kept separately from scientifically wrong completed predictions. A failure to execute is not scored as a zero-quality forecast. Exact top-state ties use a recorded lexicographic tie-breaker, so initial classification accuracy can depend on that rule; Brier and log scores retain the full probability distribution. With three independent query cases, neither confidence intervals nor a reliability curve would justify a general calibration claim.</p>"]
    return "".join(result)


def render_report(experiment, part="combined"):
    if part not in PARTS:
        raise ValueError("Choose p1, p2, p3, p4 or combined.")
    font_path = ROOT / "web/fonts/DMSans-Variable.ttf"
    font_css = ""
    if font_path.exists():
        font_css = "@font-face{font-family:DM Sans;src:url(data:font/ttf;base64," + b64encode(font_path.read_bytes()).decode() + ") format('truetype');font-weight:100 900}"
    title = PARTS[part]
    contents = {"p1": _p1, "p2": _p2, "p3": _p3, "p4": _p4}
    body = "".join(function(experiment) for key, function in contents.items() if part == "combined" or key == part)
    body += _evaluation(experiment, detail=part in ("p3", "p4", "combined"))
    limits = "".join("<li>" + _s(item) + "</li>" for item in experiment["limitations"])
    references = "".join("<li>" + _s(item["title"]) + ": " + _s(item["text"]) + " Source: " + _s(item.get("url", item.get("source", ""))) + "</li>" for item in experiment["shared_references"])
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>" + _s(title) + "</title><style>" + font_css +
            "body{font-family:'DM Sans',sans-serif;max-width:950px;margin:40px auto;padding:0 24px;color:#17342e;line-height:1.6}h1{font-size:30px}h2{margin-top:38px}h3{margin-top:25px}table{border-collapse:collapse;width:100%;font-size:12px;margin:22px 0}td,th{border:1px solid #cbdad1;padding:9px;text-align:left}th{background:#e9f0eb}.banner{background:#fff0cc;padding:18px;border:1px solid #ba913c}.equation{background:#eaf2ed;padding:18px;font-family:monospace}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:10px;border:1px solid #ddd;padding:14px}svg{width:100%;height:auto;margin:15px 0;break-inside:avoid}.small{font-size:10px;overflow-wrap:anywhere}@media print{body{margin:12mm;max-width:none;padding:0;font-size:10pt}h2{break-after:avoid}table,svg{break-inside:avoid}body:after{content:'V3 synthetic method report — verify student identification and submission requirements';font-size:8pt}.banner{border:2px solid #ba913c}}</style></head><body>" +
            "<h1>" + _s(title) + "</h1><p>Student: Kanu Shetkar · CE 3890/5999 · Generated from saved V3 experiment</p>" +
            "<div class='banner'><strong>INVENTED DEMONSTRATION — NOT REAL-AIRCRAFT VALIDATION.</strong><br>This report demonstrates a recorded method and calculation. It is a reviewable draft, not professor approval or a claim that every course requirement is complete.</div>" +
            "<p class='small'>Experiment: " + _s(experiment["experiment_id"]) + " · Created: " + _s(experiment["created_at"]) + " · Prediction-lock SHA-256: " + _s(experiment["prediction_lock"]["sha256"]) + "</p>" + body +
            "<h2>Limitations and remaining validation</h2><ul>" + limits + "</ul><h2>Sources and reproducibility</h2><ul>" + references + "<li>Course assignment sources: P1.pdf, P2.pdf, P3.pdf and CE 3890/5999 syllabus provided by the student; detailed P4 handout remains unverified.</li></ul><p>All plotted values come from the saved experiment. Reproduction uses the same model, learning snapshot and evidence, with original-prior cumulative inference. Preserve the accompanying JSON and model/source hashes with this report. Final editing should reconcile actual assignment page limits and put required identifying information on every submitted page.</p></body></html>")
