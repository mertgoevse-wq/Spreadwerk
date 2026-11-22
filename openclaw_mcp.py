"""Spreadwerk MCP server over stdio. Read-only unless explicitly enabled for a paper study."""

import argparse
import gzip
import io
import json
import sys
import zlib
from http.client import HTTPConnection, HTTPException

PROTOCOL = "2025-11-25"
SUPPORTED_PROTOCOLS = {PROTOCOL, "2025-06-18", "2025-03-26", "2024-11-05"}
VENUES = ("Binance", "Bitstamp", "Bitvavo", "Coinbase", "Kraken")
MAX_REQUEST = 65_536
MAX_SNAPSHOT = 4_194_304
STUDY_TOOL = "start_model_study"
SWARM_TOOL = "start_strategy_swarm"
DASHBOARD_ERRORS = (OSError, ValueError, EOFError, HTTPException, RecursionError, zlib.error)


def obj(value):
    return value if isinstance(value, dict) else {}


def counts(value, *fields):
    return {name: value[name] for name in fields if type(value.get(name)) is int and value[name] >= 0}


def swarm_status(snapshot):
    swarm = obj(snapshot.get("swarm"))
    states = ("IDLE", "QUEUED", "RUNNING", "CANCELLING", "CANCELLED", "COMPLETE", "PARTIAL", "NO_EVIDENCE", "FAILED")
    return {"mode": "PAPER_ONLY", "status": swarm.get("status") if swarm.get("status") in states else "unknown",
            **counts(obj(swarm.get("totals")), "markets", "bars", "screened", "finalists",
                     "holdout_evaluated", "passed_at_25", "reused", "failed")}


def status(snapshot):
    coverage = obj(snapshot.get("coverage"))
    autopilot = obj(snapshot.get("autopilot"))
    current = obj(autopilot.get("current"))
    cycle = obj(autopilot.get("cycle"))
    universe = obj(obj(snapshot.get("universe")).get("summary"))
    result = {
        "mode": "PAPER_ONLY",
        "paper_running": snapshot.get("paper_running", snapshot.get("running")) is True,
        "venues": {venue: counts(obj(coverage[venue]), "fresh", "eligible", "indications")
                   for venue in VENUES if venue in coverage},
        **counts(obj(snapshot.get("account")), "trade_count"),
        "autopilot": {
            "enabled": autopilot.get("enabled") is True,
            "state": autopilot.get("state") if isinstance(autopilot.get("state"), str) else "unknown",
            "current_job": current.get("kind") if isinstance(current.get("kind"), str) else None,
            "current_progress": counts(current, "progress").get("progress"),
            "cycle_id": cycle.get("id") if isinstance(cycle.get("id"), str) else None,
        },
    }
    for key in ("active_markets", "research_eligible", "paper_tradeable"):
        if type(universe.get(key)) is int and universe[key] >= 0:
            result.setdefault("universe", {})[key] = universe[key]
    return result


def research(snapshot):
    state = obj(snapshot.get("research"))
    report = obj(state.get("report"))
    history = obj(obj(snapshot.get("strategy")).get("history"))
    model_study_state = history.get("status")
    strategy_report = obj(history.get("report"))
    strategy_cleanup = {**obj(strategy_report.get("cleanup")), **obj(history.get("cleanup"))}
    cleanup_counts = counts(strategy_cleanup, "deleted", "remaining")
    activity = state.get("status")
    evidence = report.get("evidence")
    states = ("idle", "running", "complete", "error")
    result = {
        "status": activity if activity in states else "unknown",
        "model_study_status": model_study_state if model_study_state in states else "unavailable",
        "saved_report_available": bool(report),
        "saved_holdout_ready": report.get("holdout_ready") is True,
        "saved_quote_replay": evidence == "quote_replay",
        **counts(report, "training_rows", "holdout_rows", "holdout_signals", "holdout_positive_after_delay",
                 "paper_positive_after_delay"),
        "progress": counts(obj(state.get("progress")), "completed", "total"),
    }
    if "deleted" in cleanup_counts:
        result["cleanup_deleted"] = cleanup_counts["deleted"]
    if "remaining" in cleanup_counts:
        result["cleanup_remaining"] = cleanup_counts["remaining"]
    if isinstance(strategy_report.get("markets"), list):
        result["strategy_markets"] = len(strategy_report["markets"])
    if isinstance(strategy_report.get("venues_covered"), list):
        result["strategy_venues"] = len(strategy_report["venues_covered"])
    if isinstance(strategy_report.get("models_trained"), list):
        result["strategy_models"] = len(strategy_report["models_trained"])
    return result


def qualification(snapshot):
    state = obj(snapshot.get("qualification"))
    if state.get("error") or type(state.get("running")) is not bool:
        return {"available": False}
    stats = obj(state.get("stats"))
    return {
        "available": True,
        "running": state["running"],
        "aligned": state.get("aligned") is True,
        **counts(stats, "aligned_frames", "closed_cycles"),
        **counts(obj(state.get("account")), "trade_count"),
    }


TOOLS = {
    "status": (status, "Read Spreadwerk paper-simulation status, public feed coverage and simulated trade count."),
    "research": (research, "Read historical research activity, model study status and saved holdout replay-signal counts."),
    "qualification": (qualification, "Read separate forward paper qualification status, aligned frames, fills and closed cycles."),
    "swarm_status": (swarm_status, "Read the CPU strategy swarm status and completed counts in PAPER_ONLY mode."),
}


