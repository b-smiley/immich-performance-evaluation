# Results replay and Grafana dashboards

This guide explains how to view a completed local or cloud run. The replay
stack restores the raw Prometheus TSDB archive and opens the existing Grafana
dashboards. It does not start Immich or modify the original results.

## Run a test locally

From Git Bash:

```bash
cp .env.example .env
./run.sh
CONCURRENT_UPLOADS=1 DURATION=30s PHOTO_RATIO=0.5 SIZE_LEVEL=small RESOLUTION=1080p \
  ./scripts/run-load-test.sh
./scripts/collect-results.sh
```

In Grafana or the raw k6 JSON, requests are tagged with `kind`, `size_level`,
`resolution`, and `format`.

The load test writes raw k6 output to `data/results/k6.json` and sends the k6
metrics to Prometheus through its remote-write receiver. The server metrics and
k6 metrics are archived in `data/results/prometheus-tsdb.tar.gz`.

## Replay a completed local run

Stop the live stack first if it is using the same ports:

```bash
docker compose down
./scripts/replay-results.sh data/results/prometheus-tsdb.tar.gz
```

## Replay a GitHub Actions run

The helper below downloads both artifacts into `data/results/cloud-<run-id>`,
starts the replay stack, and opens both Grafana dashboards:

```bash
./scripts/replay-cloud-results.sh 40266030076
```

It requires the GitHub CLI to be authenticated. The server artifact must
contain `prometheus-tsdb.tar.gz`; the client artifact is retained beside it
for raw k6 analysis.

For manual downloads, use the commands below.

Download the server and client artifacts from the completed **Immich load test**
workflow run. Place the extracted files in one directory, or point the helper
directly at the server artifact's Prometheus archive:

```bash
./scripts/replay-results.sh path/to/downloaded-artifacts/prometheus-tsdb.tar.gz
```

The client artifact contains the raw `k6.json` and `k6-summary.json`; keep it
with the replay archive for independent analysis. The server artifact contains
the Prometheus TSDB archive, Grafana dashboard definition, Compose status, and
logs. The same replay command and dashboards are used for local and cloud
results.

Sign in at <http://localhost:3001/login> with `admin` / `admin`, then use these
direct dashboard URLs:

