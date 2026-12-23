from bitcash import keygen
from bitcash.base58 import b58encode_check
from bitcash.crypto import ECPrivateKey, ripemd160_sha256
from bitcash.wallet import PrivateKey


def test_generate_key_address_pair_wif_matches_address():
    wif, address = keygen.generate_key_address_pair()
    key = PrivateKey(wif)
    assert key.is_compressed()
    assert key.address == address


def test_generate_matching_address_prints_compressed_wif(monkeypatch, capsys):
    secret = ECPrivateKey().secret
    legacy_address = b58encode_check(
        b"\x00" + ripemd160_sha256(ECPrivateKey(secret).public_key.format())
    )

    class FakeProcess:
        def __init__(self, target, args):
            self._args = args

        def start(self):
            _, counter, match, queue = self._args
            with counter.get_lock():
                counter.value += 1
            match.set()
            queue.put_nowait((secret, legacy_address))

    monkeypatch.setattr(keygen, "Process", FakeProcess)
    monkeypatch.setattr(keygen.time, "sleep", lambda _: None)

    keygen.generate_matching_address("1", cores="1")
    out = capsys.readouterr().out
    wif_line = next(line for line in out.splitlines() if line.startswith("WIF: "))
    addr_line = next(line for line in out.splitlines() if line.startswith("Address: "))
    wif = wif_line.split("WIF: ", 1)[1]
    printed_address = addr_line.split("Address: ", 1)[1]

    key = PrivateKey(wif)
    assert key.is_compressed()
    derived_legacy = b58encode_check(b"\x00" + ripemd160_sha256(key.public_key))
    assert derived_legacy == printed_address
