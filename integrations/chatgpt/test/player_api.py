"""Exercise Rift's Flask bridge without launching a player or reading real data."""

import os
import logging
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
with tempfile.TemporaryDirectory() as data_dir:
    os.environ["RIFT_DATA_DIR"] = data_dir
    import rift

    base = "http://127.0.0.1:8000"
    with rift.app.test_client() as client:
        invalid = client.post("/api/chatgpt/request", base_url=base, json={"action": []})
        assert invalid.status_code == 400
        external = client.post("/api/chatgpt/request", base_url=base, headers={"Origin": "https://example.test"}, json={"action": "status"})
        assert external.status_code == 403
        external = client.post("/api/chatgpt/request", base_url=base, environ_overrides={"REMOTE_ADDR": "192.0.2.1"}, json={"action": "status"})
        assert external.status_code == 403

    response = []

    def request_status():
        with rift.app.test_client() as client:
            response.append(client.post("/api/chatgpt/request", base_url=base, json={"action": "status", "value": {}}))

    thread = threading.Thread(target=request_status)
    thread.start()
    with rift.app.test_client() as client:
        commands = client.get("/api/player/commands?wait=2", base_url=base).get_json()["commands"]
        assert commands[0]["cmd"] == "chatgpt"
        request_id = commands[0]["value"]["id"]
        result = client.post("/api/chatgpt/result", base_url=base, json={"id": request_id, "result": {"playing": False}})
        assert result.status_code == 200
    thread.join(timeout=3)
    assert response[0].status_code == 200
    assert response[0].get_json() == {"playing": False}
    assert not rift._chatgpt_pending
    rift.shutdown_backend()
    logging.shutdown()
    print("Rift Flask bridge: 4 checks passed")
