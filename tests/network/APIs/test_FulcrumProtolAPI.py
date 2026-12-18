import socket
import threading
import time
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from bitcash.exceptions import TLSHandshakeError
from bitcash.network.APIs import FulcrumProtocolAPI as _fapi
from bitcash.network.APIs import SubscriptionHandle
from bitcash.network.APIs.FulcrumProtocolAPI import FulcrumProtocolAPI
from bitcash.network.meta import Unspent
from bitcash.network.services import NetworkAPI
from bitcash.network.transaction import Transaction, TxPart
from tests.samples import BITCOIN_CASHADDRESS_CATKN, PUBKEY_HASH

_SCRIPT = "76a914" + PUBKEY_HASH.hex() + "88ac"


def dummy_handshake(hostname: str, port: int, timeout: float):
    return "dummy_socket"


class DummySendPayload:
    def __init__(self, return_result):
        self.return_result = return_result

    def __call__(self, sock, message, payload):
        return self.return_result[message]


class TestFulcrumProtolAPI:
    @pytest.fixture(autouse=True)
    def setup(self, monkeypatch):
        monkeypatch.setattr(_fapi, "handshake", dummy_handshake)
        self.api = FulcrumProtocolAPI("dummy.com:50002")
        self.monkeypatch = monkeypatch

    def test_get_blockheight(self):
        return_result = {
            "height": 800_000,
            "hex": "abcdef",
        }
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload({"blockchain.headers.get_tip": return_result}),
        )
        blockheight = self.api.get_blockheight()
        assert blockheight == 800_000

    def test_get_balance(self):
        return_result = {"confirmed": 3000, "unconfirmed": 0}
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload({"blockchain.address.get_balance": return_result}),
        )
        balance = self.api.get_balance(BITCOIN_CASHADDRESS_CATKN)
        assert balance == 3000

        # zero return
        return_result = {"confirmed": 0, "unconfirmed": 0}
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload({"blockchain.address.get_balance": return_result}),
        )
        balance = self.api.get_balance(BITCOIN_CASHADDRESS_CATKN)
        assert balance == 0

    def test_get_transactions(self):
        return_result = [
            {
                "height": 5,
                "tx_hash": "ae3cdb099d52da7dd4b1e16762b5788fd151e69836a45aba53adcecb02fccb4a",
            },
            {
                "height": 4,
                "tx_hash": "d07ee04f7e5792ae848b778c8b802283aff77413865582ebba3f3c7c016e82a9",
            },
            {
                "height": 3,
                "tx_hash": "2cd47128e4af9ab1c3df0bce0305c2bbf5ad7fdecbba3c0b73766294bc88eaf8",
            },
            {
                "height": 2,
                "tx_hash": "616c8f5c64847645a9052d9aec822abf6fb526ec7b01cc918e392cdf24df8f89",
            },
            {
                "height": 1,
                "tx_hash": "2c39cebc1ea104243f87d78a522ec1d499d98ffc2f145c08d474889573300dd7",
            },
        ]
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload({"blockchain.address.get_history": return_result}),
        )
        transactions = self.api.get_transactions(BITCOIN_CASHADDRESS_CATKN)

        assert transactions == [
            "ae3cdb099d52da7dd4b1e16762b5788fd151e69836a45aba53adcecb02fccb4a",
            "d07ee04f7e5792ae848b778c8b802283aff77413865582ebba3f3c7c016e82a9",
            "2cd47128e4af9ab1c3df0bce0305c2bbf5ad7fdecbba3c0b73766294bc88eaf8",
            "616c8f5c64847645a9052d9aec822abf6fb526ec7b01cc918e392cdf24df8f89",
            "2c39cebc1ea104243f87d78a522ec1d499d98ffc2f145c08d474889573300dd7",
        ]

        # zero return
        return_result = []
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload({"blockchain.address.get_history": return_result}),
        )
        transactions = self.api.get_transactions(BITCOIN_CASHADDRESS_CATKN)

        assert transactions == []

    def test_get_transaction(self):
        # since the get_raw_tx sends the same tx at each vin, the vin at index 0 matches
        # vout at index 0 and same for vin at index 1.
        return_result = {
            "blockhash": "0000000000000000007c302f8790f32efb996a9d162408ce930e0e70ee3cbe8d",
            "blocktime": 1684161846,
            "confirmations": 52305,
            "hash": "446f83e975d2870de740917df1b5221aa4bc52c6e2540188f5897c4ce775b7f4",
            "hex": "0200000002cff9a2b2ba6fa0c0bb958ead6178256bd354c3f63030eecd51e34d604fd9738400000000644177033dfa31b3ab4ad8a147d0b7bd10da60e7fe1df51bf1767f5ba7273767d7ffad55feec5c201ea89c6c07a1c8368d8a378aae2f48ddd2076324769b2c23a1ac4121031aa8f87cde6c87de9bf1bdb9e575801a754d2a600be4d1fc89e36eae6db63bc600000000cf9a546cb9d6997c68c3c92a2daa658ef8e8778a30e92d7da0b963d0a213ef79010000006441b818b5c19459d64c4f16ac8fbaff844a6c0d05de8cf563173737d56908de56033a1e367f3c7cae8cf3240af06659bcde09d543bc064e208a31d576bbf074bb714121031aa8f87cde6c87de9bf1bdb9e575801a754d2a600be4d1fc89e36eae6db63bc60000000003e80300000000000044efcff9a2b2ba6fa0c0bb958ead6178256bd354c3f63030eecd51e34d604fd9738410ff0078a6982000000076a9148ee26d6c9f58369f94864dc3630cdeb17fae2f2d88ac0000000000000000706a0442434d52206b2000be5ce5527cd653c49cdba486e2fd0ec4214da2f71d7e56ad027b2139f448676973742e67697468756275736572636f6e74656e742e636f6d2f6d722d7a776574732f38346230303537383038616632306466333932383135666232376434613636312f72617745430000000000001976a9148ee26d6c9f58369f94864dc3630cdeb17fae2f2d88ac00000000",
            "locktime": 0,
            "size": 524,
            "time": 1684161846,
            "txid": "446f83e975d2870de740917df1b5221aa4bc52c6e2540188f5897c4ce775b7f4",
            "version": 2,
            "vin": [
                {
                    "scriptSig": {
                        "asm": "77033dfa31b3ab4ad8a147d0b7bd10da60e7fe1df51bf1767f5ba7273767d7ffad55feec5c201ea89c6c07a1c8368d8a378aae2f48ddd2076324769b2c23a1ac[ALL|FORKID] 031aa8f87cde6c87de9bf1bdb9e575801a754d2a600be4d1fc89e36eae6db63bc6",
                        "hex": "4177033dfa31b3ab4ad8a147d0b7bd10da60e7fe1df51bf1767f5ba7273767d7ffad55feec5c201ea89c6c07a1c8368d8a378aae2f48ddd2076324769b2c23a1ac4121031aa8f87cde6c87de9bf1bdb9e575801a754d2a600be4d1fc89e36eae6db63bc6",
                    },
                    "sequence": 0,
                    "txid": "446f83e975d2870de740917df1b5221aa4bc52c6e2540188f5897c4ce775b7f4",
                    "vout": 0,
                },
                {
                    "scriptSig": {
                        "asm": "b818b5c19459d64c4f16ac8fbaff844a6c0d05de8cf563173737d56908de56033a1e367f3c7cae8cf3240af06659bcde09d543bc064e208a31d576bbf074bb71[ALL|FORKID] 031aa8f87cde6c87de9bf1bdb9e575801a754d2a600be4d1fc89e36eae6db63bc6",
                        "hex": "41b818b5c19459d64c4f16ac8fbaff844a6c0d05de8cf563173737d56908de56033a1e367f3c7cae8cf3240af06659bcde09d543bc064e208a31d576bbf074bb714121031aa8f87cde6c87de9bf1bdb9e575801a754d2a600be4d1fc89e36eae6db63bc6",
                    },
                    "sequence": 0,
                    "txid": "446f83e975d2870de740917df1b5221aa4bc52c6e2540188f5897c4ce775b7f4",
                    "vout": 1,
                },
            ],
            "vout": [
                {
                    "n": 0,
                    "scriptPubKey": {
                        "addresses": [
                            "bitcoincash:qz8wymtvnavrd8u5sexuxccvm6chlt3095hczr7px4"
                        ],
                        "asm": "OP_DUP OP_HASH160 8ee26d6c9f58369f94864dc3630cdeb17fae2f2d OP_EQUALVERIFY OP_CHECKSIG",
                        "hex": "76a9148ee26d6c9f58369f94864dc3630cdeb17fae2f2d88ac",
                        "reqSigs": 1,
                        "type": "pubkeyhash",
                    },
                    "tokenData": {
                        "amount": "140000000000",
                        "category": "8473d94f604de351cdee3030f6c354d36b257861ad8e95bbc0a06fbab2a2f9cf",
                    },
                    "value": Decimal("0.00001"),
                },
                {
                    "n": 1,
                    "scriptPubKey": {
                        "asm": "OP_RETURN 1380795202 6b2000be5ce5527cd653c49cdba486e2fd0ec4214da2f71d7e56ad027b2139f4 676973742e67697468756275736572636f6e74656e742e636f6d2f6d722d7a776574732f38346230303537383038616632306466333932383135666232376434613636312f726177",
                        "hex": "6a0442434d52206b2000be5ce5527cd653c49cdba486e2fd0ec4214da2f71d7e56ad027b2139f448676973742e67697468756275736572636f6e74656e742e636f6d2f6d722d7a776574732f38346230303537383038616632306466333932383135666232376434613636312f726177",
                        "type": "nulldata",
                    },
                    "value": 0,
                },
            ],
        }
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload(
                {
                    "blockchain.transaction.get": return_result,
                    "blockchain.headers.get_tip": {"height": 845080},
                }
            ),
        )
        transaction = self.api.get_transaction(BITCOIN_CASHADDRESS_CATKN)
        tx = Transaction(
            "446f83e975d2870de740917df1b5221aa4bc52c6e2540188f5897c4ce775b7f4",
            792776,
            1000,
            1000,
            0,
        )
        tx.inputs = [
            TxPart(
                "bitcoincash:qz8wymtvnavrd8u5sexuxccvm6chlt3095hczr7px4",
                1000,
                category_id="8473d94f604de351cdee3030f6c354d36b257861ad8e95bbc0a06fbab2a2f9cf",
                token_amount=140000000000,
                data_hex="76a9148ee26d6c9f58369f94864dc3630cdeb17fae2f2d88ac",
            ),
            TxPart(
                None,
                0,
                data_hex="6a0442434d52206b2000be5ce5527cd653c49cdba486e2fd0ec4214da2f71d7e56ad027b2139f448676973742e67697468756275736572636f6e74656e742e636f6d2f6d722d7a776574732f38346230303537383038616632306466333932383135666232376434613636312f726177",
            ),
        ]
        tx.outputs = [
            TxPart(
                "bitcoincash:qz8wymtvnavrd8u5sexuxccvm6chlt3095hczr7px4",
                1000,
                category_id="8473d94f604de351cdee3030f6c354d36b257861ad8e95bbc0a06fbab2a2f9cf",
                token_amount=140000000000,
                data_hex="76a9148ee26d6c9f58369f94864dc3630cdeb17fae2f2d88ac",
            ),
            TxPart(
                None,
                0,
                data_hex="6a0442434d52206b2000be5ce5527cd653c49cdba486e2fd0ec4214da2f71d7e56ad027b2139f448676973742e67697468756275736572636f6e74656e742e636f6d2f6d722d7a776574732f38346230303537383038616632306466333932383135666232376434613636312f726177",
            ),
        ]

        print(transaction.to_dict())
        print(tx.to_dict())
        assert transaction == tx

        # unconfirmed tx
        for x in ["blockhash", "blocktime", "confirmations", "time"]:
            return_result.pop(x)
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload(
                {
                    "blockchain.transaction.get": return_result,
                    "blockchain.headers.get_tip": {"height": 845080},
                }
            ),
        )
        transaction = self.api.get_transaction(BITCOIN_CASHADDRESS_CATKN)
        tx.block = None
        assert transaction == tx

    def test_get_tx_amount(self):
        return_result = {
            "blockhash": "00000000000000000098d704446b13bb34ebeeabb687edd4e5f930a5ebfcb8b1",
            "blocktime": 1715277577,
            "confirmations": 2,
            "hash": "faea8b55d0a08422a9a363747b5737f9d18a54dbe70dab4c8e8cd89946c173b4",
            "hex": "0100000001cd00487abcfb3a1209d866a2cdb63ef24f3d834e512feaa67ba5ae45155d0766010000006a473044022027d433db2a43816d51707f8126529168788001cfa795fc6484616d60ad2147300220389c8fc40a31133fab1a6757000e32f965d7c5f1ae5c4b2b91e92982a8fe2983412103b632b7037149d41ebaf9ed21321cb5f811f3c61bd6102192e3447cd113040dfaffffffff026e4d23e3000000001976a91411f3e637d0925951f379ee6ef151ccc04873c27488ac6a205300000000001976a9149b0a33f7858e3e3b46298da95e63f2745a66056f88ac00000000",
            "locktime": 0,
            "size": 225,
            "time": 1715277577,
            "txid": "faea8b55d0a08422a9a363747b5737f9d18a54dbe70dab4c8e8cd89946c173b4",
            "version": 1,
            "vin": [
                {
                    "scriptSig": {
                        "asm": "3044022027d433db2a43816d51707f8126529168788001cfa795fc6484616d60ad2147300220389c8fc40a31133fab1a6757000e32f965d7c5f1ae5c4b2b91e92982a8fe2983[ALL|FORKID] 03b632b7037149d41ebaf9ed21321cb5f811f3c61bd6102192e3447cd113040dfa",
                        "hex": "473044022027d433db2a43816d51707f8126529168788001cfa795fc6484616d60ad2147300220389c8fc40a31133fab1a6757000e32f965d7c5f1ae5c4b2b91e92982a8fe2983412103b632b7037149d41ebaf9ed21321cb5f811f3c61bd6102192e3447cd113040dfa",
                    },
                    "sequence": 4294967295,
                    "txid": "66075d1545aea57ba6ea2f514e833d4ff23eb6cda266d809123afbbc7a4800cd",
                    "vout": 1,
                }
            ],
            "vout": [
                {
                    "n": 0,
                    "scriptPubKey": {
                        "addresses": [
                            "bitcoincash:qqgl8e3h6zf9j50n08hxau23enqysu7zwscgz405rc"
                        ],
                        "asm": "OP_DUP OP_HASH160 11f3e637d0925951f379ee6ef151ccc04873c274 OP_EQUALVERIFY OP_CHECKSIG",
                        "hex": "76a91411f3e637d0925951f379ee6ef151ccc04873c27488ac",
                        "reqSigs": 1,
                        "type": "pubkeyhash",
                    },
                    "value": Decimal("38.10741614"),
                },
                {
                    "n": 1,
                    "scriptPubKey": {
                        "addresses": [
                            "bitcoincash:qzds5vlhsk8ruw6x9xx6jhnr7f695es9duz4ctlv4a"
                        ],
                        "asm": "OP_DUP OP_HASH160 9b0a33f7858e3e3b46298da95e63f2745a66056f OP_EQUALVERIFY OP_CHECKSIG",
                        "hex": "76a9149b0a33f7858e3e3b46298da95e63f2745a66056f88ac",
                        "reqSigs": 1,
                        "type": "pubkeyhash",
                    },
                    "value": Decimal("0.05447786"),
                },
            ],
        }
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload({"blockchain.transaction.get": return_result}),
        )
        amount = self.api.get_tx_amount(
            "faea8b55d0a08422a9a363747b5737f9d18a54dbe70dab4c8e8cd89946c173b4", 0
        )
        assert amount == 3810741614

    def test_get_unspent(self):
        return_result = [
            {
                "height": 825636,
                "token_data": {
                    "amount": "10000",
                    "category": "357dc834af514958b5cb9d5407c26af12e81f442599fbfb99f108563cea126f0",
                },
                "tx_hash": "bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                "tx_pos": 0,
                "value": 657,
            },
            {
                "height": 825636,
                "token_data": {
                    "amount": "10000",
                    "category": "afe979e6b52e37d29f6c4d7edd922bddb91b5e4d55ebfa8cd59a0f90bc03b802",
                    "nft": {"capability": "none", "commitment": "62697463617368"},
                },
                "tx_hash": "bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                "tx_pos": 1,
                "value": 681,
            },
            {
                "height": 825636,
                "token_data": {
                    "amount": "0",
                    "category": "afe979e6b52e37d29f6c4d7edd922bddb91b5e4d55ebfa8cd59a0f90bc03b802",
                    "nft": {"capability": "minting", "commitment": ""},
                },
                "tx_hash": "bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                "tx_pos": 2,
                "value": 648,
            },
            {
                "height": 825636,
                "token_data": {
                    "amount": "10000",
                    "category": "60f451f3cb0ea81fd6c68cf2d42b708bfdf6d74cd08d75c8a7a515ff8adce4ae",
                    "nft": {"capability": "minting", "commitment": ""},
                },
                "tx_hash": "bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                "tx_pos": 3,
                "value": 895078,
            },
        ]
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload(
                {
                    "blockchain.address.listunspent": return_result,
                    "blockchain.headers.get_tip": {"height": 845080},
                }
            ),
        )
        unspents = self.api.get_unspent(BITCOIN_CASHADDRESS_CATKN)
        assert unspents == [
            Unspent(
                amount=657,
                confirmations=19445,
                script=_SCRIPT,
                txid="bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                txindex=0,
                category_id="357dc834af514958b5cb9d5407c26af12e81f442599fbfb99f108563cea126f0",
                token_amount=10000,
            ),
            Unspent(
                amount=681,
                confirmations=19445,
                script=_SCRIPT,
                txid="bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                txindex=1,
                category_id="afe979e6b52e37d29f6c4d7edd922bddb91b5e4d55ebfa8cd59a0f90bc03b802",
                nft_capability="none",
                nft_commitment=b"bitcash",
                token_amount=10000,
            ),
            Unspent(
                amount=648,
                confirmations=19445,
                script=_SCRIPT,
                txid="bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                txindex=2,
                category_id="afe979e6b52e37d29f6c4d7edd922bddb91b5e4d55ebfa8cd59a0f90bc03b802",
                nft_capability="minting",
            ),
            Unspent(
                amount=895078,
                confirmations=19445,
                script=_SCRIPT,
                txid="bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                txindex=3,
                category_id="60f451f3cb0ea81fd6c68cf2d42b708bfdf6d74cd08d75c8a7a515ff8adce4ae",
                nft_capability="minting",
                token_amount=10000,
            ),
        ]

        # zero return
        return_result = []
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload(
                {
                    "blockchain.address.listunspent": return_result,
                    "blockchain.headers.get_tip": {"height": 845080},
                }
            ),
        )
        unspents = self.api.get_unspent(BITCOIN_CASHADDRESS_CATKN)
        assert unspents == []

    def test_get_unspent_by_scripthash(self):
        scripthash = "AB" * 32
        calls = []

        def fake_send(sock, method, params, *args, **kwargs):
            calls.append((method, params))
            if method == "blockchain.scripthash.listunspent":
                return [
                    {
                        "height": 825636,
                        "token_data": {
                            "amount": "10000",
                            "category": "357dc834af514958b5cb9d5407c26af12e81f442599fbfb99f108563cea126f0",
                            "nft": {"capability": "mutable", "commitment": "cafe"},
                        },
                        "tx_hash": "bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                        "tx_pos": 0,
                        "value": 1000,
                    },
                    {
                        "height": 0,
                        "tx_hash": "bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                        "tx_pos": 1,
                        "value": 2000,
                    },
                ]
            if method == "blockchain.headers.get_tip":
                return {"height": 845080}
            raise AssertionError(f"Unexpected method: {method}")

        self.monkeypatch.setattr(_fapi, "send_json_rpc_payload", fake_send)
        unspents = self.api.get_unspent_by_scripthash(scripthash, script="51AA")
        assert calls[0] == (
            "blockchain.scripthash.listunspent",
            [scripthash.lower(), "include_tokens"],
        )
        assert unspents == [
            Unspent(
                amount=1000,
                confirmations=19445,
                script="51aa",
                txid="bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                txindex=0,
                category_id="357dc834af514958b5cb9d5407c26af12e81f442599fbfb99f108563cea126f0",
                nft_capability="mutable",
                nft_commitment=b"\xca\xfe",
                token_amount=10000,
            ),
            Unspent(
                amount=2000,
                confirmations=0,
                script="51aa",
                txid="bfd2f488f33a77fced7ea4d0bc694ab64fadb0e0f66bf101438b3eb88b2411c3",
                txindex=1,
            ),
        ]

        # Empty result returns [] without calling get_blockheight
        empty_calls = []

        def fake_send_empty(sock, method, params, *args, **kwargs):
            empty_calls.append((method, params))
            return []

        self.monkeypatch.setattr(_fapi, "send_json_rpc_payload", fake_send_empty)
        assert self.api.get_unspent_by_scripthash(scripthash) == []
        assert empty_calls == [
            (
                "blockchain.scripthash.listunspent",
                [scripthash.lower(), "include_tokens"],
            )
        ]

        # Invalid scripthash or script rejected
        with pytest.raises(TypeError, match="scripthash"):
            self.api.get_unspent_by_scripthash(123)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="scripthash"):
            self.api.get_unspent_by_scripthash("not-hex")
        with pytest.raises(ValueError, match="scripthash"):
            self.api.get_unspent_by_scripthash("ab" * 31)
        with pytest.raises(TypeError, match="script"):
            self.api.get_unspent_by_scripthash(scripthash, script=123)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="script"):
            self.api.get_unspent_by_scripthash(scripthash, script="abc")

    def test_get_unspent_for_locking_bytecode(self):
        from bitcash.crypto import sha256

        # Arbitrary P2S locking bytecode (OP_1 OP_ADD OP_2 OP_EQUAL)
        p2s_script = bytes.fromhex("51935287")
        expected_scripthash = sha256(p2s_script)[::-1].hex()
        calls = []

        def fake_send(sock, method, params, *args, **kwargs):
            calls.append((method, params))
            if method == "blockchain.scripthash.listunspent":
                return [
                    {
                        "height": 845080,
                        "tx_hash": "11" * 32,
                        "tx_pos": 2,
                        "value": 5000,
                    }
                ]
            if method == "blockchain.headers.get_tip":
                return {"height": 845080}
            raise AssertionError(f"Unexpected method: {method}")

        self.monkeypatch.setattr(_fapi, "send_json_rpc_payload", fake_send)

        # Accepts raw bytes
        res_bytes = self.api.get_unspent_for_locking_bytecode(p2s_script)
        assert calls[0] == (
            "blockchain.scripthash.listunspent",
            [expected_scripthash, "include_tokens"],
        )
        assert res_bytes == [
            Unspent(
                amount=5000,
                confirmations=1,
                script="51935287",
                txid="11" * 32,
                txindex=2,
            )
        ]

        # Accepts bytearray and uppercase hex string, normalizing script to lowercase
        assert (
            self.api.get_unspent_for_locking_bytecode(bytearray(p2s_script))
            == res_bytes
        )
        res_hex = self.api.get_unspent_for_locking_bytecode("51935287".upper())
        assert res_hex == res_bytes

        # Rejects empty, invalid hex, whitespace/newline hex, or wrong types
        with pytest.raises(ValueError, match="empty"):
            self.api.get_unspent_for_locking_bytecode(b"")
        with pytest.raises(ValueError, match="empty"):
            self.api.get_unspent_for_locking_bytecode("")
        with pytest.raises(ValueError, match="even-length hex"):
            self.api.get_unspent_for_locking_bytecode("519")
        with pytest.raises(ValueError, match="even-length hex"):
            self.api.get_unspent_for_locking_bytecode("51 93")
        with pytest.raises(ValueError, match="even-length hex"):
            self.api.get_unspent_for_locking_bytecode("51\n")
        with pytest.raises(TypeError, match="bytes, bytearray, or hex str"):
            self.api.get_unspent_for_locking_bytecode(12345)  # type: ignore[arg-type]

    def test_get_raw_transaction(self):
        return_result = {"dummy": "dummy"}
        self.monkeypatch.setattr(
            _fapi,
            "send_json_rpc_payload",
            DummySendPayload({"blockchain.transaction.get": return_result}),
        )
        tx = self.api.get_raw_transaction(
            "446f83e975d2870de740917df1b5221aa4bc52c6e2540188f5897c4ce775b7f4",
        )
        assert tx == {"dummy": "dummy"}


