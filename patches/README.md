# Immich patches

`immich-v3.4.2-skip-noop-resample.patch` is Optimization Hypothesis 1: Immich skips a thumbnail resize that would not change the image's size, so it no longer converts the image to float and back for nothing. It includes unit tests in `media.repository.spec.ts`.

It applies to Immich `v3.4.2` with `git apply`. The **Build optimized Immich image** workflow (`.github/workflows/build-optimized-immich.yml`) builds the patched server image, checks its thumbnails are pixel-identical to stock Immich with `scripts/thumbnail-quality.mjs`, and pushes it to GHCR as `immich-server:v3.4.2-optimization-hypothesis-1`.
