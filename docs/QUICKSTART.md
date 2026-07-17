# Quickstart

## 0. Prerequisites

- Python ≥ 3.8
- (Optional, for real ChainMaker) A running ChainMaker v2.3+ node with
  gRPC reachable at `CM_NODE_ADDR` (default `127.0.0.1:12301`) and
  client1 certificates at the canonical path.
- (Optional, for real Fabric) `pip install cmfabric[fabric]` plus a
  fabric-sdk-py network profile.

## 1. Install

```bash
git clone https://github.com/hwzheng2026/CM-Fabric-sdk
cd CM-Fabric-sdk
pip install -e .            # editable install
# or
pip install cmfabric
```

## 2. Run the test suite

```bash
PYTHONPATH=src python -m pytest tests/ -v
```

Expected:

```
24 passed in 0.7s
```

## 3. Self-contained demo (no live chains)

```bash
PYTHONPATH=src python -m cmfabric.cli demo
```

This runs the full lock → mint → unlock flow against the in-process
reference Fabric ledger and the ChainMaker adapter in **stub mode**
(no live ChainMaker needed).

## 4. Real ChainMaker

```bash
export CM_NODE_ADDR=127.0.0.1:12301
PYTHONPATH=src python -c "
from cmfabric import ChainMakerAdapter
cm = ChainMakerAdapter()
print(cm.get_chain_info())
print(cm.get_latest_block())
"
```

Each business call now produces a real witness tx on the live
ChainMaker chain. Verify independently with:

```python
info = cm.get_cm_tx('<tx_id>')
print(info)
```

## 5. End-to-end bridge against a real ChainMaker

```bash
PYTHONPATH=src python -m cmfabric.cli \
    issue  WINE-001 Moutai Kweichow 2024 Guizhou 100 factory-A 800000
PYTHONPATH=src python -m cmfabric.cli \
    bridge WINE-001 chainmaker factory-B
PYTHONPATH=src python -m cmfabric.cli \
    query  WINE-001
```

## 6. Real Fabric

```python
from cmfabric import FabricAdapter

fabric = FabricAdapter(channel_name="mychannel")
fabric.use_real_sdk("/etc/fabric-sdk-py/network.json")
print(fabric.get_chain_info())
```

## 7. Custom business flow

Implement your own bridge against the `ChainAdapter` surface:

```python
from cmfabric import ChainMakerAdapter, FabricAdapter

cm = ChainMakerAdapter()
fabric = FabricAdapter()

# Pre-flight: pick a wine on chainmaker
wine = json.loads(cm.query_cert("WINE-001").result)

# Move it
cm.lock_for_cross_chain("WINE-001", "fabric", "new-owner", "TBD")
fabric.mint_mirror(
    wine_id="WINE-001",
    name=wine["name"], producer=wine["producer"],
    vintage=wine["vintage"], region=wine["region"],
    bottle_count=wine["bottle_count"],
    issuer=wine["issuer"], valuation=wine["valuation"],
    source_chain="chainmaker", source_tx_hash="...",
    merkle_proof=[], committee_signatures=[...],
    source_header={...}, new_owner="new-owner",
)
```

The high-level `WineCertBridge` already does this for you; the example
shows what the SDK looks like under the hood.
