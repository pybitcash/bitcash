from __future__ import annotations

import json
import re
import socket
import ssl
import threading
import typing
from decimal import Decimal
from typing import Any, Callable, Literal, Optional, Union, overload

from requests.exceptions import ConnectTimeout, ContentDecodingError

from bitcash.cashaddress import Address
from bitcash.crypto import sha256
from bitcash.exceptions import (
    DataNotFound,
    InvalidEndpointResponse,
    InvalidEndpointURLProvided,
    TLSHandshakeError,
)
from bitcash.network.APIs import BaseAPI, SubscriptionHandle
from bitcash.network.meta import Unspent
from bitcash.network.transaction import Transaction, TxPart
from bitcash.types import Network, NetworkStr, NFTCapability

context = ssl.create_default_context()
FULCRUM_PROTOCOL = "1.5.0"
DEFAULT_SOCKET_TIMEOUT = 5.0
# Upper bound on a single buffered response, so a server cannot exhaust memory
MAX_RESPONSE_SIZE = 128 * 1024 * 1024
# Subscription messages only carry an address and a status hash (~200 bytes),
# so they get a much smaller bound
MAX_SUBSCRIPTION_MESSAGE_SIZE = 64 * 1024

BCH_TO_SAT_MULTIPLIER = 100000000
# TODO: Refactor constant above into a 'constants.py' file
_HEX_RE = re.compile(r"[0-9a-fA-F]*")


def _parse_protocol_version(version: str) -> tuple[int, int, int]:
    """Parse an Electrum protocol version string like '1.5' or '1.5.0' into a 3-tuple."""
    parts = version.split(".")
    if not (2 <= len(parts) <= 3) or not all(
        p.isascii() and p.isdigit() for p in parts
    ):
        raise InvalidEndpointResponse(f"Invalid Electrum protocol version: {version!r}")
    nums = [int(p) for p in parts]
    if len(nums) == 2:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


MIN_FULCRUM_PROTOCOL_VERSION = _parse_protocol_version(FULCRUM_PROTOCOL)


def handshake(
    hostname: str, port: int, timeout: float = DEFAULT_SOCKET_TIMEOUT
) -> ssl.SSLSocket:
    """
    Perform handshake with the host and establish protocol (TLS only).
    """
    # make socket connection
    sock = socket.create_connection((hostname, port), timeout=timeout)
    try:
        ssock = context.wrap_socket(sock, server_hostname=hostname)
    except ssl.SSLError as e:
        try:
            sock.close()
        except OSError:
            pass
        raise TLSHandshakeError(
            f"TLS handshake with {hostname}:{port} failed: {e}"
        ) from e
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise

    # send a server.version to establish protocol and verify >= FULCRUM_PROTOCOL
    try:
        ssock.settimeout(timeout)
        version_result = send_json_rpc_payload(
            ssock, "server.version", ["Bitcash", FULCRUM_PROTOCOL]
        )
        if (
            not isinstance(version_result, (list, tuple))
            or len(version_result) < 2
            or not isinstance(version_result[1], str)
        ):
            raise InvalidEndpointResponse(
                f"Malformed server.version response from {hostname}:{port}: {version_result!r}"
            )
        negotiated = _parse_protocol_version(version_result[1])
        if negotiated < MIN_FULCRUM_PROTOCOL_VERSION:
            raise InvalidEndpointResponse(
                f"Server {hostname}:{port} negotiated unsupported Electrum protocol "
                f"{version_result[1]!r} (minimum required: {FULCRUM_PROTOCOL})"
            )
    except Exception:
        try:
            ssock.close()
        except OSError:
            pass
        raise

    return ssock