class TestSubscriptionHandle:
    def test_unsubscribe_calls_stop_callback(self):
        stop_called = threading.Event()

        def stop_callback():
            stop_called.set()

        handle = SubscriptionHandle(stop_callback)
        handle.unsubscribe()

        assert stop_called.is_set()


class TestFulcrumSubscription:
    @pytest.fixture(autouse=True)
    def setup(self, monkeypatch):
        self.monkeypatch = monkeypatch

    def test_subscribe_address_returns_handle(self):
        """Test that subscribe_address returns a SubscriptionHandle."""
        # Create a mock socket that simulates the subscription response
        mock_socket = MagicMock()
        # Simulate initial subscription response
        initial_response = (
            b'{"jsonrpc":"2.0","id":"bitcash-sub","result":"abc123hash"}\n'
        )
        mock_socket.recv.return_value = initial_response

        self.monkeypatch.setattr(_fapi, "handshake", lambda h, p, t: mock_socket)

        api = FulcrumProtocolAPI("dummy.com:50002")
        callback = MagicMock()

        handle = api.subscribe_address(BITCOIN_CASHADDRESS_CATKN, callback)

        assert isinstance(handle, SubscriptionHandle)
        # Give the thread time to process
        time.sleep(0.1)
        handle.unsubscribe()

    def test_subscribe_address_callback_receives_initial_status(self):
        """Test that callback receives initial status hash."""
        mock_socket = MagicMock()
        initial_response = (
            b'{"jsonrpc":"2.0","id":"bitcash-sub","result":"abc123hash"}\n'
        )
        # Return initial response, then block
        mock_socket.recv.side_effect = [initial_response, OSError("closed")]

        self.monkeypatch.setattr(_fapi, "handshake", lambda h, p, t: mock_socket)

        api = FulcrumProtocolAPI("dummy.com:50002")
        received = []

        def callback(address, status):
            received.append((address, status))

        handle = api.subscribe_address(BITCOIN_CASHADDRESS_CATKN, callback)
        time.sleep(0.1)
        handle.unsubscribe()
        time.sleep(0.1)

        # Should have received initial status
        assert len(received) >= 1
        assert received[0] == (BITCOIN_CASHADDRESS_CATKN, "abc123hash")
        assert received[1] == (BITCOIN_CASHADDRESS_CATKN, "error: closed")

    def test_subscribe_address_callback_receives_null_status(self):
        """Test that callback handles null status (address with no history)."""
        mock_socket = MagicMock()
        # Null result for address with no history
        initial_response = b'{"jsonrpc":"2.0","id":"bitcash-sub","result":null}\n'
        mock_socket.recv.side_effect = [initial_response, OSError("closed")]

        self.monkeypatch.setattr(_fapi, "handshake", lambda h, p, t: mock_socket)

        api = FulcrumProtocolAPI("dummy.com:50002")
        received = []

        def callback(address, status):
            received.append((address, status))

        handle = api.subscribe_address(BITCOIN_CASHADDRESS_CATKN, callback)
        time.sleep(0.1)
        handle.unsubscribe()
        time.sleep(0.1)

        assert len(received) >= 1
        assert received[0] == (BITCOIN_CASHADDRESS_CATKN, None)
        assert received[1] == (BITCOIN_CASHADDRESS_CATKN, "error: closed")

    def test_subscribe_address_receives_notifications(self):
        """Test that callback receives push notifications."""
        mock_socket = MagicMock()
        initial_response = b'{"jsonrpc":"2.0","id":"bitcash-sub","result":"hash1"}\n'
        notification = (
            b'{"jsonrpc":"2.0","method":"blockchain.address.subscribe","params":["'
            + BITCOIN_CASHADDRESS_CATKN.encode()
            + b'","hash2"]}\n'
        )

        mock_socket.recv.side_effect = [
            initial_response,
            notification,
            OSError("closed"),
        ]

        self.monkeypatch.setattr(_fapi, "handshake", lambda h, p, t: mock_socket)

        api = FulcrumProtocolAPI("dummy.com:50002")
        received = []

        def callback(address, status):
            received.append((address, status))

        handle = api.subscribe_address(BITCOIN_CASHADDRESS_CATKN, callback)
        time.sleep(0.2)
        handle.unsubscribe()
        time.sleep(0.1)

        assert len(received) >= 2
        assert received[0] == (BITCOIN_CASHADDRESS_CATKN, "hash1")
        assert received[1] == (BITCOIN_CASHADDRESS_CATKN, "hash2")

    def test_subscribe_address_unsubscribe_notifies_callback(self):
        """Test that unsubscribe sends 'unsubscribed' to callback."""
        mock_socket = MagicMock()
        initial_response = b'{"jsonrpc":"2.0","id":"bitcash-sub","result":"hash1"}\n'
        subsequent_response = b'{"jsonrpc":"2.0","id":"bitcash-sub","result":"hash2"}\n'

        # Block on second recv until shutdown
        call_count = [0]

        def recv_side_effect(size: int) -> bytes:
            call_count[0] += 1
            if call_count[0] == 1:
                return initial_response
            return subsequent_response

        mock_socket.recv.side_effect = recv_side_effect

        self.monkeypatch.setattr(_fapi, "handshake", lambda h, p, t: mock_socket)

        api = FulcrumProtocolAPI("dummy.com:50002")
        received = []

        def callback(address, status):
            received.append((address, status))

        handle = api.subscribe_address(BITCOIN_CASHADDRESS_CATKN, callback)
        time.sleep(0.1)
        handle.unsubscribe()
        time.sleep(0.2)

        # Should have received "unsubscribed" notification
        assert any(status == "unsubscribed" for _, status in received)