- [Immich Overview](http://localhost:3001/d/immich-overview/immich-overview)
- [k6 Prometheus](http://localhost:3001/d/k6-prometheus/k6-prometheus)

Replay Prometheus is available at <http://localhost:9091>.

The dashboards default to a recent time range. Since replayed data may be from
an earlier local or GitHub Actions run, use Grafana's time picker and select an
absolute range covering the run. Prometheus can be used to find the data range
before opening the dashboard:

```text
http://localhost:9091/graph
```

For example, query `k6_http_reqs_total` and use the returned timestamp to set
the Grafana time range around the test.

Prometheus is a query interface, not a dashboard. Use the **Graph** page,
enter a query, select **Table** or **Graph**, and choose the test's absolute
time range. For example:

```text
http://localhost:9091/graph?g0.expr=k6_http_reqs_total&g0.tab=1&g0.range_input=1h
```

The default instant query evaluates at the current time. Archived series stop
being returned after their last sample becomes stale, even though historical
range queries still work. If the run occurred at 17:30 local time, select an
absolute range such as 17:29–17:32 rather than only querying "now".

## Artifact names and run parameters

Each **Immich load test** artifact name records the run and its inputs as
`_`-separated `key=value` pairs after the `immich-load` prefix:

```text
immich-load_run=41483415709_role=server_uploads=1_users=1_think=0_cores=4_dur=30s_photo=0.5_size=small_res=1080p_iters=none_seed=533
```

Parse a name in Python with:

```python
dict(pair.split("=", 1) for pair in name.split("_")[1:])
```

| Key | Workflow input |
|---|---|
| `run` | GitHub Actions run ID |
| `role` | `server` or `client` artifact |
| `uploads` | `concurrent_uploads` |
| `users` | `users` |
| `think` | `think_time_seconds` |
| `cores` | `cpu_cores` |
| `dur` | `duration` |
| `photo` | `photo_ratio` |
| `size` | `size_level` |
| `res` | `resolution` |
| `iters` | `iterations` (`none` when not set) |
| `seed` | `fixture_seed` |
| `opt` | `optimized` |

`dur` always records the input as given, but k6 ignores it when `iters` is not
`none`. Account for this when grouping results by duration.

Earlier artifacts use `vus=` instead of `uploads=`, `users=`, and `think=`. Those
runs paused for 1 second after each upload, with one account. Artifacts without
`cores=` had no CPU limit and used the runner's 4 cores. Artifacts without `opt=`
ran stock Immich.

Input values may only contain letters, digits, and `.`, so the workflow fails
at its first step for any other value.

Both artifacts also contain `run-params.json`, which records the same inputs
with the run ID, role, commit, and ref. Use it when a downloaded folder may have
been renamed. Runs from before this format use the names
`immich-load-<run-id>-server` and `immich-load-<run-id>-client`, and have no
`run-params.json`; `scripts/replay-cloud-results.sh` accepts both.

## Available dashboard data

The **k6 Prometheus** dashboard can show:

- virtual users and maximum virtual users
- total HTTP requests and request rate
- HTTP request failures and failed-request rate
- request-duration min, max, p50, p75, p90, p95, and p99, and
  waiting/sending/receiving timings
- iteration count, iteration duration, and dropped iterations
- bytes sent and received

Report percentiles from `k6-summary.json`, in milliseconds. Prometheus stores
each percentile per tag combination (such as photo and video) in seconds, so the
dashboard's `avg()` across those series is not a true overall percentile. Use it
only to view trends over time. Runs recorded before these percentiles were added
have only p99 in Prometheus and no p75 or p99 in `k6-summary.json`; compute any
missing values from `k6.json`.

Report throughput from `successful_uploads` and `successful_upload_bytes` in
`k6-summary.json`. They count uploads answered with HTTP 2xx, including accepted
duplicates, which are also counted in `duplicate_uploads`. Payload is the file
bytes sent, excluding multipart and protocol overhead. Divide by 1,000,000 for
MB/s. k6 calculates these rates over the whole test duration, including any
graceful stop of up to 30 seconds. `http_reqs` and `data_sent` still count every
attempt and all overhead. The **k6 Prometheus** dashboard shows both throughput
measures over time, split by photo and video.

The **Immich Overview** dashboard can show, per Compose service:

- container CPU usage, as a percentage of one core
- memory working set, which excludes reclaimable file cache
- memory usage including cache
- running container count
- API, PostgreSQL, and Redis latency

Raw Prometheus queries are also available for metrics such as
`k6_http_reqs_total`, `k6_vus`, `k6_http_req_duration_p50`,
`k6_http_req_duration_p75`, `k6_http_req_duration_p90`,
`k6_http_req_duration_p95`, `k6_http_req_duration_p99`,
`k6_http_req_failed_rate`, `container_cpu_usage_seconds_total`,
`container_memory_working_set_bytes`, and `container_memory_usage_bytes`.

The replay stack uses separate ports so it can run alongside the live stack if
the ports are changed:

```bash
REPLAY_GRAFANA_PORT=3011 REPLAY_PROMETHEUS_PORT=9092 \
  ./scripts/replay-results.sh data/results/prometheus-tsdb.tar.gz
```

Use the Grafana time picker to select the time range containing the test. The
raw files remain available for independent analysis:

- `data/results/k6.json`
- `data/results/k6-summary.json`
- `data/results/queue-summary.json`
- `data/results/queue-stats.jsonl`
- `data/results/service-latency.json`
- `data/results/resource-usage.json`
- `data/results/worker-usage.json`
- `data/results/cpu-limits.json`
- `data/results/fixture-manifest.json`
- `data/results/asset-timeline.csv`
- `data/results/prometheus-tsdb.tar.gz`
- `data/results/compose.log`
- `data/results/compose-ps.txt`

`scripts/summarize_run.py` writes `service-latency.json`, `resource-usage.json`, and
`worker-usage.json` after each load test. To recreate them for a downloaded run, run it
on the client artifact folder while the run is replaying:
`python3 scripts/summarize_run.py --prometheus-url http://localhost:9091 --results-dir <folder>`.

`queue-summary.json` reports background job catch-up, as defined in
[the run matrix](run-matrix.md#background-job-catch-up), along with peak backlog,
failed jobs, and any jobs remaining per queue. `queue-stats.jsonl` records every
poll. In a cloud run, both files are in the client artifact. Read `status` before
using `catch_up_seconds`:

- `drained`: the queues emptied, and `catch_up_seconds` is valid.
- `timeout`: the queues had not emptied by the time limit, so
  `catch_up_seconds` is empty. The true catch-up time is longer than
  `drain_timeout_seconds`.
- `error`: tracking failed, so catch-up was not measured. See `error`.

Immich's `completed` count stayed at 0 in testing, so do not use it to count
processed jobs.

`asset-timeline.csv`, in the server artifact, has one row per uploaded asset from
the Immich database, taken when the run ends: `uploaded_at`, `metadata_at`,
`preview_at` and `thumbnail_at` in UTC, plus `width`, `height` and
`file_size_bytes`. Immich writes the preview and thumbnail rows once all of an
asset's images are made, so `preview_at` is when the asset became viewable. Assets
still waiting have empty times. `scripts/aggregate_results.py` turns it into the
steady thumbnail rate and the other thumbnail columns.

`fixture-manifest.json` lists the fixture files the run uploaded, with their sizes.

`immich-image.json`, in the server artifact, records the Immich server image the
run used, its digest, and `optimized`.

`cpu-limits.json`, in the server artifact, records the cores applied to
`immich-server`, `database`, and `redis`. The workflow fails if they differ from
`cpu_cores`, so a run with this file used the core count it was labeled with. Its
`cpu` section records the runner's CPU vendor, model, and which hardware threads
share each physical core. Check it before comparing runs, because runners of the
same type can have different CPUs. For earlier runs, see cAdvisor's `Machine:` line
in `compose.log`.

`service-latency.json` reports each service's latency, also in the client artifact
for a cloud run. Read `status` first: `error` means latency was not measured, and
`error` explains why. Otherwise, `phases.load` covers k6's first to last data
point, and `phases.catch_up` runs from the end of load until the queues drain, or
until tracking stopped if `queue_status` is not `drained`. Each service reports
`mean_ms`, `operations`, and `total_seconds`:

| Service | Source | Measures |
|---|---|---|
| `api` | k6 `http_req_waiting` | Time from the upload being sent to the first response byte. Load phase only. |
| `postgres` | `pg_stat_statements` | Mean statement execution time, excluding the exporter's own queries. |
| `redis` | Redis command statistics | Mean command execution time, excluding the exporter's own commands. |

- **API is measured from the client.** Immich v3.3.5 exposes no request timing,
  even with all telemetry enabled, so this figure includes network round-trip time.
- **Do not add the three figures together.** They are means of different operations,
  and API time already includes time spent waiting on PostgreSQL and Redis. The team
  uses API response time as the overall figure.
- **An upload makes many database and Redis calls,** so compare `total_seconds` as
  well as `mean_ms` when looking for where time goes.
- **Prometheus scrapes every 15 seconds,** so phase boundaries are accurate to about
  15 seconds. The exporters keep only their reported statements and commands, so
  totals can differ slightly from the database's own.

`resource-usage.json` reports CPU and memory for each Compose service, including
monitoring, plus `runner` for the whole machine, so analysis does not need Prometheus.
It is in the client artifact for a cloud run. Runs from before this file existed need
the Prometheus archive for these metrics. Read `status` first: `error` means usage was
not recorded, and `error` explains why. Local runs on Docker Desktop normally report
this, because cAdvisor has no per-container data there. Cloud runs on the Ubuntu 26.04
runner image, from about 5 November 2026 until the workflow was pinned to Ubuntu
24.04, report it too, because cAdvisor could not identify containers there.

- `phases.load` and `phases.catch_up` use the same time ranges as
  `service-latency.json`. Each service reports `mean` and `peak` for `cpu_percent`,
  `memory_working_set_mb`, and `memory_usage_mb`.
- `samples` holds one row per service for each Prometheus scrape, about every 15
  seconds, from the start of load to the end of catch-up.
- `cpu_percent` is a percentage of one hardware thread, so 200 means two threads' worth.
  Working set excludes reclaimable file cache; usage includes it.
- A sample's `cpu_percent` is the average over its `interval_seconds`, the time since
  the previous scrape, so `peak` misses spikes shorter than about 15 seconds. Mean CPU
  is weighted by those intervals.
- A sample counts toward the phase that contains the middle of its interval, so a phase
  boundary is accurate to about 8 seconds and the first sample of `load` can include
  some idle time. A phase shorter than one scrape may have no samples, which leaves its
  values empty.
- These figures come from raw scrapes, so `peak` can be higher than the Immich Overview
  panels, which average CPU over 1 minute.

`worker-usage.json` reports what Immich's background worker did, which
`resource-usage.json` cannot show because the worker shares the `immich-server`
container with the API. It is in the client artifact for a cloud run, and uses the
same `status`, `error`, and phase time ranges as `resource-usage.json`. Runs from
before this file existed have no worker data, and Immich telemetry was off for them.
A `warnings` list, when present, names parts that were not measured. Each phase has:

| Field | Source | Measures |
|---|---|---|
| `processes` | process-exporter | `cpu_percent` and `memory_resident_mb` (`mean`, `peak`) for `immich-api`, `immich-worker`, and `exiftool`. |
| `ffmpeg` | child CPU exporter | `cpu_seconds` and `cpu_percent.mean` for ffmpeg and ffprobe, from the CPU of the worker's finished children. |
| `unattributed` | cAdvisor and the above | `cpu_percent.mean` of `immich-server` CPU from `resource-usage.json` less the groups and `ffmpeg`, or empty with a `reason`. |
| `jobs` | worker telemetry | Jobs finished per job and outcome (`success`, `failed`, `skipped`), the totals, and `success_per_s`. `runs`, `runs_per_s`, and `mean_run_ms` cover every job the worker ran. |
| `queues_active` | worker telemetry | `mean` and `peak` jobs running at once per queue. |
| `steps` | worker telemetry | The 10 internal steps (repository methods), such as `media.transcode`, with the most `total_seconds`, with `calls` and `mean_ms`. |
| `steps_all` | worker telemetry | Every step except the wrappers, with the same fields plus `p50_ms`, `p95_ms` and `p99_ms`. Steps timed inside others have `nested_in`. |
| `chain` | the above | Time and share per job stage (metadata, thumbnail, other), the storage template's job outcomes, and exiftool and ffmpeg CPU. |

- **Process groups are set in `monitoring/process-exporter/config.yml`.** The worker
  is Immich's main process, named `immich`; the API is `immich-api`. Processes that
  match no group are left out, so the groups need not add up to the container's CPU.
- **`exiftool` reads 0 when it never ran.** Empty `immich-api` or `immich-worker`
  values mean the grouping failed, and a warning says so.
- **Process CPU is scraped every 5 seconds.** A process that exits between scrapes
  loses the CPU it used since the last one. The API, worker, and exiftool processes
  run for the whole test, so this hardly affects them. `cpu_percent` follows the same
  rules as `resource-usage.json`.
- **ffmpeg CPU is measured when each process exits.** ffmpeg and ffprobe usually run
  for well under a second, too briefly for process-exporter, so they are measured
  differently: when the worker collects a finished child, Linux adds all of that
  child's CPU to the worker's counters, which `monitoring/child-cpu-exporter` reads.
  - A process counts in the phase in which it exits, so a long transcode counts all
    at once at its end. There is no `peak` for the same reason.
  - The worker's other children, such as exiftool processes that Immich replaces
    after 500 tasks, are subtracted using their CPU as last seen, once a second. Up
    to a second of each such process's final CPU is counted as ffmpeg.
  - Runs before this measure existed have no reliable ffmpeg figure, so their CSV
    ffmpeg cells are empty.
- **`unattributed` is a cross-check.** Near 0 means the groups and ffmpeg account
  for the container's CPU. It is approximate, because cAdvisor samples every 15
  seconds and process-exporter every 5, so expect a few percent either way. It is
  empty when `resource-usage.json` has no per-container data, as on Docker Desktop.
- **The cross-check has been tested both ways.** In run 45298609977, `unattributed`
  was -5% during the 2 minute load phase and +1% during the 14 minute catch-up.
  A local test checked that it catches CPU the groups miss. It compared the
  `immich-server` cgroup CPU (the counter cAdvisor reads) with the same parts over
  three 120 second windows, with a one-thread busy loop running inside the container
  in the middle one. Unattributed CPU was 0.4% before, 100.3% during the loop, and
  0.5% after, so the loop showed up as almost exactly one thread.
- **Immich counts only some kinds of job.** v3.4.2 has no counter for metadata
  extraction, for example, so `by_job` and `success_per_s` (and the CSV's
  `worker_jobs_per_s`) leave those jobs out. `runs` counts every job from the timing
  of `job.run`, including skipped ones, which finish almost at once and lower
  `mean_run_ms`. A job counts in the phase where it finished.
- **Job counts can fall slightly short at the end of a phase.** Immich telemetry is
  scraped every 15 seconds, so jobs that finish in the last seconds before a phase
  ends may not have been scraped yet. In run 45298609977, 3,596 thumbnail jobs were
  counted for 3,622 uploads, 0.7% short.
- **Steps overlap.** The worker runs several jobs at once, and some steps call
  others, so step times can add up to more than the phase length. Use them to rank
  where the worker spends time, not as a breakdown of it. The `event` and `job`
  repositories are left out because they are timed around the other steps.
- **Don't add a `nested_in` step to its parents.** Its time is already inside
  theirs. The one that matters is `media.transform`, the resize that Optimization
  Hypothesis 1 changes.
- **Step percentiles are estimates** from Immich's histogram buckets (0.1 to
  10000 ms, listed in `step_notes`). Each can be off by up to its bucket's width,
  and anything over 10 s is empty.
- **`chain` shares are wall-clock time, not CPU.**
  - Metadata: `metadata.read_tags`, `media.probe`, `media.probe_packets`.
  - Thumbnail: `media.decode_image`, `media.generate_thumbnail`,
    `media.generate_thumbhash`, `media.transcode` (video thumbnails use ffmpeg;
    this also includes video encoding if it runs).
  - Other: everything else, mostly database and file calls.
  - exiftool and ffmpeg CPU are shown beside the shares, not added to them.
- **The storage template has no share.** It's off by default, so its jobs are
  skipped. `storage.*` is the file layer every stage uses, not this job.
- **Prometheus renames the telemetry.** Immich puts names inside metric names, such
  as `immich_jobs_asset_generate_thumbnails_success_total`. Prometheus stores this as
  `immich_jobs_total{immich_job="asset_generate_thumbnails",outcome="success"}`, and
  likewise `immich_queue_jobs{queue,state}` and
  `immich_repository_duration_ms_*{repository,method}`. Step times are in
  milliseconds.

The official Grafana k6 dashboard is provisioned automatically as **k6
Prometheus**. It uses the k6 metrics written through Prometheus remote write;
no custom result conversion is required.

## Stop replay

```bash
docker compose -f monitoring/replay-compose.yml \
  -p immich-results-replay down
```
