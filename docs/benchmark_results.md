# Benchmark results

## 1. Response time with and without caching

| Metric | Without cache | With cache | Speedup |
|---|---|---|---|
| info: average response time (ms) | 16.823 | 14.492 | 1.2x |
| info: median (ms) | 12.304 | 7.95 | 1.5x |
| info: 95th percentile (ms) | 34.356 | 32.713 | 1.1x |
| purchase: average response time (ms) | 62.764 | 72.124 | 0.9x |

## 2. Cache consistency and its overhead (with cache)

| Measurement | Value |
|---|---|
| Stale reads after a catalog update | 0 / 3 |
| Cache HIT latency, mean (ms) | 14.376 |
| Cache MISS latency, mean (ms) | 17.288 |
| First read after an update (cache miss), mean (ms) | 26.003 |
| Second read after the update (cache hit), mean (ms) | 11.601 |
| Catalog update (includes its invalidate call), mean (ms) | 53.296 |
| One /invalidate call, mean (ms) | 14.814 |

Stale reads without cache (sanity check): 0 / 3