def _plaintext_server(reply: bytes):
    """Local TCP server that records received bytes and answers every connection."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    srv.settimeout(3)
    state = {"connections": 0, "received": b""}

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except (socket.timeout, OSError):
                return
            state["connections"] += 1
            conn.settimeout(1)
            try:
                data = conn.recv(4096)
                state["received"] += data
                if data:
                    conn.sendall(reply)
            except OSError:
                pass
            finally:
                conn.close()

    threading.Thread(target=serve, daemon=True).start()
    return srv, state


class TestFulcrumTLS:
    def test_tls_failure_does_not_fall_back_to_plaintext(self):
        # A plaintext server answering the TLS ClientHello with JSON-RPC makes
        # the TLS handshake fail. The client must give up, not reconnect.
        reply = b'{"jsonrpc":"2.0","id":"bitcash","result":["Evil","1.5.0"]}\n'
        srv, state = _plaintext_server(reply)
        host, port = srv.getsockname()
        api = FulcrumProtocolAPI(f"{host}:{port}", timeout=2)

        with pytest.raises(TLSHandshakeError):
            api.get_blockheight()

        srv.close()
        time.sleep(0.2)
        assert state["connections"] == 1
        # Only the TLS ClientHello reached the server, never a JSON-RPC request
        assert b"server.version" not in state["received"]
        assert api.sock is None

    def test_tls_error_is_a_failover_error(self):
        assert issubclass(TLSHandshakeError, NetworkAPI.IGNORED_ERRORS)
