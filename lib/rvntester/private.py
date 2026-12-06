"""A throwaway regtest node this tester controls.

The clock is mocked to mid-2018 so blocks use X16R headers (regtest switches to
KAWPOW in 2020), which lets the tester build claim blocks from getblocktemplate.
Protected PQ assets are delayed with -vbparams so a legacy root can be issued
before they activate, which the migration case needs.
"""

import os
import secrets
import shutil
import socket
import subprocess
import tempfile
import time

from .rpc import Node, RpcError

START_TIME = 1527811200          # 2018-06-01, before the regtest KAWPOW date
PQ_ASSETS_START = START_TIME + 200_000


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PrivateChain:
    def __init__(self, ravend, workdir=None, keep=False):
        self.ravend = ravend
        self.keep = keep
        self.dir = workdir or tempfile.mkdtemp(prefix="rvn-private-")
        os.makedirs(self.dir, exist_ok=True)
        self.proc = None
        self.node = None

    def start(self):
        rpcport, port = _free_port(), _free_port()
        user, password = "tester", secrets.token_hex(16)
        with open(os.path.join(self.dir, "raven.conf"), "w", encoding="utf-8") as handle:
            handle.write("\n".join([
                "regtest=1", "server=1", "listen=0", f"port={port}", f"rpcport={rpcport}",
                "rpcbind=127.0.0.1", "rpcallowip=127.0.0.1", f"rpcuser={user}", f"rpcpassword={password}",
                "txindex=1", "assetindex=1", "fallbackfee=0.0001", "minrewardheight=5",
                f"vbparams=pq_assets:{PQ_ASSETS_START}:999999999999", "",
            ]))
        log = open(os.path.join(self.dir, "ravend.out"), "w", encoding="utf-8")
        self.proc = subprocess.Popen([self.ravend, f"-datadir={self.dir}", f"-mocktime={START_TIME}"],
                                     stdout=log, stderr=subprocess.STDOUT)
        self.node = Node(self.dir, port=rpcport, user=user, password=password)
        self.node.wait_ready()
        self.node.call("setmocktime", START_TIME)
        return self.node

    def advance_clock(self, seconds):
        info = self.node.call("getblockchaininfo")
        now = max(info.get("mediantime", START_TIME), START_TIME) + seconds
        self.node.call("setmocktime", now)

    def stop(self):
        if self.node:
            try:
                self.node.call("stop")
            except RpcError:
                pass
        if self.proc:
            try:
                self.proc.wait(timeout=120)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if not self.keep:
            shutil.rmtree(self.dir, ignore_errors=True)


def mine_until_active(node, forks, step=100, limit=4000):
    mined = 0
    while mined < limit:
        status = node.call("getblockchaininfo").get("bip9_softforks", {})
        if all(status.get(f, {}).get("status") == "active" for f in forks):
            return mined
        node.call("generate", step)
        mined += step
    raise RpcError(-1, f"deployments not active after {limit} blocks: {forks}")
