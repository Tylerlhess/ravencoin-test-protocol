"""JSON-RPC clients: the local node (typed params over HTTP) and the public gateway."""

import base64
import json
import os
import time
import urllib.error
import urllib.request


class RpcError(Exception):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code
        self.text = text

    def __str__(self):
        return f"{self.code}: {self.text}"


def _post(url, payload, headers, timeout):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            return json.loads(body)
        except ValueError:
            raise RpcError(exc.code, f"http {exc.code}: {body[:200]!r}")
    except (urllib.error.URLError, OSError) as exc:
        raise RpcError(-1, f"unreachable: {exc}")


def read_conf(datadir):
    conf = {}
    path = os.path.join(datadir, "raven.conf")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                conf.setdefault(k.strip(), v.strip())
    return conf


class Node:
    """Local node over HTTP JSON-RPC. Credentials come from raven.conf or the cookie."""

    def __init__(self, datadir, port=None, user=None, password=None, timeout=300):
        self.datadir = datadir
        conf = read_conf(datadir)
        self.port = int(port or conf.get("rpcport") or 18443)
        self.user = user or conf.get("rpcuser")
        self.password = password or conf.get("rpcpassword")
        self.timeout = timeout
        self.url = f"http://127.0.0.1:{self.port}/"
        self.calls = 0

    def _auth(self):
        if self.user and self.password:
            token = f"{self.user}:{self.password}"
        else:
            cookie = os.path.join(self.datadir, "regtest", ".cookie")
            with open(cookie, encoding="utf-8") as handle:
                token = handle.read().strip()
        return "Basic " + base64.b64encode(token.encode()).decode()

    def call(self, method, *params):
        self.calls += 1
        out = _post(self.url, {"jsonrpc": "1.0", "id": self.calls, "method": method, "params": list(params)},
                    {"Authorization": self._auth(), "Content-Type": "application/json"}, self.timeout)
        if out.get("error"):
            err = out["error"]
            raise RpcError(err.get("code", -1), err.get("message", "rpc error"))
        return out.get("result")

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *params: self.call(name, *params)

    def wait_ready(self, seconds=120):
        deadline = time.time() + seconds
        last = None
        while time.time() < deadline:
            try:
                return self.call("getblockcount")
            except (RpcError, OSError, FileNotFoundError) as exc:
                last = exc
                time.sleep(0.5)
        raise RpcError(-1, f"node did not become ready: {last}")


class PublicRpc:
    """The public gateway. Parameters keep their JSON types."""

    def __init__(self, url, timeout=60):
        self.url = url
        self.timeout = timeout

    def call(self, method, *params):
        out = _post(self.url, {"jsonrpc": "1.0", "id": "tester", "method": method, "params": list(params)},
                    {"Content-Type": "application/json"}, self.timeout)
        if out.get("error"):
            err = out["error"]
            raise RpcError(err.get("code", -1), f"public rpc {method}: {err.get('message')}")
        return out.get("result")


def http_json(url, body, timeout=60):
    """POST JSON to a non-RPC endpoint (faucet, explorer). Returns (status, parsed)."""
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        text = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(text)
        except ValueError:
            return exc.code, {"error": text[:300]}
    except (urllib.error.URLError, OSError) as exc:
        return -1, {"error": f"unreachable: {exc}"}
