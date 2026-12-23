import logging
from copy import deepcopy
from typing import Iterable, Optional, Sequence, Union

from bitcash.cashaddress import Address
from bitcash.cashtoken import (
    Unspents,
    generate_cashtoken_prefix,
    prepare_output,
    select_cashtoken_utxo,
)
from bitcash.crypto import double_sha256, sha256
from bitcash.exceptions import InsufficientFunds, InvalidNetwork
from bitcash.network.meta import Unspent
from bitcash.op import OpCodes
from bitcash.types import CashTokens, Network, PreparedOutput, UserOutput
from bitcash.utils import (
    bytes_to_hex,
    chunk_data,
    hex_to_bytes,
    int_to_unknown_bytes,
    int_to_varint,
)

VERSION_1 = 0x01.to_bytes(4, byteorder="little")
SEQUENCE = 0xFFFFFFFF.to_bytes(4, byteorder="little")
LOCK_TIME = 0x00.to_bytes(4, byteorder="little")

##
# Python 3 doesn't allow bitwise operators on byte objects...
HASH_TYPE = 0x01.to_bytes(4, byteorder="little")
# BitcoinCash fork ID.
SIGHASH_FORKID = 0x40.to_bytes(4, byteorder="little")
# So we just do this for now. FIXME
HASH_TYPE = 0x41.to_bytes(4, byteorder="little")
##

MESSAGE_LIMIT = 220


class TxIn:
    __slots__ = ("script", "script_len", "txid", "txindex", "amount", "token_prefix")

    def __init__(
        self,
        script: bytes,
        script_len: bytes,
        txid: bytes,
        txindex: bytes,
        amount: bytes,
        token_prefix: bytes = b"",
    ):
        self.script = script
        self.script_len = script_len
        self.txid = txid
        self.txindex = txindex
        self.amount = amount
        self.token_prefix = token_prefix

    def __eq__(self, other):
        return (
            self.script == other.script
            and self.script_len == other.script_len
            and self.txid == other.txid
            and self.txindex == other.txindex
            and self.amount == other.amount
            and self.token_prefix == other.token_prefix
        )

    def to_dict(self) -> dict:
        return {attr: getattr(self, attr) for attr in TxIn.__slots__}

    def __repr__(self) -> str:
        return (
            f"TxIn({repr(self.script)}, "
            f"{repr(self.script_len)}, "
            f"{repr(self.txid)}, "
            f"{repr(self.txindex)}, "
            f"{repr(self.amount)}, {repr(self.token_prefix)})"
        )


def calc_txid(tx_hex: str) -> str:
    return bytes_to_hex(double_sha256(hex_to_bytes(tx_hex))[::-1])


def estimate_tx_fee(
    n_in: int, output_script_list: list[bytes], satoshis: int, compressed: bool
) -> int:
    if not satoshis:
        return 0

    n_out = len(output_script_list)

    estimated_size = (
        4  # version
        + len(int_to_unknown_bytes(n_in, byteorder="little"))
        + n_in * (148 if compressed else 180)
        + len(int_to_unknown_bytes(n_out, byteorder="little"))
        + n_out * 9  # satoshi_value + script_len
        + sum([len(script) for script in output_script_list])
        + 4  # time lock
    )

    estimated_fee = estimated_size * satoshis

    logging.debug(f"Estimated fee: {estimated_fee} satoshis for {estimated_size} bytes")

    return estimated_fee


def get_op_pushdata_code(dest: bytes) -> bytes:
    length_data = len(dest)
    if length_data <= 0x4C:  # (https://en.bitcoin.it/wiki/Script)
        return length_data.to_bytes(1, byteorder="little")
    elif length_data <= 0xFF:
        return OpCodes.OP_PUSHDATA1.binary + length_data.to_bytes(
            1, byteorder="little"
        )  # OP_PUSHDATA1 format
    elif length_data <= 0xFFFF:
        return OpCodes.OP_PUSHDATA2.binary + length_data.to_bytes(
            2, byteorder="little"
        )  # OP_PUSHDATA2 format
    else:
        return OpCodes.OP_PUSHDATA4.binary + length_data.to_bytes(
            4, byteorder="little"
        )  # OP_PUSHDATA4 format


