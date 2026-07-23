from prometheus_client import Counter, Histogram

REQUESTS = Counter("injection_prevention_requests_total", "Pipeline requests", ["config"])
LATENCY = Histogram(
    "injection_prevention_latency_seconds",
    "Pipeline latency",
    ["config"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
BLOCKED = Counter("injection_prevention_blocked_total", "Blocked requests", ["config"])

