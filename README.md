# cmfabric — Cross-Chain Middleware SDK for ChainMaker & Hyperledger Fabric

[![Python](https://img.shields.io/badge/python-3.8%2B-blue)](https://www.python.org)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Version](https://img.shields.io/badge/badge-0.1.0-green)](CHANGELOG.md)
[![Tests](https://img.shields.io/badge/tests-24%20passed-brightgreen)](tests/)

A reusable Python SDK + CLI for building cross-chain applications that
bridge a **长安链 (ChainMaker v2.3+)** network to a **Hyperledger Fabric**
network. Ships with a working demo: digital wine certificates (数字酒证)
bridged between the two chains.

## Highlights

- Two-chain bridge: lock-and-mint style asset bridging with bidirectional transfer.
- 9 verification dimensions out of the box: connectivity, contract deployment,
  asset lock, cross-chain transport, asset unlock, multi-signature
  verification, cross-chain query, block-header sync, Merkle proof.
- Chain-agnostic API: every chain is wrapped behind a single
  `ChainAdapter` interface.
- Real ChainMaker support via gRPC + the canonical client1 certs.
- Real Hyperledger Fabric support via `fabric-sdk-py` (optional extra).
  Ships with a pure-Python reference ledger for CI / quickstart.
- Production-tested crypto: SHA-256, position-tagged Merkle proof
  generation / verification, off-chain committee multi-signature scheme.
- CLI (`cmfabric`): issue, query, bridge, verify, info, demo.

## Quickstart

### Install

```bash
pip install cmfabric
```

For real Hyperledger Fabric integration:

```bash
pip install cmfabric[fabric]
```

### Use from Python

```python
from cmfabric import (
    ChainMakerAdapter, FabricAdapter,
    CrossChainCommittee, WineCertBridge,
)

cm = ChainMakerAdapter(addr="127.0.0.1:12301")        # real ChainMaker node
fabric = FabricAdapter(channel_name="winechannel")    # pure-Python reference

committee = CrossChainCommittee(
    ["alice", "bob", "charlie", "dave", "eve"], threshold=3)
bridge = WineCertBridge(cm, fabric, committee)

cm.issue("WINE-001", "Moutai", "Kweichow", 2024, "Guizhou",
         100, "factory-A", 800000)

receipt = bridge.bridge("WINE-001", "chainmaker", "factory-B")
assert receipt.passed()

print(bridge.query_on_both("WINE-001"))
```

### Use the CLI

```bash
cmfabric issue  WINE-001 Moutai Kweichow 2024 Guizhou 100 factory-A 800000
cmfabric bridge WINE-001 chainmaker factory-B
cmfabric query  WINE-001
cmfabric verify WINE-001
cmfabric info
cmfabric demo
```

### Run the test suite

```bash
PYTHONPATH=src python -m pytest tests/
```

24 tests cover crypto, the Fabric adapter, the WineCert bridge, and the
background relayer.

## Architecture

```
        ┌──────────────────────────────────────────────────────┐
        │                  CrossChainRelayer                   │
        │  (event polling + header sync + relayer daemon)      │
        └──────┬───────────────────────────────────┬───────────┘
               │                                   │
       ┌───────▼────────┐                  ┌────────▼────────┐
       │ ChainMaker     │                  │ Hyperledger     │
       │ Adapter        │                  │ Fabric Adapter  │
       │ (real gRPC)    │                  │ (real SDK or    │
       │                │                  │  reference)     │
       └──────┬─────────┘                  └────────┬────────┘
              │                                    │
       ┌──────▼─────────┐                  ┌─────────▼────────┐
       │ ChainMaker v2  │                  │ WineCert chain-  │
       │ node           │                  │ code (Go on real │
       │ (gRPC:12301)   │                  │  Fabric, Python  │
       │                │                  │  in reference)   │
       └────────────────┘                  └───────────────────┘
```

- `ChainAdapter` (`cmfabric/adapters/base.py`) is the chain-agnostic
  contract: every adapter exposes `get_chain_info`, `get_latest_block`,
  `submit_remote_header`, `invoke`, `query`, `set_committee`, plus
  high-level helpers (`issue`, `query_cert`, `lock_for_cross_chain`,
  `unlock_from_cross_chain`, `mint_mirror`).
- `WineCertBridge` (`cmfabric/bridge.py`) implements the lock / mint /
  unlock flow against any two adapters.
- `CrossChainRelayer` (`cmfabric/relayer.py`) adds a polling daemon so
  cross-chain events can be observed in real time.
- `CrossChainCommittee` (`cmfabric/committee.py`) is the off-chain
  multi-signature scheme shared between the two chains.
- The Go WineCert contract source is bundled and intended to be deployed
  on a ChainMaker node with the docker-go VM enabled.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the full design.

## Configuration

The ChainMaker adapter expects client certificates at the canonical
ChainMaker v2.3 path:

```
/home/bob/cross-chain-demo-v2/cm-data/config/wx-org-solo/certs/wx-org.chainmaker.org/
├── ca/ca.crt
└── user/client1/
    ├── client1.tls.{key,crt}
    └── client1.sign.{key,crt}
```

Point `CM_NODE_ADDR` at any reachable gRPC endpoint. Override cert paths
via the `cert_paths=` constructor argument.

The Fabric adapter defaults to the in-process pure-Python reference
ledger. To switch to a real Fabric network, pass a fabric-sdk-py network
profile:

```python
fabric = FabricAdapter(channel_name="mychannel")
fabric.use_real_sdk("/path/to/network_profile.json")
```

Or set the environment variable `CMFABRIC_NETWORK_PROFILE`.

If no certs are found on disk, `ChainMakerAdapter` automatically enters
**stub mode**: business state still works locally, but cross-chain
witness txs are issued as `local-witness-...` ids instead of being sent
to the live chain. Useful for CI without a running ChainMaker node.

## Modules

| Module | Purpose |
|---|---|
| `cmfabric.adapters.base` | `ChainAdapter` abstract base + `BlockHeader` / `TxRecord` / `EventRecord` |
| `cmfabric.adapters.chainmaker` | Real ChainMaker v2.3 gRPC adapter |
| `cmfabric.adapters.fabric` | Hyperledger Fabric adapter + reference ledger + WineCert chaincode |
| `cmfabric.crypto` | SHA-256, committee signing, Merkle proof |
| `cmfabric.committee` | `CrossChainCommittee` multi-signature helper |
| `cmfabric.bridge` | `WineCertBridge` end-to-end cross-chain bridge |
| `cmfabric.relayer` | `CrossChainRelayer` polling daemon |
| `cmfabric.cli` | `cmfabric` command-line entry point |

## License

MIT — see [`LICENSE`](LICENSE).

## Related

- `cross-chain-demo-v3` — full reference implementation that motivated this SDK.
