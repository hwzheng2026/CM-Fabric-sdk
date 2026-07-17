"""Real-Fabric example — uses fabric-sdk-py to talk to a Hyperledger Fabric
network defined by ``CMFABRIC_NETWORK_PROFILE``.

Run with::

    pip install cmfabric[fabric]
    export CMFABRIC_NETWORK_PROFILE=/etc/fabric-sdk-py/network.json
    PYTHONPATH=src python examples/real_fabric_demo.py
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from cmfabric import (
    ChainMakerAdapter, FabricAdapter, CrossChainCommittee,
    WineCertBridge,
)


def main():
    profile = os.environ.get("CMFABRIC_NETWORK_PROFILE")
    if not profile:
        raise SystemExit(
            "set CMFABRIC_NETWORK_PROFILE to your fabric-sdk-py network "
            "profile JSON path before running this example")

    cm = ChainMakerAdapter(addr=os.environ.get("CM_NODE_ADDR",
                                                "127.0.0.1:12301"))
    fabric = FabricAdapter(channel_name="mychannel")
    fabric.use_real_sdk(profile)

    committee = CrossChainCommittee(
        ["alice", "bob", "charlie", "dave", "eve"], threshold=3)
    bridge = WineCertBridge(cm, fabric, committee)

    wine_id = f"WINE-FABRIC-{os.urandom(2).hex().upper()}"
    cm.issue(wine_id, "Wuliangye", "Wuliangye", 2024, "Sichuan",
             50, "factory-X", 500000)
    receipt = bridge.bridge(wine_id, "chainmaker", "factory-Y")
    print(json.dumps({
        "wine_id": wine_id,
        "passed": receipt.passed(),
        "steps": [(s.name, s.tx_id, s.block_height) for s in receipt.steps],
    }, indent=2))
    cm.close()


if __name__ == "__main__":
    main()
