"""Необов’язкові OTLP-траси; без endpoint робота сервісу не змінюється."""

import os

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.aio_pika import AioPikaInstrumentor
from opentelemetry.instrumentation.asyncpg import AsyncPGInstrumentor
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

_provider = None


def configure_tracing(app, service_name):
    global _provider
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    if not endpoint:
        return
    if _provider is None:
        _provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint, timeout=3),
                                                       schedule_delay_millis=500))
        trace.set_tracer_provider(_provider)
        AsyncPGInstrumentor().instrument()
        HTTPXClientInstrumentor().instrument()
        AioPikaInstrumentor().instrument()
    FastAPIInstrumentor.instrument_app(app, tracer_provider=_provider,
                                      excluded_urls="health,ready,metrics,well-known")
