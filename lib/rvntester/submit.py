"""Transaction submission: local wallet broadcast, or through the public gateway."""

import time

from .rpc import RpcError


class Submitter:
    """Local mode: wallet RPCs broadcast themselves. Public mode (-walletbroadcast=0): fetch each signed
    transaction from the wallet, send it with the gateway's sendrawtransaction, and wait for it to relay
    back to the local mempool before mining."""

    def __init__(self, node, public=None, relay_timeout=90):
        self.node = node
        self.public = public
        self.relay_timeout = relay_timeout
        self.checked = False
        self.submitted = []
        self.external = set()

    def wallet_tx(self, method, *params):
        result = self.node.call(method, *params)
        if self.public:
            txids = result if isinstance(result, list) else [result.get("txid")] if isinstance(result, dict) else [result]
            self.submit([t for t in txids if isinstance(t, str) and len(t) == 64])
        return result

    def submit(self, txids):
        for txid in txids:
            if txid in self.external:
                continue
            if not self.checked:
                self.checked = True
                if self._in_mempool(txid):
                    raise RpcError(-1, "the local wallet broadcast this transaction itself; start the local node with "
                                       "-walletbroadcast=0 to test public submission")
            raw = self.node.call("gettransaction", txid)["hex"]
            try:
                self.public.call("sendrawtransaction", raw)
            except RpcError:
                try:
                    self.node.call("abandontransaction", txid)
                except RpcError:
                    pass
                raise
            self.submitted.append(txid)
        self.wait_local(txids)

    def broadcast_raw(self, hexstr):
        if self.public:
            txid = self.public.call("sendrawtransaction", hexstr)
            self.submitted.append(txid)
            return txid
        return self.node.call("sendrawtransaction", hexstr)

    def wait_local(self, txids):
        if not self.public:
            return
        deadline = time.time() + self.relay_timeout
        waiting = [t for t in txids if t not in self.external]
        while waiting:
            waiting = [t for t in waiting if not self._in_mempool(t) and not self._confirmed(t)]
            if not waiting:
                return
            if time.time() > deadline:
                raise RpcError(-1, f"submitted via the gateway but not relayed back within {self.relay_timeout}s: {', '.join(waiting)}")
            time.sleep(1)

    def _in_mempool(self, txid):
        try:
            self.node.call("getmempoolentry", txid)
            return True
        except RpcError:
            return False

    def _confirmed(self, txid):
        try:
            return bool(self.node.call("getrawtransaction", txid, True).get("blockhash"))
        except RpcError:
            return False
