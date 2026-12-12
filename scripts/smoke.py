"""Usage: python scripts/smoke.py https://papertrade-api.onrender.com USERNAME PASSWORD
Logs in, reads the snapshot, opens a tiny BTC long with SL/TP, then closes it."""
import json, sys, time, urllib.request

base, user, pw = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]


def call(method, path, body=None, token=None):
    req = urllib.request.Request(base + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"HTTP_ERROR": e.code, "detail": e.read().decode()}


print("health   ", call("GET", "/health"))
tok = call("POST", "/auth/login", {"username": user, "password": pw}).get("token")
assert tok, "login failed"
print("login     ok")
for _ in range(10):                       # wait for first Binance tick
    snap = call("GET", "/snapshot", token=tok)
    if "BTCUSDT" in snap["quotes"]: break
    time.sleep(2)
q = snap["quotes"].get("BTCUSDT")
print("BTC quote", q)
assert q, "no BTC price: check Render logs (Binance geo-block? wrong region?)"
o = call("POST", "/orders", {"symbol": "BTCUSDT", "side": "long", "size": 0.01, "leverage": 20,
                             "sl": round(q["ask"] * 0.98, 2), "tp": round(q["ask"] * 1.02, 2)}, tok)
print("order    ", o)
time.sleep(2)
s = call("GET", "/snapshot", token=tok)
print("position ", s["positions"])
print("account  ", s["account"])
print("close    ", call("POST", f"/positions/{o['id']}/close", token=tok))
print("trades   ", call("GET", "/trades?limit=1", token=tok))
print("analytics", call("GET", "/analytics", token=tok))
