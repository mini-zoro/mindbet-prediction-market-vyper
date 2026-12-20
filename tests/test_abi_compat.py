"""Offline ABI compatibility tests between compiled Vyper artifacts and Go API / frontend.

These tests run completely offline without starting Anvil.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from eth_utils import keccak

from conftest import BUILD_DIR, load_artifact


EXPECTED_ORDERS_MATCHED_TOPIC = (
    "0x1abe3c2b3a2df972919644a788897501ff27d52a7028d99984bcdf835825b8c0"
)

# Exact ABI JSON fragments embedded in the Go API (`api/internal/chain/*.go`).
RELAYER_EXCHANGE_ABI = json.loads(
    """[
      {"type":"function","name":"cancelled","inputs":[{"name":"","type":"bytes32"}],"outputs":[{"name":"","type":"bool"}],"stateMutability":"view"},
      {"type":"function","name":"matchOrders","inputs":[
        {"name":"buy","type":"tuple","components":[
          {"name":"maker","type":"address"},{"name":"marketId","type":"bytes32"},
          {"name":"tokenId","type":"uint256"},{"name":"isBuy","type":"bool"},
          {"name":"makerAmount","type":"uint256"},{"name":"takerAmount","type":"uint256"},
          {"name":"salt","type":"uint256"},{"name":"expiry","type":"uint256"}
        ]},
        {"name":"buySignature","type":"bytes"},
        {"name":"sell","type":"tuple","components":[
          {"name":"maker","type":"address"},{"name":"marketId","type":"bytes32"},
          {"name":"tokenId","type":"uint256"},{"name":"isBuy","type":"bool"},
          {"name":"makerAmount","type":"uint256"},{"name":"takerAmount","type":"uint256"},
          {"name":"salt","type":"uint256"},{"name":"expiry","type":"uint256"}
        ]},
        {"name":"sellSignature","type":"bytes"},
        {"name":"tokenAmount","type":"uint256"},
        {"name":"takerIsBuy","type":"bool"}
      ],"outputs":[{"name":"collateralAmount","type":"uint256"}],"stateMutability":"nonpayable"},
      {"type":"function","name":"matchOrdersAtPrice","inputs":[
        {"name":"buy","type":"tuple","components":[
          {"name":"maker","type":"address"},{"name":"marketId","type":"bytes32"},
          {"name":"tokenId","type":"uint256"},{"name":"isBuy","type":"bool"},
          {"name":"makerAmount","type":"uint256"},{"name":"takerAmount","type":"uint256"},
          {"name":"salt","type":"uint256"},{"name":"expiry","type":"uint256"}
        ]},
        {"name":"buySignature","type":"bytes"},
        {"name":"sell","type":"tuple","components":[
          {"name":"maker","type":"address"},{"name":"marketId","type":"bytes32"},
          {"name":"tokenId","type":"uint256"},{"name":"isBuy","type":"bool"},
          {"name":"makerAmount","type":"uint256"},{"name":"takerAmount","type":"uint256"},
          {"name":"salt","type":"uint256"},{"name":"expiry","type":"uint256"}
        ]},
        {"name":"sellSignature","type":"bytes"},
        {"name":"tokenAmount","type":"uint256"},
        {"name":"collateralAmount","type":"uint256"},
        {"name":"takerIsBuy","type":"bool"}
      ],"outputs":[{"name":"","type":"uint256"}],"stateMutability":"nonpayable"},
      {"type":"function","name":"settlementVersion","inputs":[],"outputs":[{"name":"","type":"uint256"}],"stateMutability":"pure"},
      {"type":"event","name":"OrdersMatched","anonymous":false,"inputs":[
        {"name":"buyHash","type":"bytes32","indexed":true},
        {"name":"sellHash","type":"bytes32","indexed":true},
        {"name":"marketId","type":"bytes32","indexed":true},
        {"name":"tokenId","type":"uint256","indexed":false},
        {"name":"tokenAmount","type":"uint256","indexed":false},
        {"name":"collateralAmount","type":"uint256","indexed":false},
        {"name":"buyer","type":"address","indexed":false},
        {"name":"seller","type":"address","indexed":false}
      ]},
      {"type":"event","name":"FeeCharged","anonymous":false,"inputs":[
        {"name":"buyHash","type":"bytes32","indexed":true},
        {"name":"sellHash","type":"bytes32","indexed":true},
        {"name":"marketId","type":"bytes32","indexed":true},
        {"name":"taker","type":"address","indexed":false},
        {"name":"takerIsBuy","type":"bool","indexed":false},
        {"name":"feeAmount","type":"uint256","indexed":false},
        {"name":"feeTokenId","type":"uint256","indexed":false},
        {"name":"feeCollector","type":"address","indexed":false}
      ]}
    ]"""
)

MARKET_TUPLE_COMPONENTS = [
    {"name": "id", "type": "bytes32"},
    {"name": "asset", "type": "bytes32"},
    {"name": "duration", "type": "uint32"},
    {"name": "twapWindow", "type": "uint32"},
    {"name": "oracleType", "type": "uint8"},
    {"name": "oracleConfig", "type": "uint32"},
    {"name": "startAt", "type": "uint64"},
    {"name": "closeAt", "type": "uint64"},
    {"name": "cutoffAt", "type": "uint64"},
    {"name": "oracle", "type": "address"},
    {"name": "questionId", "type": "bytes32"},
    {"name": "conditionId", "type": "bytes32"},
    {"name": "yesPositionId", "type": "uint256"},
    {"name": "noPositionId", "type": "uint256"},
    {"name": "openingPriceE18", "type": "uint256"},
    {"name": "closingPriceE18", "type": "uint256"},
    {"name": "openingObservedAt", "type": "uint64"},
    {"name": "openingRoundId", "type": "uint80"},
    {"name": "closingObservedAt", "type": "uint64"},
    {"name": "closingRoundId", "type": "uint80"},
    {"name": "yesPayout", "type": "uint16"},
    {"name": "status", "type": "uint8"},
]

FACTORY_RUNTIME_ABI = [
    {
        "type": "function",
        "name": "admin",
        "inputs": [],
        "outputs": [{"name": "", "type": "address"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "createMarket",
        "inputs": [
            {"name": "marketId", "type": "bytes32"},
            {"name": "asset", "type": "bytes32"},
            {"name": "duration", "type": "uint32"},
            {"name": "oracleType", "type": "uint8"},
            {"name": "oracleConfig", "type": "uint32"},
            {"name": "startAt", "type": "uint64"},
            {"name": "closeAt", "type": "uint64"},
            {"name": "oracle", "type": "address"},
            {"name": "questionId", "type": "bytes32"},
        ],
        "outputs": [
            {"name": "market", "type": "tuple", "components": MARKET_TUPLE_COMPONENTS}
        ],
        "stateMutability": "nonpayable",
    },
    {
        "type": "function",
        "name": "getMarket",
        "inputs": [{"name": "marketId", "type": "bytes32"}],
        "outputs": [
            {"name": "", "type": "tuple", "components": MARKET_TUPLE_COMPONENTS}
        ],
        "stateMutability": "view",
    },
]

FACTORY_EVENTS_ABI = [
    {
        "type": "event",
        "name": "MarketCreated",
        "anonymous": False,
        "inputs": [
            {"name": "marketId", "type": "bytes32", "indexed": True},
            {"name": "asset", "type": "bytes32", "indexed": True},
            {"name": "duration", "type": "uint32", "indexed": False},
            {"name": "oracleType", "type": "uint8", "indexed": False},
            {"name": "oracleConfig", "type": "uint32", "indexed": False},
            {"name": "startAt", "type": "uint64", "indexed": False},
            {"name": "closeAt", "type": "uint64", "indexed": False},
            {"name": "oracle", "type": "address", "indexed": False},
            {"name": "conditionId", "type": "bytes32", "indexed": False},
            {"name": "yesPositionId", "type": "uint256", "indexed": False},
            {"name": "noPositionId", "type": "uint256", "indexed": False},
        ],
    }
]

CONTROLLER_RUNTIME_ABI = [
    {
        "type": "function",
        "name": "open",
        "inputs": [{"name": "marketId", "type": "bytes32"}],
        "outputs": [],
        "stateMutability": "nonpayable",
    },
    {
        "type": "function",
        "name": "settle",
        "inputs": [{"name": "marketId", "type": "bytes32"}],
        "outputs": [],
        "stateMutability": "nonpayable",
    },
]

ORACLE_RUNTIME_ABI = [
    {
        "type": "function",
        "name": "readPrice",
        "inputs": [
            {"name": "boundary", "type": "uint64"},
            {"name": "sourceConfig", "type": "uint32"},
        ],
        "outputs": [
            {
                "name": "",
                "type": "tuple",
                "components": [
                    {"name": "priceE18", "type": "uint256"},
                    {"name": "observedAt", "type": "uint64"},
                    {"name": "roundId", "type": "uint80"},
                ],
            }
        ],
        "stateMutability": "view",
    }
]

ERC20_RUNTIME_ABI = [
    {
        "type": "function",
        "name": "balanceOf",
        "inputs": [{"name": "account", "type": "address"}],
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "allowance",
        "inputs": [
            {"name": "owner", "type": "address"},
            {"name": "spender", "type": "address"},
        ],
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "view",
    },
]

CONDITIONAL_TOKENS_RUNTIME_ABI = [
    {
        "type": "function",
        "name": "balanceOf",
        "inputs": [
            {"name": "account", "type": "address"},
            {"name": "id", "type": "uint256"},
        ],
        "outputs": [{"name": "", "type": "uint256"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "isApprovedForAll",
        "inputs": [
            {"name": "account", "type": "address"},
            {"name": "operator", "type": "address"},
        ],
        "outputs": [{"name": "", "type": "bool"}],
        "stateMutability": "view",
    },
]

LOCAL_TWAP_FEED_ABI = [
    {
        "type": "function",
        "name": "latestRoundId",
        "inputs": [],
        "outputs": [{"name": "", "type": "uint80"}],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "latestRoundData",
        "inputs": [],
        "outputs": [
            {"name": "", "type": "uint80"},
            {"name": "", "type": "int256"},
            {"name": "", "type": "uint256"},
            {"name": "", "type": "uint256"},
            {"name": "", "type": "uint80"},
        ],
        "stateMutability": "view",
    },
    {
        "type": "function",
        "name": "publish",
        "inputs": [
            {"name": "answer", "type": "int256"},
            {"name": "sourceUpdatedAt", "type": "uint64"},
        ],
        "outputs": [],
        "stateMutability": "nonpayable",
    },
]

ADMIN_EXCHANGE_ABI = [
    {
        "type": "function",
        "name": "feeCollector",
        "inputs": [],
        "outputs": [{"name": "", "type": "address"}],
        "stateMutability": "view",
    }
]

ADMIN_CTF_ABI = [
    {
        "type": "function",
        "name": "redeemPositions",
        "inputs": [
            {"name": "collateralToken", "type": "address"},
            {"name": "parentCollectionId", "type": "bytes32"},
            {"name": "conditionId", "type": "bytes32"},
            {"name": "indexSets", "type": "uint256[]"},
        ],
        "outputs": [],
        "stateMutability": "nonpayable",
    }
]


def _canonical_type(param: dict[str, Any]) -> str:
    typ = param["type"]
    if typ.startswith("tuple"):
        suffix = typ[len("tuple") :]
        inner = ",".join(_canonical_type(c) for c in param["components"])
        return f"({inner}){suffix}"
    return typ


def _signature(entry: dict[str, Any]) -> str:
    args = ",".join(_canonical_type(p) for p in entry.get("inputs", []))
    return f"{entry['name']}({args})"


def _selector(sig: str) -> str:
    return "0x" + keccak(text=sig)[:4].hex()


def _topic(sig: str) -> str:
    return "0x" + keccak(text=sig).hex()


def _normalize_selector(raw: str) -> str:
    return f"0x{int(raw, 16):08x}"


def _assert_mutability_compatible(actual: str, expected: str, label: str) -> None:
    if expected == "view":
        assert actual in ("view", "pure"), f"{label}: expected view/pure, got {actual}"
    else:
        assert actual == expected, f"{label}: expected {expected}, got {actual}"


def _assert_abi_subset_compatible(
    artifact: dict[str, Any],
    expected_entries: list[dict[str, Any]],
) -> None:
    abi = artifact["abi"]
    method_ids = {
        sig: _normalize_selector(sel)
        for sig, sel in artifact["method_identifiers"].items()
    }

    functions_by_sig = {
        _signature(e): e for e in abi if e.get("type") == "function"
    }
    events_by_sig = {
        _signature(e): e for e in abi if e.get("type") == "event"
    }

    for exp in expected_entries:
        sig = _signature(exp)
        if exp["type"] == "function":
            assert sig in functions_by_sig, (
                f"Missing function {sig} in {artifact['contractName']}. "
                f"Available: {sorted(functions_by_sig)}"
            )
            actual = functions_by_sig[sig]

            # Selector consistency with compiled method_identifiers.
            expected_sel = _selector(sig)
            assert sig in method_ids, f"Missing {sig} in method_identifiers"
            assert method_ids[sig] == expected_sel, (
                f"Selector mismatch for {sig}: {method_ids[sig]} != {expected_sel}"
            )

            # Output canonical types must match 1:1.
            actual_outputs = [_canonical_type(p) for p in actual.get("outputs", [])]
            expected_outputs = [_canonical_type(p) for p in exp.get("outputs", [])]
            assert actual_outputs == expected_outputs, (
                f"Output mismatch for {sig}: {actual_outputs} != {expected_outputs}"
            )

            # For tuple outputs, verify component field names too (go-ethereum abi.ConvertType).
            for a_out, e_out in zip(actual.get("outputs", []), exp.get("outputs", [])):
                if e_out["type"].startswith("tuple"):
                    a_names = [c["name"] for c in a_out["components"]]
                    e_names = [c["name"] for c in e_out["components"]]
                    assert a_names == e_names, (
                        f"Tuple output field names mismatch for {sig}: {a_names} != {e_names}"
                    )

            _assert_mutability_compatible(
                actual["stateMutability"], exp["stateMutability"], sig
            )

        elif exp["type"] == "event":
            assert sig in events_by_sig, (
                f"Missing event {sig} in {artifact['contractName']}. "
                f"Available: {sorted(events_by_sig)}"
            )
            actual = events_by_sig[sig]
            assert bool(actual.get("anonymous", False)) == bool(exp.get("anonymous", False))
            assert _topic(_signature(actual)) == _topic(sig)

            actual_inputs = actual["inputs"]
            expected_inputs = exp["inputs"]
            assert len(actual_inputs) == len(expected_inputs)
            for a_in, e_in in zip(actual_inputs, expected_inputs):
                assert _canonical_type(a_in) == _canonical_type(e_in), (
                    f"Event {sig} param type mismatch: {a_in} != {e_in}"
                )
                assert bool(a_in.get("indexed", False)) == bool(e_in.get("indexed", False)), (
                    f"Event {sig} indexed flag mismatch on {e_in['name']}: "
                    f"actual={a_in.get('indexed')} expected={e_in.get('indexed')}"
                )


def test_all_compiled_artifacts_present_and_well_formed() -> None:
    expected_contracts = [
        "BinaryCLOBExchange",
        "ChainlinkHistoricalPriceOracle",
        "ConditionalTokens",
        "LocalTwapAggregatorV3",
        "MarketController",
        "MarketFactory",
        "MockERC20",
        "UniswapV3TwapOracle",
    ]
    assert BUILD_DIR.is_dir(), f"Build directory missing: {BUILD_DIR}"
    for name in expected_contracts:
        artifact = load_artifact(name)
        assert isinstance(artifact["abi"], list) and len(artifact["abi"]) > 0
        assert artifact["bytecode"].startswith("0x") and len(artifact["bytecode"]) > 4
        assert (
            artifact["bytecode_runtime"].startswith("0x")
            and len(artifact["bytecode_runtime"]) > 4
        )
        assert isinstance(artifact["method_identifiers"], dict) and len(
            artifact["method_identifiers"]
        ) > 0


def test_relayer_go_exchange_abi_compat() -> None:
    exchange = load_artifact("BinaryCLOBExchange")
    _assert_abi_subset_compatible(exchange, RELAYER_EXCHANGE_ABI)


def test_market_runtime_go_abi_compat() -> None:
    _assert_abi_subset_compatible(load_artifact("MarketFactory"), FACTORY_RUNTIME_ABI)
    _assert_abi_subset_compatible(load_artifact("MarketController"), CONTROLLER_RUNTIME_ABI)
    _assert_abi_subset_compatible(load_artifact("MockERC20"), ERC20_RUNTIME_ABI)
    _assert_abi_subset_compatible(
        load_artifact("ConditionalTokens"), CONDITIONAL_TOKENS_RUNTIME_ABI
    )
    for oracle_name in (
        "ChainlinkHistoricalPriceOracle",
        "UniswapV3TwapOracle",
        "MockHistoricalOracle",
    ):
        _assert_abi_subset_compatible(load_artifact(oracle_name), ORACLE_RUNTIME_ABI)


def test_indexer_go_event_topics_and_indexed_layout() -> None:
    # MarketCreated
    factory = load_artifact("MarketFactory")
    _assert_abi_subset_compatible(factory, FACTORY_EVENTS_ABI)
    mc_event = next(
        e for e in factory["abi"] if e.get("type") == "event" and e["name"] == "MarketCreated"
    )
    mc_indexed = [p["name"] for p in mc_event["inputs"] if p["indexed"]]
    mc_non_indexed = [p["name"] for p in mc_event["inputs"] if not p["indexed"]]
    assert mc_indexed == ["marketId", "asset"]
    assert len(mc_non_indexed) == 9
    assert _topic(_signature(mc_event)) == _topic(
        "MarketCreated(bytes32,bytes32,uint32,uint8,uint32,uint64,uint64,address,bytes32,uint256,uint256)"
    )

    # OrdersMatched exact topic pinned by indexer.go
    exchange = load_artifact("BinaryCLOBExchange")
    om_event = next(
        e for e in exchange["abi"] if e.get("type") == "event" and e["name"] == "OrdersMatched"
    )
    om_topic = _topic(_signature(om_event))
    assert om_topic == EXPECTED_ORDERS_MATCHED_TOPIC
    assert [p["name"] for p in om_event["inputs"] if p["indexed"]] == [
        "buyHash",
        "sellHash",
        "marketId",
    ]
    assert [p["name"] for p in om_event["inputs"] if not p["indexed"]] == [
        "tokenId",
        "tokenAmount",
        "collateralAmount",
        "buyer",
        "seller",
    ]

    # FeeCharged topic & layout
    fc_event = next(
        e for e in exchange["abi"] if e.get("type") == "event" and e["name"] == "FeeCharged"
    )
    fc_topic = _topic(_signature(fc_event))
    assert fc_topic == _topic(
        "FeeCharged(bytes32,bytes32,bytes32,address,bool,uint256,uint256,address)"
    )
    assert [p["name"] for p in fc_event["inputs"] if p["indexed"]] == [
        "buyHash",
        "sellHash",
        "marketId",
    ]
    assert [p["name"] for p in fc_event["inputs"] if not p["indexed"]] == [
        "taker",
        "takerIsBuy",
        "feeAmount",
        "feeTokenId",
        "feeCollector",
    ]


def test_local_twap_feed_go_abi_compat() -> None:
    feed = load_artifact("LocalTwapAggregatorV3")
    _assert_abi_subset_compatible(feed, LOCAL_TWAP_FEED_ABI)


def test_admin_go_abi_compat() -> None:
    _assert_abi_subset_compatible(load_artifact("BinaryCLOBExchange"), ADMIN_EXCHANGE_ABI)
    _assert_abi_subset_compatible(load_artifact("ConditionalTokens"), ADMIN_CTF_ABI)
    _assert_abi_subset_compatible(load_artifact("MockERC20"), [ERC20_RUNTIME_ABI[0]])
    _assert_abi_subset_compatible(
        load_artifact("ConditionalTokens"), [CONDITIONAL_TOKENS_RUNTIME_ABI[0]]
    )


@pytest.mark.parametrize(
    ("contract_name", "signature", "expected_selector"),
    [
        ("MockERC20", "mint(address,uint256)", "0x40c10f19"),
        ("MockERC20", "approve(address,uint256)", "0x095ea7b3"),
        ("MockERC20", "allowance(address,address)", "0xdd62ed3e"),
        ("ConditionalTokens", "isApprovedForAll(address,address)", "0xe985e9c5"),
        ("ConditionalTokens", "setApprovalForAll(address,bool)", "0xa22cb465"),
        (
            "ConditionalTokens",
            "splitPosition(address,bytes32,bytes32,uint256[],uint256)",
            "0x72ce4275",
        ),
        (
            "ConditionalTokens",
            "mergePositions(address,bytes32,bytes32,uint256[],uint256)",
            "0x9e7212ad",
        ),
        (
            "ConditionalTokens",
            "redeemPositions(address,bytes32,bytes32,uint256[])",
            "0x01b7037c",
        ),
        (
            "BinaryCLOBExchange",
            "cancelOrder((address,bytes32,uint256,bool,uint256,uint256,uint256,uint256))",
            "0x77decc58",
        ),
    ],
)
def test_frontend_chain_wallet_hardcoded_selectors(
    contract_name: str,
    signature: str,
    expected_selector: str,
) -> None:
    artifact = load_artifact(contract_name)
    assert _selector(signature) == expected_selector

    # Confirm the selector exists in compiled method_identifiers and matches.
    normalized_ids = {
        sig: _normalize_selector(sel)
        for sig, sel in artifact["method_identifiers"].items()
    }
    assert signature in normalized_ids, (
        f"{signature} missing from {contract_name} method_identifiers"
    )
    assert normalized_ids[signature] == expected_selector

    # Confirm the ABI entry itself produces the exact selector.
    abi_sigs = {
        _signature(e): _selector(_signature(e))
        for e in artifact["abi"]
        if e.get("type") == "function"
    }
    assert abi_sigs.get(signature) == expected_selector