def sanitize_tx_data(
    unspents: list[Unspent],
    outputs: Iterable[UserOutput],
    fee: int,
    leftover: str,
    combine: bool = True,
    message: Optional[Union[bytes, str]] = None,
    compressed: bool = True,
    custom_pushdata: bool = False,
    network: Optional[Network] = None,
):
    """
    sanitize_tx_data()

    fee is in satoshis per byte.
    network is the network being spent from: when given, the outputs and the
    leftover must pay to addresses of that network.
    """
    unspents = deepcopy(unspents)
    leftover_address = Address.from_string(leftover)

    if not unspents:
        raise ValueError("Transactions must have at least one unspent.")

    outputs = list(outputs)
    if network is not None:
        verify_destinations_network(outputs, leftover_address, network)

    prepared_outputs: list[PreparedOutput] = [
        prepare_output(output) for output in outputs
    ]

    # Temporary storage so all outputs precede messages.
    message_outputs: list[PreparedOutput] = []

    if message and custom_pushdata is False:
        if isinstance(message, str):
            message = message.encode("utf-8")

        message_chunks = chunk_data(message, MESSAGE_LIMIT)

        for message in message_chunks:
            script = OpCodes.OP_RETURN.binary + get_op_pushdata_code(message) + message
            message_outputs.append(
                PreparedOutput(script, 0, CashTokens(None, None, None, None))
            )

    elif message and (custom_pushdata is True):
        if len(message) >= 220:
            # FIXME add capability for >220 bytes for custom pushdata elements
            raise ValueError("Currently cannot exceed 220 bytes with custom_pushdata.")
        else:
            # manual control over number of bytes in each batch of pushdata
            if not isinstance(message, bytes):
                raise TypeError("custom pushdata must be of type: bytes")
            else:
                script = OpCodes.OP_RETURN.binary + message
            message_outputs.append(
                PreparedOutput(script, 0, CashTokens(None, None, None, None))
            )

    # counting outs, will adjust fee estimate
    output_script_list = [_[0] for _ in prepared_outputs]
    output_script_list += [_[0] for _ in message_outputs]

    if combine:
        cashtoken = Unspents(unspents)
        for output in prepared_outputs:
            cashtoken.subtract_output(output)
        leftover_outputs, leftover_amount = cashtoken.get_outputs(leftover_address)
        output_script_list += [_[0] for _ in leftover_outputs]
        # calculated_fee is in total satoshis.
        calculated_fee = estimate_tx_fee(
            len(unspents),
            output_script_list,
            fee,
            compressed,
        )
        if calculated_fee > leftover_amount:
            raise InsufficientFunds("leftover balance cannot cover fee")
        if calculated_fee:
            leftover_outputs[-1] = PreparedOutput(
                leftover_outputs[-1].scriptcode,
                leftover_outputs[-1].amount - calculated_fee,
                leftover_outputs[-1].cashtokens,
            )

        prepared_outputs += leftover_outputs

    else:
        unspents, unspents_used = select_cashtoken_utxo(unspents, prepared_outputs)

        error = None
        # the first unspent is added regardless because of how selection is,
        # easiest is to pop the last unspent used and add to unspents searched
        if len(unspents_used) > 0:
            unspents = [unspents_used[-1]] + unspents
            unspents_used = unspents_used[:-1]
        cashtoken = Unspents(unspents_used)
        for index, unspent in enumerate(unspents):
            cashtoken.add_unspent(unspent)
            test_token = deepcopy(cashtoken)
            try:
                for output in prepared_outputs:
                    test_token.subtract_output(output)
                leftover_outputs, leftover_amount = test_token.get_outputs(
                    leftover_address
                )
            except InsufficientFunds as err:
                error = err
                continue

            output_script_list += [_[0] for _ in leftover_outputs]

            calculated_fee = estimate_tx_fee(
                len(unspents[: index + 1]) + len(unspents_used),
                output_script_list,
                fee,
                compressed,
            )
            if calculated_fee < leftover_amount:
                break
        else:
            raise InsufficientFunds(error or f"{cashtoken.amount} is insufficient")

        if calculated_fee:
            leftover_outputs[-1] = PreparedOutput(
                leftover_outputs[-1].scriptcode,
                leftover_outputs[-1].amount - calculated_fee,
                leftover_outputs[-1].cashtokens,
            )

        unspents[:] = unspents_used + unspents[: index + 1]
        prepared_outputs += leftover_outputs

    prepared_outputs.extend(message_outputs)

    return unspents, prepared_outputs


