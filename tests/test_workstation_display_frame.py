"""Lossless, opt-in display-reference transport over authored local frames."""

import copy
import json
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.workstation.api import create_app
from src.workstation.display_frame import pack_frame
from src.workstation.display_profile import DISPLAY_VENUES, DisplayProfile
from src.workstation.runtime import TerminalRuntime
from tools.display_fixture import AuthoredMarkets


PRIMARY = "kraken:spot-v2:spot:BTC/USD"


def unpack_independently(packed):
    """A wire consumer's inverse, deliberately independent of the encoder."""
    result = copy.deepcopy(
        {key: value for key, value in packed.items() if key != "reference_table"}
    )
    table = packed["reference_table"]
    analytics = result.get("analytics")
    if analytics is None:
        return result
    for metric in analytics.get("metrics", []):
        for field in ("asof", "quality", "trade_evidence"):
            if field in metric and metric[field] is not None:
                metric[field] = copy.deepcopy(table[metric[field]])
        for field in ("references", "trade_references"):
            if field in metric:
                metric[field] = [copy.deepcopy(table[index]) for index in metric[field]]
    for evidence in analytics.get("display_evidence", []):
        if "references" in evidence:
            evidence["references"] = [
                copy.deepcopy(table[index]) for index in evidence["references"]
            ]
    return result


def reference_frame():
    shared = {
        "session_id": "native-session",
        "ingest_ordinal": "17",
        "event_index": "0",
        "receive_mono_ns": "17123456789012345678",
        "receive_wall_ns": "1700000000000000000",
        "exchange_event_wall_ns": None,
        "clock_id": "authored-clock",
    }
    equal_but_distinct = dict(shared)
    equal_but_distinct["ingest_ordinal"] = "017"
    quality = {
        "integrity": "invalid",
        "capture_complete": False,
        "reason_codes": ["capture_lost", "control_disconnect"],
        "coverage": {"full_depth": False, "retained_bid_levels": 0},
    }
    evidence = {
        "complete": False,
        "reasons": ["capture_lost", "not_complete_history"],
        "first_ordinal": "17",
        "last_ordinal": "19",
    }
    return {
        "version": "1",
        "type": "frame",
        "session_id": "native-session",
        "frame_id": "1",
        "generation": "2",
        "status": "degraded",
        "source": {"id": "live", "mode": "live", "display_only": True},
        "selection": {"instrument_id": PRIMARY},
        "book": {
            "quality": quality,
            "revision": "19",
            "bids": [{"price": "90000.000000000000000001", "quantity": "0.00000001"}],
        },
        "analytics": {
            "asof": shared,
            "metrics": [
                {
                    "name": "best_bid",
                    "value": "90000.000000000000000001",
                    "asof": shared,
                    "quality": quality,
                    "trade_evidence": evidence,
                    "references": [shared, equal_but_distinct, shared],
                    "trade_references": [shared, equal_but_distinct],
                    "eligibility": {"eligible": False, "reasons": ["capture_lost"]},
                },
                {
                    "name": "spread_native",
                    "value": None,
                    "asof": None,
                    "quality": quality,
                    "trade_evidence": None,
                    "references": [],
                    "trade_references": [shared],
                    "eligibility": {
                        "eligible": False,
                        "reasons": ["control_disconnect"],
                    },
                },
                {"name": "optional_absent", "references": [equal_but_distinct]},
            ],
            "display_evidence": [
                {
                    "side": "bid",
                    "price": "90000.000000000000000001",
                    "references": [shared, equal_but_distinct],
                },
                {"side": "ask", "references": []},
            ],
            "tape": [{"trade": {"price": "90000.00", "quantity": "0.00000001"}}],
            "profile": [{"price": "90000.000000000000000001"}],
            "reasons": ["capture_lost"],
        },
        "monitor": {"rows": [], "reason": "control_disconnect"},
        "telemetry": {"ack_expired": 1, "published_mono_ns": "17123456789012345678"},
        "health": {"reasons": ["capture_lost", "control_disconnect"]},
        "error": None,
    }


def compact_bytes(value):
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


def test_pack_preserves_every_field_by_independent_unpack_without_mutating_producer():
    frame = reference_frame()
    original = copy.deepcopy(frame)
    packed = pack_frame(frame)
    serialized = json.loads(json.dumps(packed))
    assert unpack_independently(serialized) == original
    assert frame == original
    assert "reference_table" not in frame
    metrics = packed["analytics"]["metrics"]
    assert metrics[0]["asof"] == metrics[0]["references"][0]
    assert metrics[0]["references"][0] == metrics[0]["references"][2]
    assert metrics[0]["references"][0] == metrics[1]["trade_references"][0]
    assert metrics[0]["references"][0] != metrics[0]["references"][1]
    assert metrics[0]["references"][1] == metrics[2]["references"][0]
    assert packed["analytics"]["asof"] == frame["analytics"]["asof"]
    assert packed["book"] == frame["book"]
    assert packed["analytics"]["tape"] == frame["analytics"]["tape"]
    assert (
        packed["reference_table"][metrics[0]["asof"]]
        is frame["analytics"]["metrics"][0]["asof"]
    )
    assert frame == original

    next_frame = reference_frame()
    next_frame["frame_id"] = "2"
    next_frame["analytics"]["metrics"][0]["asof"]["ingest_ordinal"] = "21"
    second = pack_frame(next_frame)
    assert unpack_independently(json.loads(json.dumps(second))) == next_frame
    assert (
        second["reference_table"][second["analytics"]["metrics"][0]["asof"]][
            "ingest_ordinal"
        ]
        == "21"
    )


