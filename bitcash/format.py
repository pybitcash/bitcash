from coincurve import verify_signature as _vs

from bitcash.base58 import b58decode_check, b58encode_check
from bitcash.cashaddress import Address
from bitcash.crypto import ripemd160_sha256
from bitcash.curve import Point, x_to_y
from bitcash.op import OpCodes
from bitcash.types import Network

MAIN_PUBKEY_HASH = b"\x00"
MAIN_SCRIPT_HASH = b"\x05"
MAIN_PRIVATE_KEY = b"\x80"
MAIN_BIP32_PUBKEY = b"\x04\x88\xb2\x1e"
MAIN_BIP32_PRIVKEY = b"\x04\x88\xad\xe4"

TEST_PUBKEY_HASH = b"\x6f"
TEST_SCRIPT_HASH = b"\xc4"
TEST_PRIVATE_KEY = b"\xef"
TEST_BIP32_PUBKEY = b"\x045\x87\xcf"
TEST_BIP32_PRIVKEY = b"\x045\x83\x94"

REGTEST_PUBKEY_HASH = TEST_PUBKEY_HASH
REGTEST_SCRIPT_HASH = TEST_SCRIPT_HASH
REGTEST_PRIVATE_KEY = TEST_PRIVATE_KEY
REGTEST_BIP32_PUBKEY = TEST_BIP32_PUBKEY
REGTEST_BIP32_PRIVKEY = TEST_BIP32_PRIVKEY

PUBLIC_KEY_UNCOMPRESSED = b"\x04"
PUBLIC_KEY_COMPRESSED_EVEN_Y = b"\x02"
PUBLIC_KEY_COMPRESSED_ODD_Y = b"\x03"
PRIVATE_KEY_COMPRESSED_PUBKEY = b"\x01"
PRIVATE_KEY_LENGTH = 32


def verify_sig(signature: bytes, data: bytes, public_key: bytes) -> bool:
    """Verifies some data was signed by the owner of a public key.

    :param signature: The signature to verify.
    :param data: The data that was supposedly signed.
    :param public_key: The public key.
    :returns: ``True`` if all checks pass, ``False`` otherwise.
    """
    return _vs(signature, data, public_key)


def address_to_public_key_hash(cash_address: str) -> bytes:
    address = Address.from_string(cash_address)

    if "P2PKH" not in address.version and "P2SH" not in address.version:
        # Bitcash currently only supports P2PKH, P2SH transaction outputs
        # others will raise ValueError
        raise ValueError("Bitcash currently only supports P2PKH/P2SH addresses")

    return bytes(address.payload)


def bytes_to_wif(
    private_key: bytes, version: str = "main", compressed: bool = False
) -> str:
    network = Network[version]
    if network == Network.test:
        prefix = TEST_PRIVATE_KEY
    elif network == Network.regtest:
        prefix = REGTEST_PRIVATE_KEY
    else:
        prefix = MAIN_PRIVATE_KEY

    if compressed:
        suffix = PRIVATE_KEY_COMPRESSED_PUBKEY
    else:
        suffix = b""

    private_key = prefix + private_key + suffix

    return b58encode_check(private_key)


def is_wif_compressed(decoded: bytes) -> bool:
    """Whether a decoded WIF carries the compression flag

    A decoded WIF is the version byte and the 32-byte private key, followed by
    the compression flag when the public key is compressed.

    :raises ValueError: If the decoded WIF has any other layout.
    """
    if len(decoded) == 1 + PRIVATE_KEY_LENGTH:
        return False
    if (
        len(decoded) == 1 + PRIVATE_KEY_LENGTH + 1
        and decoded[-1:] == PRIVATE_KEY_COMPRESSED_PUBKEY
    ):
        return True
    raise ValueError(
        "WIF must decode to a 32-byte private key, optionally followed by the"
        " compression flag."
    )


def wif_to_bytes(wif: str, regtest: bool = False) -> tuple[bytes, bool, str]:
    private_key = b58decode_check(wif)

    version = private_key[:1]

    if version == MAIN_PRIVATE_KEY:
        version = Network.main.name
    elif version == TEST_PRIVATE_KEY:
        # Regtest and testnet WIF formats are identical, so we
        # check the 'regtest' flag and manually set the version
        if regtest:
            version = Network.regtest.name
        else:
            version = Network.test.name
    else:
        raise ValueError(
            f"{version} does not correspond to a mainnet,testnet, nor regtest address."
        )

    # Remove version byte and, if present, compression flag.
    compressed = is_wif_compressed(private_key)
    private_key = private_key[1 : 1 + PRIVATE_KEY_LENGTH]

    return private_key, compressed, version


