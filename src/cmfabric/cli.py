"""``cmfabric`` CLI.

Sub-commands:

  - ``cmfabric issue   <wine_id> <name> <producer> <vintage> <region> <bottles> <issuer> <valuation> <chain>``
  - ``cmfabric query   <wine_id>``
  - ``cmfabric bridge  <wine_id> <src_chain> <new_owner>``
  - ``cmfabric verify  <wine_id>``
  - ``cmfabric info``
  - ``cmfabric demo``        — run the bundled 9-dimension verification
  - ``cmfabric committee [members] [threshold]``
  - ``cmfabric relayer start|stop|status``

Real ChainMaker requires ``CM_NODE_ADDR`` (default ``127.0.0.1:12301``) and
the canonical client1 certificates at the path baked into
``ChainMakerAdapter``. Fabric defaults to the in-process reference ledger;
set ``CMFABRIC_NETWORK_PROFILE`` to a fabric-sdk-py profile to use a real
Fabric network.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional

from . import __version__
from .adapters.chainmaker import ChainMakerAdapter
from .adapters.fabric import FabricAdapter, FabricChannel, WineCertChaincode
from .bridge import WineCertBridge
from .committee import CrossChainCommittee
from .relayer import CrossChainRelayer
from .crypto import (
    merkle_root,
    build_merkle_proof,
    verify_merkle_proof,
    verify_committee_signatures,
)


# ---------- shared helpers ----------

def _make_adapters(args) -> tuple:
    cm = ChainMakerAdapter(addr=os.environ.get("CM_NODE_ADDR",
                                                "127.0.0.1:12301"))
    profile = os.environ.get("CMFABRIC_NETWORK_PROFILE")
    fabric = FabricAdapter()
    if profile:
        fabric.use_real_sdk(profile)
    return cm, fabric


def _print(obj: Any):
    if isinstance(obj, (dict, list)):
        print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))
    else:
        print(obj)


# ---------- subcommands ----------

def cmd_issue(args):
    cm, _ = _make_adapters(args)
    target = args.chain
    adp = cm if target == "chainmaker" else _make_adapters(args)[1]
    tx = adp.issue(args.wine_id, args.name, args.producer,
                   int(args.vintage), args.region, int(args.bottles),
                   args.issuer, int(args.valuation))
    _print({"chain": target, "wine_id": args.wine_id, "tx": tx.tx_id,
            "code": tx.code, "message": tx.message})


def cmd_query(args):
    cm, fabric = _make_adapters(args)
    bridge = WineCertBridge(cm, fabric,
                            CrossChainCommittee(["a", "b"], 1))
    out = bridge.query_on_both(args.wine_id)
    _print(out)


def cmd_bridge(args):
    cm, fabric = _make_adapters(args)
    committee = CrossChainCommittee(["alice", "bob", "charlie", "dave", "eve"],
                                     threshold=3)
    bridge = WineCertBridge(cm, fabric, committee)
    receipt = bridge.bridge(args.wine_id, args.src_chain, args.new_owner)
    _print({
        "wine_id": receipt.wine_id,
        "src": receipt.src, "dst": receipt.dst,
        "passed": receipt.passed(),
        "steps": [{"name": s.name, "chain": s.chain, "tx_id": s.tx_id,
                    "block_height": s.block_height, "detail": s.detail}
                   for s in receipt.steps],
        "cm_cert": receipt.cm_cert,
        "fabric_cert": receipt.fabric_cert,
    })


def cmd_verify(args):
    cm, fabric = _make_adapters(args)
    out = {"wine_id": args.wine_id}
    try:
        out["chainmaker"] = json.loads(cm.query_cert(args.wine_id).result)
    except Exception as e:
        out["chainmaker"] = {"error": str(e)}
    try:
        out["fabric"] = json.loads(fabric.query_cert(args.wine_id).result)
    except Exception as e:
        out["fabric"] = {"error": str(e)}
    _print(out)


def cmd_info(args):
    cm, fabric = _make_adapters(args)
    _print({"chainmaker": cm.get_chain_info().__dict__,
            "fabric": fabric.get_chain_info().__dict__,
            "cmfabric_version": __version__})


def cmd_committee(args):
    cm, fabric = _make_adapters(args)
    members = args.members.split(",") if args.members else \
        ["alice", "bob", "charlie", "dave", "eve"]
    threshold = args.threshold or (len(members) + 1) // 2
    cm.set_committee(members, threshold)
    fabric.set_committee(members, threshold)
    _print({"members": members, "threshold": threshold})


def cmd_relayer(args):
    cm, fabric = _make_adapters(args)
    committee = CrossChainCommittee(["alice", "bob", "charlie"], 2)
    relayer = CrossChainRelayer(cm, fabric, committee,
                                poll_interval=args.interval)
    if args.action == "start":
        relayer.start()
        print(f"relayer started (pid-like thread: {relayer._thread.name});"
              f" polling every {args.interval}s")
        try:
            while True:
                import time; time.sleep(5)
                for e in relayer.events[-5:]:
                    _print(e)
        except KeyboardInterrupt:
            relayer.stop()
            print("relayer stopped")
    elif args.action == "stop":
        relayer.stop()
        print("stopped")
    elif args.action == "status":
        _print({
            "running": bool(relayer._thread and relayer._thread.is_alive()),
            "events_collected": len(relayer.events),
        })


def cmd_demo(args):
    """Run a self-contained end-to-end demonstration against two in-process
    Fabric-like ledgers + a fake ChainMaker stub.

    We use the Fabric reference ledger plus a thin wrapper that records
    witness receipts without a live ChainMaker node — that way the demo
    runs in CI. To exercise a real ChainMaker node, point
    ``CM_NODE_ADDR`` at one and use the higher-level Python API directly.
    """
    # build a tiny in-memory chainmaker stub for the demo
    from .adapters.chainmaker import ChainMakerAdapter

    # Reference Fabric
    fabric = FabricAdapter()

    # ChainMakerAdapter talks to a real node if available; otherwise we
    # use the SQLite-persistent in-memory mode.
    cm = ChainMakerAdapter(
        addr=os.environ.get("CM_NODE_ADDR", "127.0.0.1:12301"),
        sqlite_path=os.environ.get("CMFABRIC_DEMO_DB",
                                   "/tmp/cmfabric-demo.db"),
    )

    committee = CrossChainCommittee(
        ["alice", "bob", "charlie", "dave", "eve"], threshold=3)
    bridge = WineCertBridge(cm, fabric, committee)
    wid = f"WINE-DEMO-{os.urandom(2).hex().upper()}"
    print(f"[demo] wine_id = {wid}")
    print("[demo] issue on chainmaker")
    cm.issue(wid, "Moutai", "Kweichow", 2024, "Guizhou", 100,
             "factory-A", 800000)
    print("[demo] bridge chainmaker -> fabric")
    receipt = bridge.bridge(wid, "chainmaker", "factory-B")
    print(f"[demo] steps = {[s.name for s in receipt.steps]}")
    print(f"[demo] passed = {receipt.passed()}")
    cm.close()


# ---------- entry point ----------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cmfabric",
        description="Cross-chain middleware CLI for ChainMaker + Hyperledger Fabric",
    )
    p.add_argument("--version", action="version", version=f"cmfabric {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("issue", help="issue a wine certificate")
    sp.add_argument("wine_id")
    sp.add_argument("name")
    sp.add_argument("producer")
    sp.add_argument("vintage")
    sp.add_argument("region")
    sp.add_argument("bottles")
    sp.add_argument("issuer")
    sp.add_argument("valuation")
    sp.add_argument("--chain", choices=["chainmaker", "fabric"], default="chainmaker")
    sp.set_defaults(func=cmd_issue)

    sp = sub.add_parser("query", help="query a wine certificate on both chains")
    sp.add_argument("wine_id")
    sp.set_defaults(func=cmd_query)

    sp = sub.add_parser("bridge", help="bridge a wine certificate cross-chain")
    sp.add_argument("wine_id")
    sp.add_argument("src_chain", choices=["chainmaker", "fabric"])
    sp.add_argument("new_owner")
    sp.set_defaults(func=cmd_bridge)

    sp = sub.add_parser("verify", help="verify a wine certificate on both chains")
    sp.add_argument("wine_id")
    sp.set_defaults(func=cmd_verify)

    sp = sub.add_parser("info", help="print chain info")
    sp.set_defaults(func=cmd_info)

    sp = sub.add_parser("committee", help="configure cross-chain committee")
    sp.add_argument("--members",
                    help="comma-separated committee member names")
    sp.add_argument("--threshold", type=int)
    sp.set_defaults(func=cmd_committee)

    sp = sub.add_parser("relayer", help="run the cross-chain relayer daemon")
    sp.add_argument("action", choices=["start", "stop", "status"])
    sp.add_argument("--interval", type=float, default=2.0)
    sp.set_defaults(func=cmd_relayer)

    sp = sub.add_parser("demo", help="run a self-contained demo")
    sp.set_defaults(func=cmd_demo)

    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        args.func(args)
        return 0
    except Exception as e:
        print(f"ERROR: {type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