def dashboard_json(port, path, expected_status, *, body=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=4)
    try:
        headers = {"Accept": "application/json", "Accept-Encoding": "gzip"}
        if body is not None:
            headers.update({"Content-Type": "application/json", "X-Bot-Request": "1"})
        connection.request("GET" if body is None else "POST", path, body=body, headers=headers)
        with connection.getresponse() as response:
            if response.status != expected_status:
                raise ValueError("Unexpected HTTP status")
            encoding = response.getheader("Content-Encoding", "identity")
            raw = response.read(MAX_SNAPSHOT + 1)
        if len(raw) > MAX_SNAPSHOT:
            raise ValueError("Unexpected response size")
        if encoding == "gzip":
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as payload:
                raw = payload.read(MAX_SNAPSHOT + 1)
        elif encoding != "identity":
            raise ValueError("Unexpected response encoding")
        if len(raw) > MAX_SNAPSHOT:
            raise ValueError("Unexpected response size")
        return obj(json.loads(raw))
    finally:
        connection.close()


def load_snapshot(port):
    snapshot = dashboard_json(port, "/api/state", 200)
    if snapshot.get("app") != "spreadwerk" or snapshot.get("mode") != "PAPER_ONLY":
        raise ValueError("Unexpected application or mode")
    return snapshot


def tool_error(message):
    return {"isError": True, "content": [{"type": "text", "text": message}]}


def tool_result(port, name):
    try:
        snapshot = load_snapshot(port)
    except DASHBOARD_ERRORS:
        return tool_error("Der lokale Spreadwerk-Paper-Status ist nicht erreichbar. Prüfe den Dashboard-Start und Port.")
    if name in (STUDY_TOOL, SWARM_TOOL):
        path, body = ("/api/swarm", b'{"action":"start"}') if name == SWARM_TOOL else ("/api/strategy", b"{}")
        try:
            if dashboard_json(port, path, 202, body=body).get("ok") is not True:
                raise ValueError("Unexpected response")
        except DASHBOARD_ERRORS:
            return tool_error("Der Studienstart wurde nicht bestätigt. Prüfe den Status im Spreadwerk-Dashboard.")
        summary = {"accepted": True}
    else:
        summary = TOOLS[name][0](snapshot)
    return {"content": [{"type": "text", "text": json.dumps(summary, ensure_ascii=False)}],
            "structuredContent": summary}


def rpc(message, port, paper_control):
    def failure(code, description):
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": description}}

    request = obj(message)
    request_id = request.get("id")
    method = request.get("method")
    if type(request_id) not in (int, str):
        request_id = None
    if request.get("jsonrpc") != "2.0" or not isinstance(method, str):
        return failure(-32600, "Invalid request")
    if "id" not in request:
        return None
    params = request.get("params", {})
    if request_id is None or not isinstance(params, dict):
        return failure(-32602, "Invalid request ID or params")

    if method == "initialize":
        version = params.get("protocolVersion")
        result = {"protocolVersion": version if isinstance(version, str) and version in SUPPORTED_PROTOCOLS else PROTOCOL,
                  "serverInfo": {"name": "spreadwerk", "version": "1.0.0"}, "capabilities": {"tools": {}}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        schema = {"type": "object", "properties": {}, "additionalProperties": False}
        hints = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
        result = {"tools": [{"name": name, "description": description, "inputSchema": schema, "annotations": hints}
                            for name, (_, description) in TOOLS.items()]}
        if paper_control:
            result["tools"].append({
                "name": SWARM_TOOL, "inputSchema": schema,
                "description": "Queue the local strategy swarm against public archives after an explicit user request. Paper research only.",
                "annotations": {**hints, "readOnlyHint": False, "openWorldHint": True},
            })
            result["tools"].append({
                "name": STUDY_TOOL, "inputSchema": schema,
                "description": "Start Spreadwerk's historical paper model study after an explicit user request.",
                "annotations": {**hints, "readOnlyHint": False, "idempotentHint": False, "openWorldHint": True},
            })
    elif method == "tools/call":
        name = params.get("name")
        allowed = isinstance(name, str) and (name in TOOLS or (name in (STUDY_TOOL, SWARM_TOOL) and paper_control))
        if not allowed or params.get("arguments", {}) != {}:
            return failure(-32602, "Expected a listed tool with no arguments")
        result = tool_result(port, name)
    else:
        return failure(-32601, "Method not found")
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766, help="Spreadwerk's loopback dashboard port")
    parser.add_argument("--allow-paper-control", action="store_true", help="Publish the optional paper model study tool")
    args = parser.parse_args()
    port = args.port
    if not 1 <= port <= 65535:
        parser.error("--port must be between 1 and 65535")

    stream = sys.stdin.buffer
    while raw := stream.readline(MAX_REQUEST + 1):
        if len(raw) > MAX_REQUEST:
            while raw and not raw.endswith(b"\n"):
                raw = stream.readline(MAX_REQUEST + 1)
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32600, "message": "Request too large"}}
        else:
            try:
                message = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError):
                response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            else:
                response = rpc(message, port, args.allow_paper_control)
        if response is not None:
            print(json.dumps(response, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
