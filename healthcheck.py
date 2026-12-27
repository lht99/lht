import json
import os
import urllib.request

state = os.environ.get("STATE_DIR", "/state")
if os.path.exists(state + "/client.json"):
    with open(state + "/client.json", encoding="utf-8") as handle:
        assert os.path.exists("/sys/class/net/" + json.load(handle)["interface"])
else:
    with open(state + "/server.json", encoding="utf-8") as handle:
        port = json.load(handle)["port"]
    urllib.request.urlopen("http://127.0.0.1:%d/healthz" % port, timeout=5).read()