def wif_checksum_check(wif: str) -> bool:
    try:
        decoded = b58decode_check(wif)
    except ValueError:
        return False

    if decoded[:1] not in (MAIN_PRIVATE_KEY, TEST_PRIVATE_KEY, REGTEST_PRIVATE_KEY):
        return False

    try:
        is_wif_compressed(decoded)
    except ValueError:
        return False

    return True


def public_key_to_address(public_key: bytes, version: str = "main") -> str:
    # Currently Bitcash only support P2PKH (not P2SH) utxos
    VERSIONS = {"main": "P2PKH", "test": "P2PKH-TESTNET", "regtest": "P2PKH-REGTEST"}

    try:
        version = VERSIONS[version]
    except Exception:
        raise ValueError("Invalid version: {}".format(version))
    # 33 bytes compressed, 65 uncompressed.
    length = len(public_key)
    if length not in (33, 65):
        raise ValueError(f"{length} is an invalid length for a public key.")

    payload = list(ripemd160_sha256(public_key))
    address = Address(payload=payload, version=version)
    return address.cash_address()


def public_key_to_coords(public_key: bytes) -> tuple[int, int]:
    length = len(public_key)

    if length == 33:
        flag, x = (
            int.from_bytes(public_key[:1], "big"),
            int.from_bytes(public_key[1:], "big"),
        )
        y = x_to_y(x, flag & 1)
    elif length == 65:
        x, y = (
            int.from_bytes(public_key[1:33], "big"),
            int.from_bytes(public_key[33:], "big"),
        )
    else:
        raise ValueError(f"{length} is an invalid length for a public key.")

    return x, y


def coords_to_public_key(x: int, y: int, compressed: bool = True) -> bytes:
    if compressed:
        y_bytes = PUBLIC_KEY_COMPRESSED_ODD_Y if y & 1 else PUBLIC_KEY_COMPRESSED_EVEN_Y
        return y_bytes + x.to_bytes(32, "big")

    return PUBLIC_KEY_UNCOMPRESSED + x.to_bytes(32, "big") + y.to_bytes(32, "big")


def point_to_public_key(point: Point, compressed: bool = True) -> bytes:
    return coords_to_public_key(point.x, point.y, compressed)


def address_to_cashtokenaddress(address: str) -> str:
    """
    Converts regular cashaddress to cashtoken signalling address

    :param address: Cashaddress
    :returns: Cashtoken signalling cashaddress
    """
    cash_address = Address.from_string(address)
    if "CATKN" in cash_address.version:
        return cash_address.cash_address()
    version = cash_address.version.split("-")
    version.insert(1, "CATKN")
    cash_address.version = "-".join(version)
    return cash_address.cash_address()


def cashtokenaddress_to_address(address: str) -> str:
    """
    Converts cashtoken signalling cashaddress to regular cashaddress

    :param address: Cashtoken signalling cashaddress
    :returns: Cashaddress
    """
    cash_address = Address.from_string(address)
    if "CATKN" not in cash_address.version:
        return cash_address.cash_address()
    version = cash_address.version.split("-")
    version.pop(1)
    cash_address.version = "-".join(version)
    return cash_address.cash_address()


def hex_to_asm(data: str) -> str:
    def _add_value(next_len, indx):
        next_len *= 2  # hex byte
        # !TODO: add Signature hash type delineation
        value = data[indx : indx + next_len]
        if len(value) != next_len:
            raise RuntimeError("Data ended prematurely")
        indx += next_len
        return value, indx

    indx = 0
    out = []
    while indx < len(data):
        op_code = data[indx : indx + 2]
        op_code = OpCodes(int(op_code, 16))
        if op_code == OpCodes.OP_PUSHDATA1:
            indx += 2
            next_len = int(data[indx : indx + 2], 16)
            indx += 2
            value, indx = _add_value(next_len, indx)
        elif op_code == OpCodes.OP_PUSHDATA2:
            indx += 2
            a = data[indx : indx + 2]
            indx += 2
            b = data[indx : indx + 2]
            next_len = int(b + a, 16)
            indx += 2
            value, indx = _add_value(next_len, indx)
        elif op_code == OpCodes.OP_PUSHDATA4:
            indx += 2
            a = data[indx : indx + 2]
            indx += 2
            b = data[indx : indx + 2]
            indx += 2
            c = data[indx : indx + 2]
            indx += 2
            d = data[indx : indx + 2]
            next_len = int(d + c + b + a, 16)
            indx += 2
            value, indx = _add_value(next_len, indx)
        elif op_code.name.startswith("OP_DATA"):
            next_len = int(data[indx : indx + 2], 16)
            indx += 2
            value, indx = _add_value(next_len, indx)
            if next_len <= 8:
                # !TODO: check implementation
                value = str(int.from_bytes(bytes.fromhex(value), "little"))
        else:
            indx += 2
            value = op_code.name
        out.append(value)
    return " ".join(out)
