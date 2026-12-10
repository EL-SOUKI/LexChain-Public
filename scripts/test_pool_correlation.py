"""Regressões de atribuição de deltas a pools com dados RPC sintéticos."""

import unittest

from signature_analysis import ProbeError, correlate
from test_mission_00 import MINT, POOL, trade, transaction

OTHER_POOL, PDA, USER_IN, USER_OUT = ("A" * 32, "B" * 32, "C" * 32, "D" * 32)


def transfer(source, destination, amount, depth):
    return {"program": "spl-token", "stackHeight": depth,
            "parsed": {"type": "transfer", "info": {
                "source": source, "destination": destination, "amount": amount}}}


class PoolCorrelationTest(unittest.TestCase):
    def setUp(self):
        self.tx = transaction()
        self.meta = self.tx["meta"]
        self.message = self.tx["transaction"]["message"]
        self.keys = self.message["accountKeys"]

    def correlate(self, pool=POOL):
        return correlate(self.tx, trade(), pool, MINT, 6)

    def use_pda_vaults(self):
        for side in ("preTokenBalances", "postTokenBalances"):
            for row in self.meta[side]:
                row["owner"] = PDA
        vault_in, vault_out = (row["pubkey"] for row in self.keys[1:3])
        self.keys.extend({"pubkey": key} for key in (OTHER_POOL, USER_IN, USER_OUT))
        self.message["instructions"] = [{"accounts": [POOL, OTHER_POOL]}]
        return vault_in, vault_out

    def test_unrelated_pool_cannot_borrow_global_deltas(self):
        self.keys.append({"pubkey": OTHER_POOL})
        with self.assertRaisesRegex(ProbeError, "vínculo"):
            self.correlate(OTHER_POOL)

    def test_owner_change_blocks_reuse_of_vault_index(self):
        self.meta["preTokenBalances"][0]["owner"] = PDA
        with self.assertRaisesRegex(ProbeError, "proprietário"):
            self.correlate()

    def test_router_cpi_binds_both_pda_vaults_to_same_pool_frame(self):
        vault_in, vault_out = self.use_pda_vaults()
        self.meta["innerInstructions"] = [{"index": 0, "instructions": [
            {"stackHeight": 2, "accounts": [POOL, vault_in, vault_out, USER_IN, USER_OUT]},
            transfer(USER_IN, vault_in, "2", 3),
            transfer(vault_out, USER_OUT, "1", 3),
            {"stackHeight": 2, "accounts": [OTHER_POOL, vault_in, vault_out]},
        ]}]
        self.assertEqual([row["indices_correspondentes"] for row in self.correlate()], [[1], [2]])
        with self.assertRaises(ProbeError):
            self.correlate(OTHER_POOL)

    def test_deltas_from_distinct_cpi_frames_cannot_form_one_swap(self):
        vault_in, vault_out = self.use_pda_vaults()
        self.meta["innerInstructions"] = [{"index": 0, "instructions": [
            {"stackHeight": 2, "accounts": [POOL, vault_in, vault_out, USER_IN, USER_OUT]},
            transfer(USER_IN, vault_in, "2", 3),
            {"stackHeight": 2, "accounts": [POOL, vault_in, vault_out, USER_IN, USER_OUT]},
            transfer(vault_out, USER_OUT, "1", 3),
        ]}]
        with self.assertRaisesRegex(ProbeError, "vínculo"):
            self.correlate()
