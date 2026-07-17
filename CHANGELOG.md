# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [0.1.0] - 2026-07-17

### Added

- Initial public release.
- `ChainAdapter` abstract interface.
- `ChainMakerAdapter` — real ChainMaker v2.3+ gRPC adapter with optional
  sqlite persistence and stub-mode fallback for CI.
- `FabricAdapter` — Hyperledger Fabric adapter with a pure-Python
  reference ledger (channel + chaincode + block + events) and an
  optional `fabric-sdk-py` bridge for real Fabric networks.
- `WineCertBridge` — end-to-end lock / mint / unlock cross-chain flow.
- `CrossChainRelayer` — background polling daemon.
- `CrossChainCommittee` — off-chain multi-signature helper.
- Position-tagged Merkle proof generation and verification in
  `cmfabric.crypto`.
- `cmfabric` CLI with `issue`, `query`, `bridge`, `verify`, `info`,
  `committee`, `relayer`, `demo` sub-commands.
- 24-test pytest suite (crypto, Fabric adapter, bridge, relayer).
- Documentation: README, ARCHITECTURE, QUICKSTART, API, VERIFICATION.
