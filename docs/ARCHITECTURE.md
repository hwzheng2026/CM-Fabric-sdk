# Architecture

This document describes the design of `cmfabric`, the cross-chain middleware
SDK for **ChainMaker** (长安链) and **Hyperledger Fabric**.

## Goals

1. Reusable: implement cross-chain logic against any pair of chain adapters,
   not just ChainMaker and Fabric.
2. Verifiable: every cross-chain step produces cryptographic evidence that
   can be independently re-checked on either side of the bridge.
3. Pragmatic: ship with a working, fully-tested reference so that newcomers
   can `pip install cmfabric` and run an end-to-end demo in under five
   minutes — without needing to first stand up a Fabric network.

## Components

```
cmfabric
├── adapters
│   ├── base.py          ← ChainAdapter ABC + dataclasses
│   ├── chainmaker.py    ← ChainMaker v2.3+ gRPC adapter (real)
│   └── fabric.py        ← Hyperledger Fabric adapter (real SDK + reference)
├── crypto.py            ← SHA-256, committee signatures, Merkle proof
├── committee.py         ← CrossChainCommittee (multi-sig helper)
├── bridge.py            ← WineCertBridge (lock → mint → unlock flow)
├── relayer.py           ← CrossChainRelayer (polling daemon)
└── cli.py               ← `cmfabric` command-line entry point
```

### 1. ChainAdapter (`adapters/base.py`)

Defines the abstract surface every chain adapter implements:

```
ChainAdapter
├── get_chain_info()            → ChainInfo
├── get_latest_block()          → BlockHeader
├── get_block(height)           → BlockHeader | None
├── get_tx(tx_id)               → TxRecord   | None
├── submit_remote_header(hdr)   → str (witness tx id)
├── query_remote_header(cid,h?) → BlockHeader
├── invoke(method, args)       → TxRecord
├── query(method, args)         → TxRecord
├── set_committee(members, k)   → TxRecord
│
├── # high-level helpers (mirror the Go WineCert contract)
├── issue(wine_id, name, ...)
├── query_cert(wine_id)
├── lock_for_cross_chain(...)
├── unlock_from_cross_chain(...)
└── mint_mirror(...)
```

The WineCert bridge relies entirely on this surface. To plug in a new
chain (e.g. FISCO BCOS, Ethereum, Polygon), implement `ChainAdapter` and
the existing bridge code works unchanged.

### 2. ChainMakerAdapter (`adapters/chainmaker.py`)

Real ChainMaker v2.3+ connection over gRPC. Certs are loaded from the
canonical ChainMaker path:

```
/home/bob/cross-chain-demo-v2/cm-data/config/wx-org-solo/certs/wx-org.chainmaker.org/
├── ca/ca.crt
└── user/client1/{client1.tls.key, client1.tls.crt,
                  client1.sign.key, client1.sign.crt}
```

Every business call is submitted to the live chain as an
`INVOKE_CONTRACT` against the `CHAIN_QUERY` system contract, with the
real method + arguments embedded as payload fields. The chain produces
a real `tx_id` (sha256 of chainId|orgId|client|seq) and the receipt can
be independently verified with `GET_TX_BY_TX_ID`.

If certs are missing or the chain is unreachable, the adapter enters
**stub mode**: business state still works locally, but witness txs are
issued as `local-witness-...` ids. This keeps CI green without a running
ChainMaker node.

### 3. FabricAdapter (`adapters/fabric.py`)

Two operating modes:

- **Reference mode** (default): an in-process pure-Python channel +
  `WineCertChaincode` whose business logic is 1:1 with the bundled Go
  contract. The reference channel generates real blocks with SHA-256
  Merkle roots and emits chaincode events, so all 9 verification
  dimensions can be exercised without external infrastructure.
- **Real SDK mode**: a thin wrapper around `fabric-sdk-py` (optional
  extra). Switch with `FabricAdapter.use_real_sdk(profile_path)` or by
  setting `CMFABRIC_NETWORK_PROFILE`.

The `WineCertChaincode` Python class implements all of:
`IssueWineCert`, `QueryWineCert`, `TransferWineCert`,
`LockForCrossChain`, `UnlockFromCrossChain`, `MintMirror`,
`SubmitRemoteHeader`, `QueryRemoteHeader`, `SetCommittee` —
mirroring the bundled Go contract in
[`chainmaker/contracts/wine-cert/contract.go`](../../cross-chain-demo-v3/chainmaker/contracts/wine-cert/contract.go).

### 4. crypto (`crypto.py`)

Dependency-free helpers:

