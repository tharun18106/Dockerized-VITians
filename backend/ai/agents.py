from __future__ import annotations

import json
import os
from typing import Any
import urllib.error
import urllib.request

from services.simulator import RECOVERY_ACTIONS

VALID_ACTIONS = set(RECOVERY_ACTIONS.keys())


def _is_gemini_configured() -> bool:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    return bool(key and key != "your_gemini_api_key_here")


def _call_gemini_json(prompt: str) -> dict[str, Any] | None:
    """Call Gemini 2.5 Flash REST API requesting strict JSON output."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    url = (
        "https://generativelanguage.googleapis.com/v1beta/"
        f"models/gemini-2.5-flash:generateContent?key={api_key}"
    )
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
        },
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        text = payload["candidates"][0]["content"]["parts"][0]["text"]
        return json.loads(text)
    except (urllib.error.URLError, KeyError, IndexError, json.JSONDecodeError, TimeoutError):
        return None


def _build_runbook(action: str, service_id: str) -> list[str]:
    runbooks = {
        "rollback_deploy": [
            f"1. Pause canary traffic routing to {service_id} v2.5.0-rc1.",
            f"2. Restore container image tag v2.4.1 on {service_id}.",
            "3. Verify HTTP 5xx error rate drops below 0.5% on api-gateway.",
        ],
        "reset_db_pool": [
            "1. Inspect pg_stat_activity for idle-in-transaction locks.",
            f"2. Terminate stale connections and reset pool on {service_id}.",
            "3. Verify orders-api query latency returns below 80ms.",
        ],
        "scale_replicas": [
            f"1. Provision +2 horizontal replicas for {service_id} behind load balancer.",
            "2. Drain queued requests across expanded worker pool.",
            "3. Confirm CPU utilization stabilizes below 50%.",
        ],
        "restart_service": [
            f"1. Gracefully drain active connections on {service_id}.",
            f"2. Rolling restart unhealthy container instance for {service_id}.",
            "3. Confirm heap memory & latency return to baseline.",
        ],
        "flush_cache": [
            "1. Snapshot hot-key stats on redis-cache.",
            "2. Flush fragmented cache namespace and warm critical keys.",
            "3. Verify cache hit ratio > 90% and normal memory usage.",
        ],
    }
    return runbooks.get(
        action,
        [f"1. Execute {action} on {service_id}.", "2. Validate post-action health probes."],
    )


def _heuristic_rca(
    anomalies: list[dict[str, Any]],
    telemetry: list[dict[str, Any]],
    knowledge_base: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministic multi-signal RCA + Knowledge Base matcher used as safe fallback."""
    svc_map = {s["id"]: s for s in telemetry}
    all_logs = "\n".join(log for s in telemetry for log in s.get("logs", []))

    if "postgres-db" in svc_map and (
        "connection slots" in all_logs or svc_map["postgres-db"]["metrics"]["latency_ms"] >= 500
    ):
        root_service = "postgres-db"
        root_cause = "Postgres connection pool exhaustion causing cascading timeouts in orders-api and api-gateway."
        recommended_action = "reset_db_pool"
        alternative_action = "restart_service"
        confidence = 0.94
        priority = "P1"
        predictive_forecast = "Total checkout outage in < 60s if pool remains locked."
        estimated_savings = 140.0
    elif "orders-api" in svc_map and (
        "v2.5.0-rc1" in all_logs or svc_map["orders-api"]["metrics"]["error_rate_percent"] >= 15.0
    ):
        root_service = "orders-api"
        root_cause = "Faulty deployment v2.5.0-rc1 on orders-api introducing unhandled exceptions and upstream 502s."
        recommended_action = "rollback_deploy"
        alternative_action = "restart_service"
        confidence = 0.95
        priority = "P1"
        predictive_forecast = "Sustained 30%+ checkout failure rate impacting revenue SLA."
        estimated_savings = 185.0
    elif "api-gateway" in svc_map and (
        "Ingress RPS" in all_logs or svc_map["api-gateway"]["metrics"]["cpu_percent"] >= 80.0
    ) and svc_map["orders-api"]["status"] == "healthy":
        root_service = "api-gateway"
        root_cause = "Predictive ingress load surge pushing api-gateway CPU toward saturation."
        recommended_action = "scale_replicas"
        alternative_action = "restart_service"
        confidence = 0.90
        priority = "P2"
        predictive_forecast = "Saturation & HTTP 503 throttling projected within 4 minutes."
        estimated_savings = 75.0
    elif any(s["metrics"]["memory_percent"] >= 88.0 for s in telemetry):
        mem_svc = max(telemetry, key=lambda s: s["metrics"]["memory_percent"])
        root_service = mem_svc["id"]
        root_cause = f"Memory leak and GC thrashing on {root_service} (memory {mem_svc['metrics']['memory_percent']}%)."
        recommended_action = "restart_service"
        alternative_action = "flush_cache"
        confidence = 0.91
        priority = "P2"
        predictive_forecast = "OOMKill restart loop predicted within 3 minutes."
        estimated_savings = 80.0
    else:
        cpu_svc = max(telemetry, key=lambda s: s["metrics"]["cpu_percent"])
        root_service = cpu_svc["id"]
        root_cause = f"Compute saturation on {root_service} (CPU {cpu_svc['metrics']['cpu_percent']}%, latency {cpu_svc['metrics']['latency_ms']}ms)."
        recommended_action = "scale_replicas"
        alternative_action = "restart_service"
        confidence = 0.89
        priority = "P2"
        predictive_forecast = "Queue backlog will breach 1000ms SLA in ~2 minutes."
        estimated_savings = 70.0

    affected_chain = [
        s["id"]
        for s in telemetry
        if s["id"] == root_service or root_service in s.get("depends_on", [])
    ]
    evidence = [
        line
        for s in telemetry
        for line in s.get("logs", [])
        if "ERROR" in line or "WARN" in line
    ][-4:]
    if not evidence:
        evidence = [f"{a['service_id']}: {', '.join(a['reasons'])}" for a in anomalies][:3]

    kb_match = next(
        (kb for kb in knowledge_base if kb["root_service"] == root_service and kb["action"] == recommended_action),
        None,
    )

    return {
        "root_service": root_service,
        "root_cause": root_cause,
        "affected_chain": affected_chain,
        "evidence": evidence,
        "recommended_action": recommended_action,
        "alternative_action": alternative_action,
        "confidence": confidence,
        "priority": priority,
        "predictive_forecast": predictive_forecast,
        "estimated_savings_usd": estimated_savings,
        "kb_reference": kb_match["id"] if kb_match else None,
        "model_used": "heuristic-fallback",
    }


