"""Shared pytest fixtures and helpers for Vyper MindBet contract tests."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Callable

import pytest
from eth_account import Account
from eth_account.messages import _hash_eip191_message, encode_typed_data
from web3 import Web3
from web3.contract import Contract
from web3.exceptions import (
    ContractCustomError,
    ContractLogicError,
    ContractPanicError,
    Web3RPCError,
)

TESTS_DIR = Path(__file__).resolve().parent
VYPER_ROOT = TESTS_DIR.parent
BUILD_DIR = VYPER_ROOT / "contracts" / "build"

# Deterministic private keys for Anvil's default 10 unlocked accounts
# (mnemonic: "test test test test test test test test test test test junk").
ANVIL_KEYS: list[str] = [
    "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80",
    "0x59c6995e998f97a5a0044966f0945389dc9e86dae88c7a8412f4603b6b78690d",
    "0x5de4111afa1a4b94908f83103eb1f1706367c2e68ca870fc3fb9a804cdab365a",
    "0x7c852118294e51e653712a81e05800f419141751be58f605c371e15141b007a6",
    "0x47e179ec197488593b187f80a00eb0da91f1b9d0b13f8733639f19c30a34926a",
    "0x8b3a350cf5c34c9194ca85829a2df0ec3153be0318b5e2d3348e872092edffba",
    "0x92db14e403b83dfe3df233f83dfa3a0d7096f21ca9b0d6d6b8d88b2b4ec1564e",
    "0x4bbbf85ce3377467afe5d46f804f221813b2bb87f24d81f60f1fcdbf7cbf4356",
    "0xdbda1821b80551c9d65939329250298aa3472ba22feea921c0cf5d620ea67b97",
    "0x2a871d0798f97d79848a013d4936a73bf4cc922c825d33c1cf7073dff6d409c6",
]

ORDER_TYPES: dict[str, list[dict[str, str]]] = {
    "Order": [
        {"name": "maker", "type": "address"},
        {"name": "marketId", "type": "bytes32"},
        {"name": "tokenId", "type": "uint256"},
        {"name": "isBuy", "type": "bool"},
        {"name": "makerAmount", "type": "uint256"},
        {"name": "takerAmount", "type": "uint256"},
        {"name": "salt", "type": "uint256"},
        {"name": "expiry", "type": "uint256"},
    ]
}

REVERT_EXCEPTIONS = (
    ContractLogicError,
    ContractCustomError,
    ContractPanicError,
    Web3RPCError,
    ValueError,
)


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        return int(sock.getsockname()[1])


def _find_anvil_binary() -> str:
    found = shutil.which("anvil")
    if found:
        return found
    candidate = Path.home() / ".foundry" / "bin" / "anvil"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    raise RuntimeError(
        "Could not locate `anvil` binary in PATH or $HOME/.foundry/bin/anvil. "
        "Install Foundry or set VYPER_TEST_ANVIL_URL to a running RPC endpoint."
    )


def _wait_for_rpc(url: str, proc: subprocess.Popen[bytes] | None = None, timeout: float = 15.0) -> None:
    provider = Web3.HTTPProvider(url, request_kwargs={"timeout": 2})
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            stderr = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
            raise RuntimeError(f"anvil exited early with code {proc.returncode}: {stderr}")
        try:
            resp = provider.make_request("eth_chainId", [])
            if isinstance(resp, dict) and resp.get("result"):
                return
        except Exception as exc:  # pragma: no cover - polling loop
            last_err = exc
        time.sleep(0.05)
    raise RuntimeError(f"Timed out waiting for Anvil RPC at {url}: {last_err}")


def load_artifact(name: str) -> dict[str, Any]:
    """Load a compiled Vyper artifact JSON from contracts/build/{name}.json."""
    filename = name if name.endswith(".json") else f"{name}.json"
    path = BUILD_DIR / filename
    if not path.is_file():
        raise FileNotFoundError(f"Compiled Vyper artifact not found: {path}")
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def deploy_contract(w3: Web3, name: str, *args: Any, sender: str | None = None) -> Contract:
    """Deploy a compiled Vyper contract and return a bound Web3 Contract instance."""
    artifact = load_artifact(name)
    from_addr = sender or w3.eth.default_account or w3.eth.accounts[0]
    factory = w3.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"])
    tx_hash = factory.constructor(*args).transact({"from": from_addr})
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    if receipt["status"] != 1 or not receipt.get("contractAddress"):
        raise RuntimeError(f"Deployment of {name} failed: receipt={receipt}")
    return w3.eth.contract(address=receipt["contractAddress"], abi=artifact["abi"])


def send_tx(w3: Web3, fn_call: Any, sender: str | None = None) -> dict[str, Any]:
    """Transact a Web3 contract function call and wait for its mined receipt."""
    from_addr = sender or w3.eth.default_account or w3.eth.accounts[0]
    tx_hash = fn_call.transact({"from": from_addr})
    receipt = w3.eth.wait_for_transaction_receipt(tx_hash)
    if receipt["status"] != 1:
        raise ContractLogicError(f"Transaction reverted: {tx_hash.hex()}")
    return dict(receipt)


def warp_to(w3: Web3, timestamp: int) -> int:
    """Set the next block timestamp to `timestamp` and mine a block."""
    resp = w3.provider.make_request("evm_setNextBlockTimestamp", [int(timestamp)])
    if "error" in resp:
        raise RuntimeError(f"evm_setNextBlockTimestamp failed: {resp['error']}")
    w3.provider.make_request("evm_mine", [])
    return int(w3.eth.get_block("latest")["timestamp"])


def increase_time(w3: Web3, seconds: int) -> int:
    """Advance EVM time by `seconds` and mine a block."""
    resp = w3.provider.make_request("evm_increaseTime", [int(seconds)])
    if "error" in resp:
        raise RuntimeError(f"evm_increaseTime failed: {resp['error']}")
    w3.provider.make_request("evm_mine", [])
    return int(w3.eth.get_block("latest")["timestamp"])


def _normalize_order_for_eip712(order_dict: dict[str, Any]) -> dict[str, Any]:
    market_id = order_dict["marketId"]
    if isinstance(market_id, str):
        market_id_bytes = bytes.fromhex(market_id.removeprefix("0x"))
    else:
        market_id_bytes = bytes(market_id)
    return {
        "maker": Web3.to_checksum_address(order_dict["maker"]),
        "marketId": market_id_bytes,
        "tokenId": int(order_dict["tokenId"]),
        "isBuy": bool(order_dict["isBuy"]),
        "makerAmount": int(order_dict["makerAmount"]),
        "takerAmount": int(order_dict["takerAmount"]),
        "salt": int(order_dict["salt"]),
        "expiry": int(order_dict["expiry"]),
    }


def _eip712_domain(exchange_address: str, chain_id: int = 31337) -> dict[str, Any]:
    return {
        "name": "MindBet Binary CLOB",
        "version": "1",
        "chainId": int(chain_id),
        "verifyingContract": Web3.to_checksum_address(exchange_address),
    }


def hash_order_offchain(
    order_dict: dict[str, Any],
    exchange_address: str,
    chain_id: int = 31337,
) -> bytes:
    """Compute the 32-byte EIP-712 digest for a BinaryCLOBExchange Order."""
    signable = encode_typed_data(
        domain_data=_eip712_domain(exchange_address, chain_id),
        message_types=ORDER_TYPES,
        message_data=_normalize_order_for_eip712(order_dict),
    )
    return bytes(_hash_eip191_message(signable))


def sign_order(
    order_dict: dict[str, Any],
    exchange_address: str,
    private_key: str,
    chain_id: int = 31337,
) -> bytes:
    """Sign a BinaryCLOBExchange Order using EIP-712 (MindBet Binary CLOB v1)."""
    signed = Account.sign_typed_data(
        private_key,
        domain_data=_eip712_domain(exchange_address, chain_id),
        message_types=ORDER_TYPES,
        message_data=_normalize_order_for_eip712(order_dict),
    )
    return bytes(signed.signature)


class _ExpectRevertContext(AbstractContextManager):
    def __init__(self, match: str | None = None) -> None:
        self.match = match
        self.exception: Exception | None = None

    def __enter__(self) -> _ExpectRevertContext:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        if exc_type is None:
            pytest.fail(
                f"Expected EVM revert{f' matching {self.match!r}' if self.match else ''}, "
                "but call succeeded."
            )
        if not issubclass(exc_type, REVERT_EXCEPTIONS):
            return False
        self.exception = exc_val
        if self.match and self.match not in str(exc_val):
            pytest.fail(
                f"Expected revert message containing {self.match!r}, got: {exc_val!r}"
            )
        return True


def expect_revert(
    fn: Callable[[], Any] | str | None = None,
    *,
    match: str | None = None,
) -> Any:
    """Assert that a contract call or transaction reverts.

    Supports both:
      - Context manager: `with expect_revert("InvalidOrder"): ...` or `with expect_revert(): ...`
      - Direct callable: `expect_revert(lambda: contract.functions.foo().transact())`
        or `expect_revert(fn, match="InvalidOrder")`
    """
    if isinstance(fn, str):
        return _ExpectRevertContext(match=fn)
    if fn is None:
        return _ExpectRevertContext(match=match)

    with _ExpectRevertContext(match=match) as ctx:
        fn()
    return ctx.exception


@pytest.fixture(scope="session")
def anvil_url() -> str:
    """Provide an Anvil RPC URL, spawning a local instance unless VYPER_TEST_ANVIL_URL is set."""
    env_url = os.environ.get("VYPER_TEST_ANVIL_URL", "").strip()
    if env_url:
        _wait_for_rpc(env_url)
        yield env_url
        return

    anvil_bin = _find_anvil_binary()
    port = _find_free_port()
    url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [anvil_bin, "--chain-id", "31337", "--port", str(port), "--silent"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for_rpc(url, proc=proc)
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


@pytest.fixture(scope="function")
def w3(anvil_url: str) -> Web3:
    """Function-scoped Web3 client isolated with evm_snapshot / evm_revert."""
    client = Web3(Web3.HTTPProvider(anvil_url))
    assert client.is_connected(), f"Failed to connect to Anvil at {anvil_url}"
    client.eth.default_account = client.eth.accounts[0]

    snap_resp = client.provider.make_request("evm_snapshot", [])
    snap_id = snap_resp["result"]
    try:
        yield client
    finally:
        client.provider.make_request("evm_revert", [snap_id])


@pytest.fixture(scope="function")
def accounts(w3: Web3) -> list[str]:
    """Unlocked Anvil account addresses corresponding to ANVIL_KEYS."""
    return list(w3.eth.accounts)
