# Immich Performance Evaluation

## Project Proposal

This project investigates the performance of Immich, an open-source, self-hosted photo and video management system composed of multiple services deployed through Docker Compose, including a web server, PostgreSQL database, Redis, and a machine-learning container.

The objective is to evaluate how Immich responds to increasing levels of concurrent media uploads. Three workloads will be tested: photo-only uploads, video-only uploads, and a combination of both. By varying the number of simultaneous uploads, the project aims to answer three research questions:

1. How does the number of concurrent uploads affect response time, throughput,
   and error rate?
2. How does workload composition affect performance and capacity?
3. How does resource usage change across Immich's services, and which
   components become bottlenecks?

Testing will be conducted in two phases. Phase 1 will evaluate six factors at a limited number of levels to identify their effects on system performance. Phase 2 will examine the most influential factors in greater detail, with additional testing levels determined by the initial results. Factors that show little impact in phase 1 will not automatically be excluded, as their effects may only become apparent at higher workloads. The results from phase 1 will be used to reassess which factors require further investigation.

## Local Immich performance stack

The repository owns one Docker Compose stack for Immich, cAdvisor, Prometheus,
and Grafana, plus exporters for PostgreSQL and Redis latency. A local database from
before those exporters needs resetting; see `monitoring/README.md`. Machine learning is out of scope for this evaluation, so it is
disabled through `config/immich-config.json` and its container is not part of
the stack. Copy and review the environment file before starting it:

```bash
cp .env.example .env
./run.sh
```

The upload PoC automatically creates an ephemeral test user and API key on a
fresh stack. Generate the small photo and video fixtures and run k6 with:

```bash
./scripts/run-load-test.sh
```

The workload accepts `CONCURRENT_UPLOADS`, `USERS`, `THINK_TIME_SECONDS`,
`DURATION`, `PHOTO_RATIO`, `IMMICH_URL`, `RESULTS_DIR`, and
`DRAIN_TIMEOUT_SECONDS` environment overrides. See
[the run matrix](docs/run-matrix.md) for how uploads and users are defined. The script
stays running after k6 exits until background jobs catch up or the time limit is
reached, printing progress every 30 seconds. Upload fixtures are generated for one
size level and resolution per run:

```bash
SIZE_LEVEL=medium RESOLUTION=4k CONCURRENT_UPLOADS=2 DURATION=1m ./scripts/run-load-test.sh
```

| Variable | Default | Meaning |
|---|---|---|
| `SIZE_LEVEL` | `small` | `small`, `medium`, or `large` (photo 0–1/1–10/10–50MB, video 1–10/10–100/100–1000MB) |
| `RESOLUTION` | `1080p` | `480p`, `1080p`, or `4k` |
| `ITERATIONS` | unset | Total uploads; replaces `DURATION` when set |
| `FIXTURE_SEED` | `533` | Seed for fixture sizes and content |
| `POOL_SIZE` | 10/5/3 | Files per kind in the fixture pool |
| `UPLOAD_TIMEOUT` | `10m` | k6 request timeout |
| `K6_MEMORY_BUDGET_BYTES` | 75% of Docker memory | Memory guard budget |
| `UPLOAD_MBPS` | `1000` | Link speed assumed by the disk check |

`run.sh` limits `immich-server`, `database`, and `redis` to the cores in
`IMMICH_CPUSET`, which defaults to `0-3`. For example, `IMMICH_CPUSET=0-1 ./run.sh`
gives them two cores. Lower it if your machine has fewer than 4 cores. The workflow
sets this from its `cpu_cores` input.

Generation requires ffmpeg. Photo 480p × `large` cannot be produced, so use
`PHOTO_RATIO=0` for that combination. See
[Upload fixtures](docs/upload-fixture-decision.md) for details. Collect container logs, dashboard metadata,
and the raw Prometheus TSDB after a run with:

```bash
./scripts/collect-results.sh
```

Grafana is available at <http://localhost:3000>, Prometheus at
<http://localhost:9090>, and cAdvisor at <http://localhost:8080>.

The `Immich load test` workflow is manual-only. It starts Immich and monitoring
on an x86 GitHub-hosted Ubuntu 24.04 runner and runs k6 from a separate ARM runner over
Tailscale. The Ubuntu version is pinned because cAdvisor cannot see individual
containers on the Ubuntu 26.04 image. The Immich version is pinned through
`IMMICH_VERSION` in `.env.example`; an existing local `.env` keeps its own value.
With `optimized=true`, the server runs the patched image from
[`patches/`](patches/README.md) instead of stock Immich.
The `loadtest` environment must provide the Tailscale OAuth secrets and
`IMMICH_DB_PASSWORD`; the workflow creates the ephemeral test account and API
key at runtime.

For the complete local test, GitHub Actions artifact download, and Grafana
replay procedure, see
[Results replay and Grafana dashboards](docs/results-replay.md).

To run many load tests in sequence from a CSV, see
[Batch load test runs](docs/batch-runs.md).
## Decisions

For design decisions made during the project, see the `/docs` folder.
| title | summary | path |
|-------|---------|------|
| Performance Stack | The performance stack is based on Prometheus and Grafana, with cAdvisor for container metrics. | [performance-stack-decisions.md](/docs/performance-stack-decision.md) |
| Remote Load Generation | Load generation is done on a separate machine to avoid skewing results. This is configured via GitHub Actions and Tailscale.| [remote-load-generation-decision.md](/docs/remote-load-generation-decision.md) |
| Upload Fixtures | Seeded synthetic photos and videos vary by size level and resolution, and every upload is made unique to avoid Immich's deduplication. | [upload-fixture-decision.md](/docs/upload-fixture-decision.md) |


## AI Usage Statement

This project uses artificial intelligence (AI) to support learning and development. Developers and agents must follow the policy in `./AI-INTEGRITY-POLICY.md`. This explicit policy provides guardrails for responsible AI use and supports academic integrity.

Every commit that uses AI tooling must include an AI Usage statement. The statement must summarize the validation performed, the input prompts and outputs used, and the AI tool, model, version, and usage context. Developers must understand, review, and meaningfully validate AI-assisted work before pushing it. See the [AI Integrity Policy](./AI-INTEGRITY-POLICY.md) and the [commit-message skill](./.github/skills/commit-message/SKILL.md) for details.

## References
[0] - Course Outline SENG 533 – Software Performance Evaluation. University of Calgary - Department of Software Engineering. D2L. Accessed on 2026-10-08. https://d2l.ucalgary.ca/d2l/le/content/771367/viewContent/7792588/View
