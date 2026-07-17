"""End-to-end cross-chain demo against two in-process adapters.

Run with::

    PYTHONPATH=src python examples/wine_cert_demo.py

For a real ChainMaker node, set ``CM_NODE_ADDR`` before invoking.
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
    cm = ChainMakerAdapter(
        addr=os.environ.get("CM_NODE_ADDR", "127.0.0.1:12301"),
        sqlite_path=os.environ.get("CMFABRIC_DEMO_DB",
                                   "/tmp/cmfabric-wine-demo.db"),
    )
    fabric = FabricAdapter(channel_name="winechannel-demo")

    committee = CrossChainCommittee(
        ["alice", "bob", "charlie", "dave", "eve"], threshold=3)
    bridge = WineCertBridge(cm, fabric, committee)

    fabric.set_committee(committee.members, committee.threshold)

    wine_id = f"WINE-DEMO-{os.urandom(2).hex().upper()}"
    print(f"[demo] issuing {wine_id} on ChainMaker")
    cm.issue(wine_id, "Moutai", "Kweichow", 2024, "Guizhou",
             100, "factory-A", 800000)

    print("[demo] bridging chainmaker -> fabric")
    receipt = bridge.bridge(wine_id, "chainmaker", "factory-B")
    print(f"[demo] passed = {receipt.passed()}")
    for s in receipt.steps:
        print(f"  - {s.name:24s} tx={s.tx_id[:24]}...")

    print("[demo] querying on both chains")
    snapshot = bridge.query_on_both(wine_id)
    print(json.dumps(snapshot, ensure_ascii=False, indent=2, default=str))

    cm.close()


if __name__ == "__main__":
    main()