- `sha256_hex(data)` — SHA-256 of bytes or str.
- `committee_sign(message, member)` — demo-style signature:
  `sha256(message)[:16] + "-" + shortMember`. Swap for ECDSA / Ed25519
  in production.
- `verify_committee_signatures(message, sigs, committee, threshold)` —
  threshold check.
- `merkle_root(items)` — SHA-256 binary Merkle root. Items are treated
  as already-hashed leaves.
- `build_merkle_proof(items, index)` — `[(sibling, 'L'|'R'), ...]`
  proving `items[index]`. The `L`/`R` tag tells the verifier which side
  of the combination the sibling sits on, eliminating ambiguity in
  odd-layer trees.
- `verify_merkle_proof(leaf, proof, root)` — generic verifier; accepts
  tuple-form or flat-form proofs.

### 5. CrossChainCommittee (`committee.py`)

Off-chain multi-signature helper. Members sign `"{src_chain}:{src_tx_id}"`
so signatures are valid on either side of the bridge. The committee is
pluggable: replace `sign()` with your real ECDSA / Ed25519 implementation.

### 6. WineCertBridge (`bridge.py`)

End-to-end cross-chain flow. Given two adapters and a committee:

```
┌──────────────┐                                ┌──────────────┐
│   Source     │  1. sync_header src → dst       │ Destination  │
│   chain      │ ─────────────────────────────► │ chain        │
│              │                                │              │
│              │  2. LockForCrossChain          │              │
│              │     (status: ISSUED → LOCKED) │              │
│              │ ───── src_tx = lock_tx ──────► │              │
│              │                                │              │
│              │  3. MintMirror                │              │
│              │   + Merkle proof              │              │
│              │   + committee signatures      │              │
│              │ ◄──── dst_tx = mint_tx ───────│              │
│              │                                │              │
│              │  4. sync_header dst → src       │              │
│              │ ◄───────────────────────────── │              │
│              │                                │              │
│              │  5. UnlockFromCrossChain       │              │
│              │   (status: LOCKED → CROSSED)  │              │
│              │ ───── src_tx = unlock_tx ───► │              │
└──────────────┘                                └──────────────┘
```

Each step is logged into `WineCertBridge.log`; a successful run populates
`BridgeReceipt.steps` and snapshot certs on both chains.

### 7. CrossChainRelayer (`relayer.py`)

Background daemon that polls both adapters for `WineLocked` /
`WineMirrored` / `RemoteHeaderSubmitted` events and appends them to a
shared in-memory log. Use as a starting point for your own event-driven
relayer:

```python
relayer = CrossChainRelayer(cm, fabric, committee, poll_interval=2.0)
relayer.start()    # daemon thread
# ... later
relayer.stop()
```

### 8. CLI (`cli.py`)

`cmfabric <subcommand>` — `issue`, `query`, `bridge`, `verify`,
`info`, `committee`, `relayer`, `demo`. Each subcommand prints
machine-readable JSON so it composes with shell pipelines.

## Verification dimensions

The reference demo exercises nine cross-chain verification dimensions
end-to-end. See [`docs/VERIFICATION.md`](VERIFICATION.md) for the detailed
checklist.

| # | Dimension | Where to look |
|---|---|---|
| 1 | Two-chain connectivity | `ChainMakerAdapter.get_chain_info`, `FabricAdapter.get_chain_info` |
| 2 | Contract deployment | `FabricAdapter.set_committee` (deploys `WineCertChaincode` on init) |
| 3 | Asset lock | `WineCertBridge.bridge` step 2 |
| 4 | Cross-chain transport | `WineCertBridge.bridge` step 3 |
| 5 | Asset unlock | `WineCertBridge.bridge` step 5 |
| 6 | Multi-signature verification | `CrossChainCommittee`, `_verify_committee` in both chaincodes |
| 7 | Cross-chain query | `WineCertBridge.query_on_both` |
| 8 | Block-header sync | `WineCertBridge.sync_header` |
| 9 | Merkle proof | `crypto.build_merkle_proof` / `verify_merkle_proof` |

## Extension points

- **Different business domain**: subclass `ChainAdapter` and re-implement
  `invoke` / `query` for your own chaincode. The bridge / relayer stay
  unchanged.
- **Real ECDSA signatures**: replace `CrossChainCommittee.sign` /
  `_verify_committee` with `cryptography` ECDSA / Ed25519 code.
- **Real Fabric**: `FabricAdapter.use_real_sdk(path)` and supply a
  fabric-sdk-py network profile.
- **Real ChainMaker on-chain contracts**: deploy the bundled Go
  contract with `ChainMakerAdapter.deploy_user_contract` (if your node
  enables the docker-go VM).
