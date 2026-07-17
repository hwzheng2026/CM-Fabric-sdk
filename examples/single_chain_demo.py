"""Minimal example — issue + query on a single chain.

Useful for sanity-checking your ChainMaker connection before plugging
it into the bridge.
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from cmfabric import ChainMakerAdapter, FabricAdapter


def main():
    cm = ChainMakerAdapter(addr=os.environ.get("CM_NODE_ADDR",
                                                "127.0.0.1:12301"))
    fabric = FabricAdapter()

    print("[chainmaker] info:", cm.get_chain_info())
    print("[fabric]     info:", fabric.get_chain_info())

    cm.issue("WINE-TINY", "Maotai", "Kweichow", 2024, "Guizhou",
             10, "factory-A", 80000)
    print("[chainmaker] cert:", json.dumps(
        json.loads(cm.query_cert("WINE-TINY").result), indent=2))


if __name__ == "__main__":
    main()
