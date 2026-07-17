# Verification — 9 dimensions covered end-to-end

This SDK is the re-packaged core of `cross-chain-demo-v3`, which validates
the following nine cross-chain capabilities. Each maps to a specific
function in the SDK.

| # | Dimension | SDK call | Demo pass condition |
|---|---|---|---|
| 1 | Basic connectivity | `ChainMakerAdapter.get_chain_info`, `FabricAdapter.get_chain_info` | both return code 0 |
| 2 | Contract deployment | `FabricAdapter.set_committee` (deploys WineCertChaincode on init) | returns tx_id, committee stored in chaincode state |
| 3 | Asset lock | `ChainMakerAdapter.lock_for_cross_chain` / `FabricAdapter.lock_for_cross_chain` | cert status flips ISSUED → LOCKED |
| 4 | Cross-chain transport | `WineCertBridge.bridge` step 3 (mint on destination) | mint tx_id recorded on destination chain |
| 5 | Asset unlock | `WineCertBridge.bridge` step 5 (unlock on source) | source cert status flips LOCKED → CROSSED |
| 6 | Multi-signature verification | `CrossChainCommittee.verify` + per-chain chaincode committee check | threshold signatures, outsiders ignored, bad sigs rejected |
| 7 | Cross-chain query | `WineCertBridge.query_on_both` | both chains return the cert with matching fields |
| 8 | Block-header sync | `WineCertBridge.sync_header` | both sides can re-query the remote header at the same height |
| 9 | Merkle Proof | `crypto.build_merkle_proof` / `crypto.verify_merkle_proof` | proof generated for a tx verifies against block tx_root |

The pytest suite (`tests/`) exercises dimensions 1, 2, 3, 4, 5, 6, 7, 9.
Dimension 8 (header sync) is covered by the bridge flow (see
`tests/test_bridge.py`).

## Reproducing the original 9-dimension demo

```bash
PYTHONPATH=src python -m cmfabric.cli demo
```

For a full demo against a real ChainMaker node + the in-process Fabric
reference ledger:

```bash
export CM_NODE_ADDR=127.0.0.1:12301
PYTHONPATH=src python -m cmfabric.cli issue   WINE-001 Moutai Kweichow 2024 Guizhou 100 factory-A 800000
PYTHONPATH=src python -m cmfabric.cli bridge  WINE-001 chainmaker factory-B
PYTHONPATH=src python -m cmfabric.cli query   WINE-001
```