def investigate_and_plan(
    anomalies: list[dict[str, Any]],
    telemetry: list[dict[str, Any]],
    knowledge_base: list[dict[str, Any]],
    autonomous_mode: bool = True,
) -> dict[str, Any]:
    """Run Multi-Agent SRE pipeline: Observer -> Investigator -> Predictor/Cost -> Remediator."""
    result: dict[str, Any] | None = None

    if _is_gemini_configured():
        compact_telemetry = [
            {
                "id": s["id"],
                "depends_on": s["depends_on"],
                "version": s["version"],
                "status": s["status"],
                "metrics": s["metrics"],
                "logs": s["logs"][-4:],
            }
            for s in telemetry
        ]
        prompt = (
            "You are Project Sentinel's 4-Agent Cloud SRE System (Observer, Investigator, Cost/Predictor, Remediator).\n"
            "Analyze the anomalies, service dependency graph, logs, and knowledge base.\n"
            "Return ONLY valid JSON with keys:\n"
            '  "root_service": one of ["api-gateway", "orders-api", "redis-cache", "postgres-db"],\n'
            '  "root_cause": concise 1-sentence root cause explanation,\n'
            '  "affected_chain": list of impacted service IDs,\n'
            '  "evidence": list of 2-4 exact log lines or metric readings,\n'
            f'  "recommended_action": one of {sorted(VALID_ACTIONS)},\n'
            f'  "alternative_action": one of {sorted(VALID_ACTIONS)},\n'
            '  "priority": "P1" | "P2" | "P3",\n'
            '  "predictive_forecast": 1-sentence short-term risk forecast,\n'
            '  "estimated_savings_usd": number between 40 and 300,\n'
            '  "confidence": float between 0.5 and 0.99.\n\n'
            f"Anomalies: {json.dumps(anomalies)}\n"
            f"Telemetry: {json.dumps(compact_telemetry)}\n"
            f"Knowledge Base: {json.dumps(knowledge_base[:5])}\n"
        )
        llm_out = _call_gemini_json(prompt)
        if llm_out and llm_out.get("recommended_action") in VALID_ACTIONS:
            result = {
                "root_service": llm_out.get("root_service", anomalies[0]["service_id"]),
                "root_cause": llm_out.get("root_cause", "Anomalous service degradation detected."),
                "affected_chain": llm_out.get("affected_chain", [a["service_id"] for a in anomalies]),
                "evidence": llm_out.get("evidence", [])[:4],
                "recommended_action": llm_out["recommended_action"],
                "alternative_action": llm_out.get("alternative_action", "restart_service"),
                "priority": llm_out.get("priority", "P1"),
                "predictive_forecast": llm_out.get("predictive_forecast", "Service degradation expected to escalate."),
                "estimated_savings_usd": float(llm_out.get("estimated_savings_usd", 95.0)),
                "confidence": float(llm_out.get("confidence", 0.88)),
                "kb_reference": None,
                "model_used": "gemini-2.5-flash",
            }

    if result is None:
        result = _heuristic_rca(anomalies, telemetry, knowledge_base)

    action_meta = RECOVERY_ACTIONS[result["recommended_action"]]
    risk_level = action_meta["risk_level"]
    requires_approval = (not autonomous_mode) or (risk_level in {"medium", "high"})

    result["risk_level"] = risk_level
    result["action_label"] = action_meta["label"]
    result["requires_approval"] = requires_approval
    result["runbook_steps"] = _build_runbook(result["recommended_action"], result["root_service"])
    result["agent_trace"] = [
        {
            "agent": "Observer Agent",
            "role": "Telemetry & Z-Score Filtering",
            "finding": f"Isolated {len(anomalies)} anomalous service signal(s); prioritized as {result['priority']}.",
        },
        {
            "agent": "Investigator Agent",
            "role": "Dependency & Log RCA",
            "finding": f"Correlated chain {' → '.join(result['affected_chain'])}; root service is {result['root_service']}.",
        },
        {
            "agent": "Predictor & Cost Agent",
            "role": "SLA & Cost Impact",
            "finding": f"{result['predictive_forecast']} (Est. SLA loss prevented: ${result['estimated_savings_usd']:.0f})",
        },
        {
            "agent": "Remediator Agent",
            "role": "Runbook & Safeguards",
            "finding": (
                f"Selected '{result['recommended_action']}' ({risk_level} risk). "
                + ("Paused for human approval." if requires_approval else "Authorized for autonomous execution.")
            ),
        },
    ]
    return result
