---
name: ladybird-performance
description: Diagnose and validate Ladybird browser performance using existing campaign receipts, Linux perf CPU profiles, targeted web benchmarks, and paired runs. Use for CPU, memory, latency, layout, compositor, or JS/Wasm performance work on Ladybird.
---

# Ladybird performance

Start from the fork's current campaign receipt and the exact build being measured. For the local parity campaign, read `CRITERIOS.md` beside `GOAL.md` in `ladybird-worktrees/.workflow/performance/medicion-pareada`, next to the primary checkout. Reuse its runner, workload checks, shared reservation and limits for any browser run. Keep exploratory profiling evidence separate from acceptance data.

## Choose the smallest observation

- **Where did CPU go?** Start with a completed `perf.data` from the relevant build. Identify the process and workload window from the capture receipt. The command below resolves symbols from local binaries, reports leaf and inclusive sample counts, retains unknown samples in the denominator, and gives the recording hash. A rejected capture or an empty selection leaves the question open.
- **Did style or layout do less work?** Read [StyleUpdateCapture](../../../Meta/StyleUpdateCapture/README.md) in the checkout. Compare structural counters before timing. Use [ReflowBench](https://github.com/LadybirdBrowser/web-benchmarks/blob/c59229ff1332695998a9966fa576c2450308081b/benchmarks/ReflowBench/README.md) for a mutation followed by a geometry read. Select a small case with the suite's URL filters and compare immediate and total cost including the flush. In this upstream revision use `run.py --benchmarks ReflowBench` to select it. The PR runner's ETA table lacks the suite.
- **Which isolated operation should we investigate?** Use [MicroWeb](https://github.com/LadybirdBrowser/web-benchmarks/blob/c59229ff1332695998a9966fa576c2450308081b/benchmarks/MicroWeb/README.md). Rank only cases with equivalent outputs, keep missing or failing cases visible, and distinguish timed iterations from independent launches. Its synchronous layout timings exclude paint.
- **Where did a thread wait?** Use [Perfetto](https://perfetto.dev/docs/getting-started/using-ai) when the trace has scheduling or timing events covering that interval. Importing an existing CPU sample profile preserves only the data available in that profile.
- **How long does a self-contained command take?** [Hyperfine](https://github.com/sharkdp/hyperfine) can record repeated command timings and raw JSON. Use it for a bounded native workload or offline command with a verified result. The default comparison runs commands in input order. Use the campaign runner for paired browser measurements, where cgroup membership, phase completion, memory, swap and independent fresh profiles matter.
- **Where did memory go?** Start with campaign cgroup RAM and swap alongside representative latency. Read PSS by process for attribution and use allocation or engine counters for a suspected owner.

## Inspect an existing recording

From the checkout containing this skill, run the analyzer with the PID and, when available, the receipt's two nanosecond timestamps on the recording's clock. The lower bound is inclusive. The upper bound is exclusive.

```sh
python3 Meta/analyze-perf-profile.py "$recording" --pid "$pid" \
    --start-ns "$start_ns" --end-ns "$end_ns"
```

Omit both time bounds to diagnose the entire selected process. Add `--tid` for one thread. Use completed Linux `task-clock` or `cpu-clock` captures and retain the original receipt and raw profile. The output gives sample counts, not CPU seconds. Inclusive counts can overlap. Use the closest suitable control to detect lost recordings, undersampling, unresolved leaves or missing processes. A hotspot is a hypothesis about work until a counter, a call path, or a controlled change confirms it.

For a short, already verified command, an exploratory Hyperfine comparison can export each run. Keep the workload and warmup equivalent and use an output path specific to the comparison.

```sh
hyperfine --warmup 1 --runs 6 --export-json command-timings.json \
    "$verified_base_command" "$verified_candidate_command"
```

Check Hyperfine's exit status before reading its export. Version 2 records per-run data in `results[].measurements`. A failed command can leave an empty output file.

Report the relevant clocks or work counts, sample coverage, build identities, work completion and uncertainty. For a product change use the campaign's functional check and independent, paired A/A and A/B evidence before claiming an improvement.