def verify_destinations_network(
    outputs: Sequence[UserOutput], leftover_address: Address, network: Network
) -> None:
    """
    Raises InvalidNetwork if an output or the leftover pays to an address of
    another network than the one being spent from.
    """
    destinations = [leftover_address]
    for output in outputs:
        destination = output[0]
        if not isinstance(destination, Address):
            destination = Address.from_string(destination)
        destinations.append(destination)

    for destination in destinations:
        if destination.network != network:
            raise InvalidNetwork(
                f"Cannot send to {destination.network.value} address "
                f"{destination.cash_address()} when spending from a "
                f"{network.value} address."
            )


def construct_output_block(outputs: Sequence[PreparedOutput]) -> bytes:
    output_block = b""

    for data in outputs:
        script, amount, _ = data

        output_block += amount.to_bytes(8, byteorder="little")

        # Script length in wiki is "Var_int" but there's a note of
        # "modern BitcoinQT" using a more compact "CVarInt"
        # CVarInt is what I believe we have here - No changes made.
        # If incorrect - only breaks if 220 byte limit is increased.
        output_block += int_to_unknown_bytes(len(script), byteorder="little")
        output_block += script

    return output_block


def construct_input_block(inputs: list[TxIn]) -> bytes:
    input_block = b""
    sequence = SEQUENCE

    for txin in inputs:
        input_block += (
            txin.txid + txin.txindex + txin.script_len + txin.script + sequence
        )

    return input_block


def create_p2pkh_transaction(
    private_key, unspents: list[Unspent], outputs: Sequence[PreparedOutput]
) -> str:
    public_key = private_key.public_key
    public_key_len = len(public_key).to_bytes(1, byteorder="little")

    version = VERSION_1
    lock_time = LOCK_TIME
    # sequence = SEQUENCE
    hash_type = HASH_TYPE
    input_count = int_to_unknown_bytes(len(unspents), byteorder="little")
    output_count = int_to_unknown_bytes(len(outputs), byteorder="little")

    output_block = construct_output_block(outputs)

    # Optimize for speed, not memory, by pre-computing values.
    inputs: list[TxIn] = []
    for unspent in unspents:
        script = hex_to_bytes(unspent.script)
        script_len = int_to_varint(len(script))
        # get cashtoken prefix
        token_prefix = generate_cashtoken_prefix(unspent.cashtoken)
        txid = hex_to_bytes(unspent.txid)[::-1]
        txindex = unspent.txindex.to_bytes(4, byteorder="little")
        amount = unspent.amount.to_bytes(8, byteorder="little")

        inputs.append(TxIn(script, script_len, txid, txindex, amount, token_prefix))

    hashPrevouts = double_sha256(b"".join([i.txid + i.txindex for i in inputs]))
    hashSequence = double_sha256(b"".join([SEQUENCE for _ in inputs]))
    hashOutputs = double_sha256(output_block)

    # scriptCode_len is part of the script.
    for i, txin in enumerate(inputs):
        to_be_hashed = (
            version
            + hashPrevouts
            + hashSequence
            + txin.txid
            + txin.txindex
            + txin.token_prefix
            + txin.script_len
            + txin.script
            + txin.amount
            + SEQUENCE
            + hashOutputs
            + lock_time
            + hash_type
        )
        hashed = sha256(to_be_hashed)  # BIP-143: Used for Bitcoin Cash

        # signature = private_key.sign(hashed) + b'\x01'
        signature = private_key.sign(hashed) + b"\x41"

        script_sig = (
            len(signature).to_bytes(1, byteorder="little")
            + signature
            + public_key_len
            + public_key
        )

        inputs[i].script = script_sig
        inputs[i].script_len = int_to_unknown_bytes(len(script_sig), byteorder="little")

    return bytes_to_hex(
        version
        + input_count
        + construct_input_block(inputs)
        + output_count
        + output_block
        + lock_time
    )
