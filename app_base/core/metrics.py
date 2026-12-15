"""Prometheus metrics, DiddiObserve standard section 6.

Labels come from bounded sets only (route templates, service names, job names): never an id, a URL or a message.
One process serves the API and its background jobs, so one registry is enough.
"""

from collections.abc import Mapping

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest
from prometheus_client.core import CounterMetricFamily

HTTP_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
JOB_BUCKETS = (0.05, 0.25, 1, 5, 15, 60, 300)
KNOWN_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
UNMATCHED_ROUTE = "/_unmatched"

registry = CollectorRegistry()

_http_requests = Counter(
    "diddi_http_server_requests", "HTTP requests served", ["method", "route", "status_code"], registry=registry
)
_http_duration = Histogram(
    "diddi_http_server_request_duration_seconds", "HTTP request duration", ["method", "route"],
    buckets=HTTP_BUCKETS, registry=registry,
)
_dependency_requests = Counter(
    "diddi_dependency_requests", "Calls to other services", ["dependency", "operation", "outcome"], registry=registry
)
_dependency_duration = Histogram(
    "diddi_dependency_request_duration_seconds", "Duration of calls to other services", ["dependency", "operation"],
    buckets=HTTP_BUCKETS, registry=registry,
)
_jobs = Counter("diddi_jobs", "Background job cycles", ["job_type", "outcome"], registry=registry)
_job_duration = Histogram(
    "diddi_job_duration_seconds", "Background job cycle duration", ["job_type"], buckets=JOB_BUCKETS,
    registry=registry,
)
_heartbeat = Gauge(
    "diddi_worker_heartbeat_timestamp_seconds", "End of the last cycle", ["worker_type"], registry=registry
)
_queue_pending = Gauge("diddi_queue_pending", "Items waiting", ["queue"], registry=registry)
_queue_oldest = Gauge("diddi_queue_oldest_age_seconds", "Age of the oldest waiting item", ["queue"], registry=registry)
_queue_dead = Gauge("diddi_queue_dead_letter", "Items given up on", ["queue"], registry=registry)


def _method(method: str) -> str:
    return method.upper() if method.upper() in KNOWN_METHODS else "OTHER"


def observe_http(method: str, route: str | None, status_code: int, seconds: float) -> None:
    method, route = _method(method), route or UNMATCHED_ROUTE
    _http_requests.labels(method, route, str(status_code)).inc()
    _http_duration.labels(method, route).observe(seconds)


def observe_dependency(dependency: str, method: str, outcome: str, seconds: float) -> None:
    _dependency_requests.labels(dependency, _method(method), outcome).inc()
    _dependency_duration.labels(dependency, _method(method)).observe(seconds)


def observe_job(job: str, outcome: str, seconds: float) -> None:
    _jobs.labels(job, outcome).inc()
    _job_duration.labels(job).observe(seconds)
    _heartbeat.labels(job).set_to_current_time()


def set_queue(queue: str, *, pending: int, oldest_age_seconds: float, dead_letter: int) -> None:
    _queue_pending.labels(queue).set(pending)
    _queue_oldest.labels(queue).set(oldest_age_seconds)
    _queue_dead.labels(queue).set(dead_letter)


class _TelemetryLoss:
    def __init__(self, stats: Mapping[str, int]) -> None:
        self.stats = stats

    def collect(self):
        family = CounterMetricFamily("diddi_telemetry_dropped", "Telemetry records lost", labels=["signal", "reason"])
        for reason in ("dropped", "rejected"):
            family.add_metric(["otlp", reason], self.stats.get(f"{reason}_records", 0))
        yield family


def render(telemetry_stats: Mapping[str, int] | None = None) -> bytes:
    output = generate_latest(registry)
    if telemetry_stats is not None:
        loss = CollectorRegistry()
        loss.register(_TelemetryLoss(telemetry_stats))
        output += generate_latest(loss)
    return output