def send_json_rpc_payload(
    sock: Union[socket.socket, ssl.SSLSocket],
    method: str,
    params: list[Any],
    *args,
    request_id: Union[int, str] = "bitcash",
    **kwargs,
) -> Any:
    """
    Function to send a json rpc 2.0 payload over a given socket instance, and return the
    parsed result.
    """
    if isinstance(request_id, bool) or not isinstance(request_id, (int, str)):
        raise TypeError(
            f"request_id must be an int or str, got {type(request_id).__name__}"
        )
    payload = {
        "method": method,
        "params": params,
        "jsonrpc": "2.0",
        "id": request_id,
    }
    payload_bytes = json.dumps(payload).encode() + b"\n"
    sock.sendall(payload_bytes)  # will raise ssl.SSLZeroReturnError if SSL closes
    # bytearray, as appending to bytes copies the whole buffer on every chunk
    data = bytearray()
    # the message is complete once it has the endline char
    while not data.endswith(b"\n"):
        chunk = sock.recv(4096)
        if not chunk:
            # the server closed the connection, possibly mid-message
            raise ConnectTimeout("TLS/SSL connection has been closed (EOF)")
        data += chunk
        if len(data) > MAX_RESPONSE_SIZE:
            raise ContentDecodingError(
                f"Response is larger than {MAX_RESPONSE_SIZE} bytes"
            )
    return_json = json.loads(data.decode(), parse_float=Decimal)
    resp_id = return_json.get("id") if isinstance(return_json, dict) else None
    if (
        not isinstance(return_json, dict)
        or return_json.get("jsonrpc") != "2.0"
        or type(resp_id) is not type(request_id)
        or resp_id != request_id
    ):
        raise ContentDecodingError(
            f"Returned json {return_json} is not valid json rpc 2.0"
        )

    if "error" in return_json:
        raise InvalidEndpointResponse(f"Error in returned json: {return_json['error']}")

    if "result" not in return_json:
        raise ContentDecodingError(
            f"Returned json {return_json} is missing required 'result' field"
        )

    return return_json["result"]


