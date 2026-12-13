# Benchmark results

## 1. Response time with and without caching

| Metric | Without cache | With cache | Speedup |
|---|---|---|---|
| info: average response time (ms) | 23.934 | 13.98 | 1.7x |
| info: median (ms) | 21.231 | 15.518 | 1.4x |
| info: 95th percentile (ms) | 46.416 | 23.948 | 1.9x |
| purchase: average response time (ms) | 151.318 | 202.127 | 0.7x |

## 2. Cache consistency and its overhead (with cache)

| Measurement | Value |
|---|---|
| Stale reads after a catalog update | 20 / 20 |
| Cache HIT latency, mean (ms) | 13.556 |
| Cache MISS latency, mean (ms) | 34.727 |
| First read after an update (cache miss), mean (ms) | 11.44 |
| Second read after the update (cache hit), mean (ms) | 12.216 |
| Catalog update (includes its invalidate call), mean (ms) | 105.616 |
| One /invalidate call, mean (ms) | 11.991 |

Stale reads without cache (sanity check): 0 / 20