@pytest.mark.parametrize(
    "analytics", [None, {}, {"metrics": [], "display_evidence": []}]
)
def test_pack_null_and_empty_analytics_keep_all_other_values(analytics):
    frame = reference_frame()
    frame["analytics"] = analytics
    packed = pack_frame(frame)
    assert packed["reference_table"] == []
    assert unpack_independently(json.loads(json.dumps(packed))) == frame


def test_dense_provenance_is_smaller_without_omitting_any_metric_or_evidence():
    frame = reference_frame()
    analytics = frame["analytics"]
    metric = analytics["metrics"][0]
    metric["references"] = metric["references"] * 8
    metric["trade_references"] = metric["trade_references"] * 8
    analytics["metrics"] = [{**metric, "name": f"dense_{index}"} for index in range(48)]
    evidence = analytics["display_evidence"][0]
    evidence["references"] = evidence["references"] * 8
    analytics["display_evidence"] = [dict(evidence) for _ in range(32)]
    packed = pack_frame(frame)
    assert unpack_independently(json.loads(json.dumps(packed))) == frame
    assert compact_bytes(packed) < compact_bytes(frame) // 2


@contextmanager
def display_client():
    profile = DisplayProfile(DISPLAY_VENUES, PRIMARY, fixture=AuthoredMarkets())
    runtime = TerminalRuntime(display=profile)
    with TestClient(create_app(runtime), base_url="http://127.0.0.1") as client:
        yield client, runtime
    assert runtime.closed
    assert profile.registry.snapshot() == ()
    assert profile.transport.status()["connections"] == 0


def create(client, *, mode="live"):
    request = {"mode": mode}
    if mode == "live":
        request.update(source_id="live", instrument_id=PRIMARY)
    response = client.post("/api/v1/sessions", json=request)
    assert response.status_code == 201, response.text
    return response.json()


def stream_url(client, frame, presentation=""):
    return (
        f"ws://{client.base_url.host}:{client.base_url.port or 80}"
        f"/api/v1/stream?session_id={frame['session_id']}{presentation}"
    )


def test_real_display_api_and_websocket_negotiate_only_on_live_opt_in():
    with display_client() as (client, runtime):
        live = create(client)
        assert "reference_table" not in live
        response = client.get("/api/v1/sessions/" + live["session_id"])
        assert response.status_code == 200
        assert "reference_table" not in response.json()

        session = runtime.get(live["session_id"])
        original_frame = session.frame
        published = []

        async def traced_frame():
            frame = await original_frame()
            published.append(frame)
            return frame

        session.frame = traced_frame
        with client.websocket_connect(
            stream_url(client, live, "&presentation=references-v1")
        ) as websocket:
            compact = websocket.receive_json()
            assert "reference_table" in compact
            assert unpack_independently(compact) == published[0]
            assert compact["source"]["display_only"] is True
            websocket.send_json(
                {
                    "type": "ack",
                    "frame_id": compact["frame_id"],
                    "browser_receive_to_paint_ms": 1,
                }
            )
            following = websocket.receive_json()
            assert unpack_independently(following) == published[1]
            assert following["frame_id"] != compact["frame_id"]
            assert following["reference_table"] is not compact["reference_table"]

        plain = create(client)
        with client.websocket_connect(stream_url(client, plain)) as websocket:
            frame = websocket.receive_json()
            assert frame["type"] == "frame"
            assert "reference_table" not in frame

        demo = create(client, mode="demo")
        for url in (
            stream_url(client, demo, "&presentation=references-v1"),
            stream_url(client, plain, "&presentation=unsupported"),
        ):
            with pytest.raises(WebSocketDisconnect) as refused:
                with client.websocket_connect(url) as websocket:
                    websocket.receive_json()
            assert refused.value.code == 1008


def test_ordinary_non_display_session_refuses_opt_in_and_keeps_plain_v1():
    with TestClient(
        create_app(TerminalRuntime()), base_url="http://127.0.0.1"
    ) as client:
        demo = create(client, mode="demo")
        with pytest.raises(WebSocketDisconnect) as refused:
            with client.websocket_connect(
                stream_url(client, demo, "&presentation=references-v1")
            ) as websocket:
                websocket.receive_json()
        assert refused.value.code == 1008
        with client.websocket_connect(stream_url(client, demo)) as websocket:
            frame = websocket.receive_json()
            assert frame["type"] == "frame"
            assert "reference_table" not in frame
