# API Reference

## `cmfabric`

Top-level exports:

```python
from cmfabric import (
    ChainAdapter, ChainMakerAdapter, FabricAdapter,
    FabricChannel, WineCertChaincode,
    BlockHeader, TxRecord, EventRecord, ChainInfo,
    sha256_hex, committee_sign, verify_committee_signatures,
    merkle_root, build_merkle_proof, verify_merkle_proof,
    CrossChainCommittee, CrossChainRelayer,
    WineCertBridge, CrossChainMessage,
)
```

## `cmfabric.adapters.base`

### `class ChainAdapter(abc.ABC)`

Chain-agnostic contract that every adapter implements. Subclass it to
plug in a new chain.

```python
class ChainAdapter:
    name: str

    def get_chain_info(self) -> ChainInfo: ...
    def get_latest_block(self) -> BlockHeader: ...
    def get_block(self, height: int) -> Optional[BlockHeader]: ...
    def get_tx(self, tx_id: str) -> Optional[TxRecord]: ...
    def submit_remote_header(self, header: BlockHeader) -> str: ...
    def query_remote_header(self, chain_id: str,
                            height: Optional[int] = None) -> BlockHeader: ...
    def invoke(self, method: str, args: Dict[str, str],
               sync: bool = True) -> TxRecord: ...
    def query(self, method: str, args: Dict[str, str]) -> TxRecord: ...
    def set_committee(self, members: List[str], threshold: int) -> TxRecord: ...
```

Convenience methods (mixin):

- `issue(wine_id, name, producer, vintage, region, bottle_count, issuer, valuation)`
- `query_cert(wine_id)`
- `lock_for_cross_chain(wine_id, to_chain, new_owner, target_tx_hash, block_height=0)`
- `unlock_from_cross_chain(wine_id, source_chain, source_tx_hash, source_block_height, merkle_proof, committee_signatures, source_header)`
- `mint_mirror(wine_id, name, producer, vintage, region, bottle_count, issuer, valuation, source_chain, source_tx_hash, merkle_proof, committee_signatures, source_header, new_owner)`

### Dataclasses

- `class BlockHeader(chain_id, height, block_hash, tx_root, state_root, timestamp, submitted_by="", submitted_at=0)`
- `class TxRecord(tx_id, chain, method, args, timestamp, block_height=0, block_hash="", code=0, message="OK", result="", events=[])`
- `class EventRecord(chain, topic, data, tx_id, block_height=0, timestamp=0)`
- `class ChainInfo(chain_id, version, height, block_hash="", extra={})`

## `cmfabric.adapters.chainmaker`

### `class ChainMakerAdapter(ChainAdapter)`

```python
ChainMakerAdapter(
    addr: str = "127.0.0.1:12301",
    cert_paths: Optional[tuple] = None,
    sqlite_path: Optional[str] = None,
    signer_user: str = "client1",
    chain_id: str = "chain1",
)
```

Public methods inherited from `ChainAdapter`. Additional helpers:

- `get_cm_tx(tx_id) -> Dict` — fetch a real ChainMaker tx by id
  (independent verification).
- `get_recent_events(topic=None) -> List[Dict]` — recent events from
  the local event log / sqlite.

### `class WineCertChaincode` (also exposed under `cmfabric.adapters.fabric`)

Pure-Python reference implementation of the WineCert contract. Methods
mirror the Go contract one-for-one:

- `Init(ctx)`
- `IssueWineCert(ctx)`
- `QueryWineCert(ctx)`
- `TransferWineCert(ctx)`
- `LockForCrossChain(ctx)`
- `UnlockFromCrossChain(ctx)`
- `MintMirror(ctx)`
- `SubmitRemoteHeader(ctx)`
- `QueryRemoteHeader(ctx)`
- `SetCommittee(ctx)`

## `cmfabric.adapters.fabric`

### `class FabricAdapter(ChainAdapter)`

```python
FabricAdapter(
    channel_name: str = "winechannel",
    chaincode: str = "wine-cert",
    real_sdk: Optional[FabricSdkBridge] = None,
)
```

Public methods inherited from `ChainAdapter`. Additional:

- `use_real_sdk(profile_path: str) -> FabricAdapter` — switch to a real
  fabric-sdk-py network profile.
- `use_reference()` — switch back to the in-process reference ledger.
- `channel: Optional[FabricChannel]`
- `chaincode_obj: Optional[WineCertChaincode]`

### `class FabricChannel`

In-process Fabric-compatible channel:

```python
FabricChannel(name: str)
├── deploy_chaincode(name, cc: WineCertChaincode)
├── invoke(chaincode, method, args, creator="relayer", sync=True)
├── query(chaincode, method, args)
├── force_flush() -> Optional[Block]
├── get_block(height: int) -> Optional[Block]
└── (channels.blocks / events / pending for inspection)
```

### `class FabricSdkBridge`

Optional wrapper around the `fabric-sdk-py` package:

```python
FabricSdkBridge(profile_path, channel_name, chaincode="wine-cert")
├── invoke(method, args)
└── query(method, args)
```

## `cmfabric.crypto`

```python
sha256_hex(data: Union[bytes, str]) -> str
short_member(member: str) -> str
committee_sign(message: Union[bytes, str], member: str) -> str
verify_committee_signatures(message, sigs, committee, threshold) -> Tuple[bool, str]
merkle_root(items: Sequence[str]) -> str
build_merkle_proof(items: Sequence[str], index: int) -> List[Tuple[str, str]]
verify_merkle_proof(leaf: str, proof: List, root: str) -> bool
```

## `cmfabric.committee`

### `class CrossChainCommittee`

```python
CrossChainCommittee(members: List[str], threshold: int)
├── sign(message: bytes, member: str) -> Dict[str, str]
├── collect_signatures(message: bytes) -> List[Dict[str, str]]
└── verify(message: bytes, sigs: List[Dict[str, str]]) -> Tuple[bool, str]
```

## `cmfabric.bridge`

### `class WineCertBridge`

```python
WineCertBridge(chainmaker: ChainAdapter, fabric: ChainAdapter,
               committee: CrossChainCommittee)

├── query_on_both(wine_id: str) -> Dict[str, Any]
├── sync_header(src: ChainAdapter, dst: ChainAdapter, height: Optional[int]) -> BlockHeader
├── build_message(src, src_chain_name, dst_chain_name, msg_type,
│                wine_id, payload, src_tx_id, src_block_height) -> CrossChainMessage
└── bridge(wine_id, src_chain_name, new_owner_on_dest) -> BridgeReceipt
```

### `class CrossChainMessage`

```python
@dataclass
class CrossChainMessage:
    msg_id: str
    src_chain: str
    dst_chain: str
    msg_type: str           # LOCK / MINT / UNLOCK / HEADER
    wine_id: str
    payload: Dict[str, Any]
    src_tx_id: str
    src_block_height: int
    src_block_hash: str
    src_tx_root: str
    merkle_proof: List[Any]  # [(sib, 'L'|'R'), ...] or []
    committee_signatures: List[Dict[str, str]]
    timestamp: int
```

### `class BridgeReceipt`

```python
@dataclass
class BridgeReceipt:
    wine_id: str
    src: str
    dst: str
    steps: List[BridgeStep]
    cm_cert: Optional[Dict]
    fabric_cert: Optional[Dict]

    def passed(self) -> bool: ...
```

## `cmfabric.relayer`

### `class CrossChainRelayer(WineCertBridge)`

```python
CrossChainRelayer(chainmaker, fabric, committee, poll_interval: float = 2.0)

├── start()                            # background daemon thread
├── stop()
├── poll_once() -> List[Dict]           # manual poll
└── events: List[Dict]                  # collected events
```

## `cmfabric.cli`

```
cmfabric [--version]
cmfabric issue   <wine_id> <name> <producer> <vintage> <region> <bottles> <issuer> <valuation> [--chain chainmaker|fabric]
cmfabric query   <wine_id>
cmfabric bridge  <wine_id> <src_chain> <new_owner>
cmfabric verify  <wine_id>
cmfabric info
cmfabric committee [--members a,b,c] [--threshold N]
cmfabric relayer <start|stop|status> [--interval SECONDS]
cmfabric demo
```
