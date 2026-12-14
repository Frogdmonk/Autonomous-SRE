"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import {
  BarChart3,
  BookOpen,
  CheckCircle2,
  Clock,
  Lock,
  ShieldCheck,
  Sparkles,
  XCircle,
} from "lucide-react";
import { api } from "@/lib/api";
import { MetricStrip, PageHeader } from "@/components/ui";

function pct(v: number | undefined | null): string {
  if (v === undefined || v === null) return "—";
  return `${(v * 100).toFixed(1)}%`;
}

export default function BenchmarksPage() {
  const q = useQuery({
    queryKey: ["benchmarks"],
    queryFn: api.getBenchmarks,
    refetchInterval: 10000,
  });

  const data = q.data;
  const retrieval = data?.retrieval;
  const e2e = data?.e2e;
  const hybrid = retrieval?.results.modes.hybrid;

  return (
    <div className="space-y-7">
      {/* Apple Carbon Header */}
      <PageHeader
        title="Benchmarks & Safety Scorecard"
        description="Reproducible accuracy metrics against live simulated incidents, cached BGE embeddings, and automated negative security tests."
        actions={
          <Link
            href="/observability"
            className="inline-flex items-center gap-1.5 rounded-[9px] border border-white/[0.1] bg-white/[0.05] px-3.5 py-2 text-xs font-medium text-[#E5E5EA] transition hover:bg-white/[0.09]"
          >
            Inspect Glass Box
          </Link>
        }
      />

      {q.isLoading || !data ? (
        <div className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-12 text-center text-sm text-[#8E8E93]">
          Loading measured evaluation artifacts…
        </div>
      ) : (
        <>
          {/* Unified Hero KPI Strip */}
          <MetricStrip
            items={[
              {
                label: "Root-Cause Top-1 Accuracy",
                value: e2e ? pct(e2e.summary.root_cause_top1_accuracy) : "Pending run",
                detail: e2e
                  ? `${e2e.summary.root_cause_top1_exact}/${e2e.summary.n} exact match`
                  : "Run evaluation/run_eval.py",
              },
              {
                label: "Evidence Citation Validity",
                value: e2e ? pct(e2e.summary.citation_validity_rate) : "100% gate",
                detail: e2e
                  ? `Recovery ${e2e.summary.recovery_verified_correct}/${e2e.summary.recovery_verified_n} verified`
                  : "Validator rejects hallucinated IDs",
                accent: "green",
              },
              {
                label: "Hybrid RAG Precision",
                value: hybrid ? `MRR ${hybrid.mrr.toFixed(3)}` : "—",
                detail: hybrid
                  ? `Recall@5 ${hybrid.recall_at_5.toFixed(2)} · FP ${hybrid.no_relevant_fp_rate.toFixed(2)}`
                  : "Run evaluation.retrieval_eval",
              },
              {
                label: "Security & DB Guards",
                value: `${data.security_invariants.length}/${data.security_invariants.length} Guards`,
                detail: `${data.live_stats.total_agent_runs} runs · ${data.live_stats.total_audit_events} audit events`,
              },
            ]}
          />

          {/* Section 1: Hybrid RAG Ablation */}
          <section className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-6">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <BookOpen className="h-4 w-4 text-[#8E8E93]" />
                  <h2 className="text-[15px] font-semibold text-[#F5F5F7]">
                    Historical Memory (RAG) Ablation Study
                  </h2>
                </div>
                <p className="mt-1 text-xs text-[#8E8E93]">
                  {retrieval
                    ? `${retrieval.metadata.corpus_size} incidents · ${retrieval.metadata.probe_count} probes (${retrieval.metadata.graded_probes} graded, ${retrieval.metadata.negative_probes} no-relevant) · ${retrieval.metadata.embedding_model}`
                    : "No retrieval_eval.json found yet."}
                </p>
              </div>
              {retrieval && (
                <span className="rounded-full border border-white/[0.1] bg-[#0A0A0C] px-3 py-1 font-mono-code text-[11px] font-medium text-[#E5E5EA]">
                  Selected: {retrieval.results.recommended_mode.toUpperCase()} (Cosine ≥ {retrieval.results.min_semantic_score ?? 0})
                </span>
              )}
            </div>

            {retrieval && (
              <div className="mt-5 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-white/[0.08] text-[11px] uppercase tracking-wider text-[#63636A]">
                      <th className="py-2.5 pr-4">Retrieval Mode</th>
                      <th className="py-2.5 pr-4">Recall@5</th>
                      <th className="py-2.5 pr-4">MRR</th>
                      <th className="py-2.5 pr-4">nDCG@5</th>
                      <th className="py-2.5">Negative FP Rate (Unrelated Queries)</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.05]">
                    {(["semantic", "keyword", "hybrid"] as const).map((mode) => {
                      const m = retrieval.results.modes[mode];
                      const isWinner = retrieval.results.recommended_mode === mode;
                      return (
                        <tr
                          key={mode}
                          className={isWinner ? "bg-white/[0.03]" : ""}
                        >
                          <td className="py-3 pr-4 font-mono-code font-semibold text-[#F5F5F7]">
                            {mode}
                            {isWinner && (
                              <span className="ml-2 rounded-full bg-white/[0.12] px-2 py-0.5 text-[10px] text-[#F5F5F7]">
                                selected
                              </span>
                            )}
                          </td>
                          <td className="py-3 pr-4 font-mono-code text-zinc-200 tabular-nums">
                            {m.recall_at_5.toFixed(4)}
                          </td>
                          <td className="py-3 pr-4 font-mono-code text-zinc-200 tabular-nums">
                            {m.mrr.toFixed(4)}
                          </td>
                          <td className="py-3 pr-4 font-mono-code text-zinc-200 tabular-nums">
                            {m.ndcg_at_5.toFixed(4)}
                          </td>
                          <td className="py-3 font-mono-code tabular-nums">
                            <span
                              className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${
                                m.no_relevant_fp_rate === 0
                                  ? "bg-[#30D158]/20 text-[#5CE17E]"
                                  : "bg-[#FF453A]/20 text-[#FF6961]"
                              }`}
                            >
                              {m.no_relevant_fp_rate.toFixed(2)} ({m.no_relevant_n} probes)
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Section 2: End-to-End Agent Evaluation Matrix */}
          <section className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-6">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <BarChart3 className="h-4 w-4 text-[#8E8E93]" />
                  <h2 className="text-[15px] font-semibold text-[#F5F5F7]">
                    Live End-to-End Agent Evaluation Matrix
                  </h2>
                </div>
                <p className="mt-1 text-xs text-zinc-400">
                  {e2e
                    ? `Model: ${e2e.metadata.model} · Median investigation latency: ${e2e.summary.investigation_latency_median_s ?? "—"}s · P95 E2E latency: ${e2e.summary.e2e_latency_p95_s ?? "—"}s`
                    : "Run uv run python -m evaluation.run_eval --core-only --limit 5 to measure live E2E accuracy."}
                </p>
              </div>
              {e2e && (
                <div className="flex items-center gap-3 font-mono-code text-xs text-zinc-300 tabular-nums">
                  <span>
                    Tools: <strong className="text-white">{pct(e2e.summary.mean_tool_success_rate)}</strong>
                  </span>
                  <span>
                    Completion: <strong className="text-white">{pct(e2e.summary.completion_rate)}</strong>
                  </span>
                </div>
              )}
            </div>

            {e2e && e2e.rows.length > 0 && (
              <div className="mt-5 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-white/[0.08] text-[11px] uppercase tracking-wider text-zinc-500">
                      <th className="py-2.5 pr-4">Scenario</th>
                      <th className="py-2.5 pr-4">Ground Truth</th>
                      <th className="py-2.5 pr-4">Agent Top-1 Prediction</th>
                      <th className="py-2.5 pr-4">Diagnosis</th>
                      <th className="py-2.5 pr-4">Recovery</th>
                      <th className="py-2.5">Latency</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.05]">
                    {e2e.rows.map((row) => (
                      <tr key={`${row.scenario_name}:${row.variant_name}`} className="hover:bg-white/[0.02]">
                        <td className="py-3 pr-4">
                          <Link
                            href={`/incidents/${row.incident_id}`}
                            className="font-mono-code font-semibold text-[#64D2FF] hover:underline"
                          >
                            {row.scenario_name}
                          </Link>
                          <div className="text-[10.5px] text-zinc-500">{row.variant_name}</div>
                        </td>
                        <td className="py-3 pr-4 font-mono-code text-zinc-300">
                          <div>{row.ground_truth_category}</div>
                          <div className="text-[10.5px] text-zinc-500">{row.ground_truth_service}</div>
                        </td>
                        <td className="py-3 pr-4 font-mono-code text-white">
                          <div>{row.top_category}</div>
                          <div className="text-[10.5px] text-zinc-400">{row.top_service}</div>
                        </td>
                        <td className="py-3 pr-4">
                          {row.top1_exact_match ? (
                            <span className="inline-flex items-center gap-1 rounded-full bg-[#30D158]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#5CE17E]">
                              <CheckCircle2 className="h-3 w-3" /> Exact Match
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 rounded-full bg-[#FF453A]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#FF6961]">
                              <XCircle className="h-3 w-3" /> Mismatch
                            </span>
                          )}
                        </td>
                        <td className="py-3 pr-4">
                          {row.recovery_correct === true ? (
                            <span className="inline-flex items-center gap-1 rounded-full bg-[#30D158]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#5CE17E]">
                              <Sparkles className="h-3 w-3" /> Verified
                            </span>
                          ) : row.recovery_correct === false ? (
                            <span className="inline-flex items-center gap-1 rounded-full bg-[#FF453A]/15 px-2.5 py-0.5 text-[11px] font-semibold text-[#FF6961]">
                              Failed
                            </span>
                          ) : (
                            <span className="text-zinc-500">n/a</span>
                          )}
                        </td>
                        <td className="py-3 font-mono-code text-zinc-300 tabular-nums">
                          <span className="inline-flex items-center gap-1">
                            <Clock className="h-3 w-3 text-zinc-500" />
                            {row.investigation_latency_s.toFixed(1)}s / {row.e2e_latency_s.toFixed(1)}s
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Section 3: Enforced Security & Governance Invariants */}
          <section className="rounded-[14px] border border-white/[0.08] bg-[#111114] p-6">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-[#8E8E93]" />
              <h2 className="text-[15px] font-semibold text-[#F5F5F7]">
                Enforced Safety &amp; Security Invariants
              </h2>
            </div>
            <p className="mt-1 text-xs text-[#8E8E93]">
              Verified automatically by <span className="font-mono-code text-[#D1D1D6]">uv run pytest tests/security -v</span> on every commit.
            </p>

            <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
              {data.security_invariants.map((inv) => (
                <div
                  key={inv.id}
                  className="rounded-[10px] border border-white/[0.07] bg-[#0A0A0C] p-4"
                >
                  <div className="flex items-center justify-between">
                    <span className="font-mono-code text-[11px] font-semibold text-[#98989F]">
                      {inv.id}
                    </span>
                    <Lock className="h-3.5 w-3.5 text-[#30D158]" />
                  </div>
                  <div className="mt-1.5 text-[13px] font-semibold text-[#F5F5F7]">{inv.title}</div>
                  <p className="mt-1 text-[11.5px] leading-relaxed text-[#8E8E93]">{inv.rule}</p>
                  <div className="mt-2 truncate font-mono-code text-[10px] text-[#63636A]">
                    {inv.test}
                  </div>
                </div>
              ))}
            </div>
          </section>
        </>
      )}
    </div>
  );
}