class FulcrumProtocolAPI(BaseAPI):
    """Fulcrum Protocol API
    Documentation at: https://electrum-cash-protocol.readthedocs.io/en/latest/index.html

    :param network_endpoint: The network endpoint as ``host:port``. The
        connection always uses TLS.
    :param timeout: Socket timeout in seconds.
    """

    # Default endpoints to use for this interface
    DEFAULT_ENDPOINTS = {
        "mainnet": [
            "bch.imaginary.cash:50002",
            "electron.jochen-hoenicke.de:51002",
        ],
        "testnet": [
            "testnet.imaginary.cash:50002",
            "testnet.bitcoincash.network:60002",
        ],
        "regtest": [],
    }

    def __init__(
        self,
        network_endpoint: str,
        timeout: float = DEFAULT_SOCKET_TIMEOUT,
        network: Network = Network.main,
    ):
        try:
            assert isinstance(network_endpoint, str)
        except AssertionError:
            raise InvalidEndpointURLProvided(
                f"Provided endpoint '{network_endpoint}' is not a valid URL"
                f" for a Electrum Cash Protocol endpoint"
            )

        if network_endpoint.count(":") != 1:
            raise InvalidEndpointURLProvided(
                f"Provided endpoint '{network_endpoint}' doesn't have hostname and "
                f"port separated by ':'"
            )

        self.hostname, port = network_endpoint.split(":")
        self.port = int(port)

        self.timeout = timeout
        self.network = network
        self.sock: Union[None, socket.socket, ssl.SSLSocket] = None
        self._sock_lock = threading.Lock()
        self._rpc_id = 0

    def _next_rpc_id(self) -> int:
        # Caller must hold self._sock_lock
        self._rpc_id += 1
        return self._rpc_id

    def _close_sock_locked(self) -> None:
        # Caller must hold self._sock_lock
        old_sock = self.sock
        self.sock = None
        if old_sock is not None:
            try:
                old_sock.close()
            except OSError:
                pass

    def connect(self) -> None:
        """Open a TLS connection and complete the Electrum handshake if not already connected."""
        with self._sock_lock:
            if self.sock is None:
                self.sock = handshake(self.hostname, self.port, self.timeout)

    def disconnect(self) -> None:
        """Close the active socket connection if open."""
        with self._sock_lock:
            self._close_sock_locked()

    def close(self) -> None:
        """Alias for :meth:`disconnect`."""
        self.disconnect()

    def __enter__(self) -> FulcrumProtocolAPI:
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.disconnect()

    def send_rpc(
        self,
        method: str,
        params: Optional[list[Any]] = None,
        *args,
        request_id: Optional[Union[int, str]] = None,
        **kwargs,
    ) -> Any:
        """Send an Electrum JSON-RPC 2.0 request over the managed TLS socket.

        Thread-safe: acquires the internal socket lock so send and receive are atomic.
        Automatically connects on first use and reconnects once on EOF (``ConnectTimeout``).

        :param method: Electrum JSON-RPC method name (e.g. ``"blockchain.headers.get_tip"``).
            Subscription methods (``*.subscribe``) are rejected.
        :param params: Optional positional RPC parameter list.
        :param request_id: Optional explicit JSON-RPC ``id`` (``int`` or ``str``). When
            omitted (``None``), a per-client monotonically increasing integer ID is used.
        :returns: The parsed JSON-RPC ``result`` value.
        """
        if not isinstance(method, str):
            raise TypeError(f"method must be a str, got {type(method).__name__}")
        if not method:
            raise ValueError("method cannot be empty")
        if method.endswith(".subscribe"):
            # The server pushes notifications for a subscription on the same
            # socket, which would be read as the replies of later requests.
            raise ValueError(
                f"send_rpc cannot send subscription method {method!r}: "
                f"notifications would desync the shared socket"
            )
        if params is not None and not isinstance(params, list):
            raise TypeError(
                f"params must be a list or None, got {type(params).__name__}"
            )
        if request_id is not None and (
            isinstance(request_id, bool) or not isinstance(request_id, (int, str))
        ):
            raise TypeError(
                f"request_id must be an int, str, or None, got {type(request_id).__name__}"
            )
        rpc_params = [] if params is None else params
        with self._sock_lock:
            if self.sock is None:
                self.sock = handshake(self.hostname, self.port, self.timeout)
            req_id = self._next_rpc_id() if request_id is None else request_id
            try:
                return send_json_rpc_payload(
                    self.sock,
                    method,
                    rpc_params,
                    *args,
                    request_id=req_id,
                    **kwargs,
                )
            except ConnectTimeout:
                self._close_sock_locked()
                self.sock = handshake(self.hostname, self.port, self.timeout)
                retry_req_id = self._next_rpc_id() if request_id is None else request_id
                try:
                    return send_json_rpc_payload(
                        self.sock,
                        method,
                        rpc_params,
                        *args,
                        request_id=retry_req_id,
                        **kwargs,
                    )
                except (ConnectTimeout, OSError, ContentDecodingError, ValueError):
                    self._close_sock_locked()
                    raise
            except (OSError, ContentDecodingError, ValueError):
                # Transport, framing, or decode error: the stream may be out of
                # sync or broken, so the connection cannot be reused.
                self._close_sock_locked()
                raise

    def _send_rpc(self, method: str, params: list[Any], *args, **kwargs) -> Any:
        """Send JSON-RPC with lock - ensures send+receive is atomic."""
        return self.send_rpc(method, params, *args, **kwargs)

    @classmethod
    def get_default_endpoints(cls, network: NetworkStr) -> list[str]:
        return cls.DEFAULT_ENDPOINTS[network]

    def get_blockheight(self, *args, **kwargs) -> int:
        result = self._send_rpc("blockchain.headers.get_tip", [], *args, **kwargs)
        return result["height"]

    def get_balance(self, address: str, *args, **kwargs) -> int:
        result = self._send_rpc(
            "blockchain.address.get_balance", [address], *args, **kwargs
        )
        return result["confirmed"] + result["unconfirmed"]

    def get_transactions(self, address: str, *args, **kwargs) -> list[str]:
        result = self._send_rpc(
            "blockchain.address.get_history", [address], *args, **kwargs
        )
        transactions = [(tx["tx_hash"], tx["height"]) for tx in result]
        # sort by block height
        transactions.sort(key=lambda x: x[1])
        transactions = [_[0] for _ in transactions][::-1]
        return transactions

    def get_transaction(self, txid: str, *args, **kwargs) -> Transaction:
        result = self.get_raw_transaction(txid, *args, **kwargs)
        blockheight = self.get_blockheight()

        confirmations = result.get("confirmations", 0)
        if confirmations == 0:
            tx_blockheight = None
        else:
            tx_blockheight = blockheight - result["confirmations"] + 1

        tx_data = {"vin": [], "vout": []}

        for vx in ["vin", "vout"]:
            for txout in result[vx]:
                if vx == "vin":
                    txout = self._get_raw_tx_out(txout["txid"], txout["vout"])
                addr = None
                if (
                    "addresses" in txout["scriptPubKey"]
                    and txout["scriptPubKey"]["addresses"] is not None
                ):
                    addr = txout["scriptPubKey"]["addresses"][0]

                category_id = None
                nft_capability = None
                nft_commitment = None
                token_amount = None
                if "tokenData" in txout:
                    token_data = txout["tokenData"]
                    category_id = token_data["category"]
                    token_amount = int(token_data["amount"]) or None
                    if "nft" in token_data:
                        nft_capability = token_data["nft"]["capability"]
                        nft_commitment = (
                            bytes.fromhex(token_data["nft"]["commitment"]) or None
                        )
                # convert to Decimal again as json doesn't convert 0 value
                # that happens in OP_RETRUN
                part = TxPart(
                    addr,
                    int(
                        (
                            Decimal(txout["value"]) * BCH_TO_SAT_MULTIPLIER
                        ).to_integral_value()
                    ),
                    category_id,
                    nft_capability,
                    nft_commitment,
                    token_amount,
                    asm=txout["scriptPubKey"]["asm"],
                )
                tx_data[vx].append(part)

        value_in = sum([x.amount for x in tx_data["vin"]])
        value_out = sum([x.amount for x in tx_data["vout"]])
        value_fee = value_in - value_out

        tx = Transaction(
            result["txid"],
            tx_blockheight,
            value_in,
            value_out,
            value_fee,
        )

        tx.inputs = tx_data["vin"]
        tx.outputs = tx_data["vout"]

        return tx

    def _get_raw_tx_out(
        self, txid: str, txindex: int, *args, **kwargs
    ) -> dict[str, Any]:
        result = self.get_raw_transaction(txid, *args, **kwargs)

        for vout in result["vout"]:
            if vout["n"] == txindex:
                return vout
        raise DataNotFound(f"Transaction {txid=} doesn't have {txindex=}")

    def get_tx_amount(self, txid: str, txindex: int, *args, **kwargs) -> int:
        result = self.get_raw_transaction(txid, *args, **kwargs)

        for vout in result["vout"]:
            if vout["n"] == txindex:
                # convert to Decimal again as json doesn't convert 0 value
                # that happens in OP_RETRUN
                sats = int(
                    (Decimal(vout["value"]) * BCH_TO_SAT_MULTIPLIER).to_integral_value()
                )
                return sats
        raise DataNotFound(f"Transaction {txid=} doesn't have {txindex=}")

    @staticmethod
    def _parse_unspents(
        result: list[dict[str, Any]], blockheight: int, script_hex: str
    ) -> list[Unspent]:
        unspents = []
        for utxo in result:
            confirmations = (
                0 if utxo["height"] <= 0 else max(0, blockheight - utxo["height"] + 1)
            )
            token_data = utxo.get("token_data") or {}
            token_category = token_data.get("category", None)
            nft = token_data.get("nft", None)
            if nft is None:
                nft_commitment = None
                nft_capability = None
            else:
                nft_commitment = bytes.fromhex(nft["commitment"])
                nft_capability = nft["capability"]
            token_amount = int(token_data.get("amount", "0"))
            unspents.append(
                Unspent(
                    int(utxo["value"]),
                    confirmations,
                    script_hex,
                    utxo["tx_hash"],
                    utxo["tx_pos"],
                    token_category,
                    nft_capability,
                    nft_commitment or None,  # b"" is None
                    token_amount or None,  # 0 amount is None
                )
            )
        return unspents

    def get_unspent(self, address: str, *args, **kwargs) -> list[Unspent]:
        script_hex = Address.from_string(address).scriptcode.hex()
        result = self._send_rpc(
            "blockchain.address.listunspent",
            [address, "include_tokens"],
            *args,
            **kwargs,
        )
        if not isinstance(result, list):
            raise InvalidEndpointResponse(
                f"Expected list from blockchain.address.listunspent, "
                f"got {type(result).__name__}"
            )
        if not result:
            return []
        blockheight = self.get_blockheight()
        return self._parse_unspents(result, blockheight, script_hex)

    def get_unspent_by_scripthash(
        self, scripthash: str, script: str, *args, **kwargs
    ) -> list[Unspent]:
        """Return unspent outputs for an Electrum scripthash (reversed SHA-256 of locking bytecode).

        :param scripthash: 64-character hex Electrum scripthash.
        :param script: Hex locking bytecode (without CashToken prefix) matching
            ``scripthash``, set as ``Unspent.script`` on the returned outputs.
        :returns: List of unspent outputs (including CashTokens).
        """
        if not isinstance(scripthash, str):
            raise TypeError(
                f"scripthash must be a 64-character hex string, got {type(scripthash).__name__}"
            )
        if len(scripthash) != 64 or not _HEX_RE.fullmatch(scripthash):
            raise ValueError(
                f"scripthash must be a 64-character hex string, got {scripthash!r}"
            )
        if not isinstance(script, str):
            raise TypeError(
                f"script must be a non-empty even-length hex string, got {type(script).__name__}"
            )
        if not script or len(script) % 2 != 0 or not _HEX_RE.fullmatch(script):
            raise ValueError(
                f"script must be a non-empty even-length hex string, got {script!r}"
            )
        normalized_scripthash = scripthash.lower()
        expected_scripthash = sha256(bytes.fromhex(script))[::-1].hex()
        if expected_scripthash != normalized_scripthash:
            raise ValueError(
                f"script hashes to {expected_scripthash}, does not match "
                f"scripthash {normalized_scripthash}"
            )
        result = self._send_rpc(
            "blockchain.scripthash.listunspent",
            [normalized_scripthash, "include_tokens"],
            *args,
            **kwargs,
        )
        if not isinstance(result, list):
            raise InvalidEndpointResponse(
                f"Expected list from blockchain.scripthash.listunspent, "
                f"got {type(result).__name__}"
            )
        if not result:
            return []
        blockheight = self.get_blockheight()
        return self._parse_unspents(result, blockheight, script.lower())

    def get_unspent_for_locking_bytecode(
        self, locking_bytecode: Union[bytes, bytearray, str], *args, **kwargs
    ) -> list[Unspent]:
        """Return unspent outputs for an arbitrary locking bytecode (e.g. P2S contracts).

        :param locking_bytecode: Raw locking script bytes/bytearray or hex string
            (without CashToken prefix).
        :returns: List of unspent outputs (including CashTokens), with ``Unspent.script``
            populated with the lowercase hex locking bytecode.
        """
        if isinstance(locking_bytecode, (bytes, bytearray)):
            script_bytes = bytes(locking_bytecode)
        elif isinstance(locking_bytecode, str):
            if len(locking_bytecode) % 2 != 0 or not _HEX_RE.fullmatch(
                locking_bytecode
            ):
                raise ValueError(
                    f"locking_bytecode must be an even-length hex string, got {locking_bytecode!r}"
                )
            script_bytes = bytes.fromhex(locking_bytecode)
        else:
            raise TypeError(
                f"locking_bytecode must be bytes, bytearray, or hex str, got {type(locking_bytecode).__name__}"
            )
        if not script_bytes:
            raise ValueError("locking_bytecode cannot be empty")
        scripthash = sha256(script_bytes)[::-1].hex()
        return self.get_unspent_by_scripthash(
            scripthash, script_bytes.hex(), *args, **kwargs
        )

    @overload
    def get_raw_transaction(
        self, txid: str, *args, verbose: Literal[True] = True, **kwargs
    ) -> dict[str, Any]: ...

    @overload
    def get_raw_transaction(
        self, txid: str, *args, verbose: Literal[False], **kwargs
    ) -> str: ...

    @overload
    def get_raw_transaction(
        self, txid: str, *args, verbose: bool = True, **kwargs
    ) -> Union[dict[str, Any], str]: ...

    def get_raw_transaction(  # pyright: ignore[reportIncompatibleMethodOverride]
        self, txid: str, *args, verbose: bool = True, **kwargs
    ) -> Union[dict[str, Any], str]:
        """Return transaction details (``verbose=True``) or raw transaction hex (``verbose=False``).

        :param txid: Transaction ID hex string.
        :param verbose: If ``True`` (default), return decoded transaction dict; if ``False``,
            return raw transaction hex string.
        """
        if not isinstance(verbose, bool):
            raise TypeError(f"verbose must be a bool, got {type(verbose).__name__}")
        result = self._send_rpc(
            "blockchain.transaction.get", [txid, verbose], *args, **kwargs
        )
        if verbose:
            return typing.cast(dict[str, Any], result)
        return typing.cast(str, result)

    def get_cashtoken_addresses(
        self,
        category_id: str,
        nft_capability: Optional[NFTCapability] = None,
        nft_commitment: Optional[bytes] = None,
        has_token: bool = False,
        *args,
        **kwargs,
    ) -> set[str]:
        raise NotImplementedError(
            "FulcrumProtocolAPI does not support querying addresses by token category"
        )

    def broadcast_tx(self, tx_hex: str, *args, **kwargs) -> bool:  # pragma: no cover
        self._send_rpc("blockchain.transaction.broadcast", [tx_hex], *args, **kwargs)
        return True

    def subscribe_address(
        self, address: str, callback: Callable[[str, str | None], None], *args, **kwargs
    ) -> SubscriptionHandle:
        """
        Subscribe to an address and receive real-time notifications.
        :param address: Address to subscribe to.
        :param callback: Function to call with (address, status_hash) on update.
        :return: A SubscriptionHandle object for managing the subscription.

        Note: connection errors during handshake propagate directly to the caller.
        """
        # Create a new socket for subscription
        sub_sock = handshake(self.hostname, self.port, self.timeout)
        sub_sock.settimeout(None)  # set to blocking mode for subscription
        stop_event = threading.Event()

        def listen():
            try:
                # Send subscription request
                payload = {
                    "method": "blockchain.address.subscribe",
                    "params": [address],
                    "jsonrpc": "2.0",
                    "id": "bitcash-sub",
                }
                sub_sock.sendall(json.dumps(payload).encode() + b"\n")
                buffer = b""
                while not stop_event.is_set():
                    chunk = sub_sock.recv(4096)
                    if not chunk:
                        raise ConnectionError("Connection closed by the server")
                    buffer += chunk
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        if not line:
                            continue
                        msg = json.loads(line.decode())
                        # Initial response or notification
                        if (
                            msg.get("method") == "blockchain.address.subscribe"
                            or msg.get("id") == "bitcash-sub"
                        ):
                            status = (
                                msg.get("params", [None, None])[1]
                                if "method" in msg
                                else msg.get("result")
                            )
                            callback(address, status)
                    # what is left is a single, still incomplete, message
                    if len(buffer) > MAX_SUBSCRIPTION_MESSAGE_SIZE:
                        raise ValueError(
                            "Message is larger than "
                            f"{MAX_SUBSCRIPTION_MESSAGE_SIZE} bytes"
                        )
            except (OSError, ValueError) as e:
                if not stop_event.is_set():
                    callback(address, f"error: {str(e)}")
            finally:
                try:
                    sub_sock.close()
                except Exception:
                    pass
                if stop_event.is_set():
                    # Notify that subscription has ended (clean stop only)
                    callback(address, "unsubscribed")

        thread = threading.Thread(target=listen, daemon=True)
        thread.start()

        def stop_subscription():
            stop_event.set()
            try:
                sub_sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass

        return SubscriptionHandle(stop_subscription)
