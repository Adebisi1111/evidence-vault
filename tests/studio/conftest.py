"""
Studio test conftest.

The local Studio consensus service enforces a gas FLOOR on rollup
transactions (calldata gas per byte + intrinsic + bootloader + receipt
fees). For a ~23KB contract deploy, eth_estimateGas returns ~500k which
is below that floor, and the node rejects with
`GasFloorMoreThanGasLimit`. Bump the EVM gas limit for consensus-bound
transactions so deploys and writes clear the floor.
"""
import os
import sys
from pathlib import Path

# MUST run first: patch gltest config before any gltest import
import gltest_cli.config.general as _gen_mod
from gltest_cli.config.types import GeneralConfig, UserConfig, PathConfig, NetworkConfigData, PluginConfig

uc = UserConfig(
    networks={'localnet': NetworkConfigData(
        from_account=os.environ.get("EVIDENCE_VAULT_TEST_KEY", ""),
        url='http://localhost:4000/api',
        chain_type='localnet'
    )},
    paths=PathConfig(contracts=os.path.abspath('contracts'), artifacts=os.path.abspath('artifacts')),
    default_network='localnet'
)
_gen_mod._general_config = GeneralConfig(
    user_config=uc,
    plugin_config=PluginConfig(
        contracts_dir=Path(os.path.abspath('contracts')),
        artifacts_dir=Path(os.path.abspath('artifacts'))
    )
)

# Now safe to import gltest
import pytest
import genlayer_py.contracts.actions as _actions
from gltest.accounts import create_account

_MIN_GAS = 50_000_000

_orig_prepare = _actions._prepare_transaction


def _prepare_with_floor(self, sender, recipient, data, value=0):
    tx = _orig_prepare(self, sender, recipient, data, value)
    try:
        gas = int(tx["gas"], 16) if isinstance(tx["gas"], str) else int(tx["gas"])
    except (TypeError, ValueError):
        gas = 0
    if gas < _MIN_GAS:
        tx["gas"] = hex(_MIN_GAS)
    return tx


_actions._prepare_transaction = _prepare_with_floor

# Provide default_account fixture for Studio tests
# Account key MUST be supplied via EVIDENCE_VAULT_TEST_KEY env var,
# OR via the "accounts" list in gltest.config.yaml.
# If neither is available, raise a clear error at import time.
_account_key = os.environ.get("EVIDENCE_VAULT_TEST_KEY")
if not _account_key:
    try:
        import yaml
        cfg_path = os.path.join(os.path.dirname(__file__), "..", "gltest.config.yaml")
        if os.path.exists(cfg_path):
            with open(cfg_path) as _f:
                _cfg = yaml.safe_load(_f)
            _acct = _cfg.get("accounts", [None])[0] if _cfg else None
            if _acct:
                _account_key = _acct
    except Exception:
        pass
if not _account_key:
    raise RuntimeError(
        "No test account key found. Set EVIDENCE_VAULT_TEST_KEY env var, "
        "or add an 'accounts' entry to gltest.config.yaml, "
        "before running Studio tests."
    )

_default_account = create_account(_account_key)


@pytest.fixture(scope="session")
def default_account():
    return _default_account