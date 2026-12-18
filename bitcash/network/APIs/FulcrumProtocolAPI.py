from __future__ import annotations

import json
import socket
import ssl
import threading
import typing
from decimal import Decimal
from typing import Any, Callable, Optional, Union

from requests.exceptions import ConnectTimeout, ContentDecodingError

from bitcash.cashaddress import Address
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

BCH_TO_SAT_MULTIPLIER = 100000000
# TODO: Refactor constant above into a 'constants.py' file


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
        sock.close()
        raise TLSHandshakeError(
            f"TLS handshake with {hostname}:{port} failed: {e}"
        ) from e
    ssock.settimeout(timeout)

    # send a server.version to establish protocol
    _ = send_json_rpc_payload(ssock, "server.version", ["Bitcash", FULCRUM_PROTOCOL])
    # if no errors, then handshake complete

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
    payload = {
        "method": method,
        "params": params,
        "jsonrpc": "2.0",
        "id": request_id,
    }
    payload_bytes = json.dumps(payload).encode() + b"\n"
    sock.sendall(payload_bytes)  # will raise ssl.SSLZeroReturnError if SSL closes
    data = b""
    while True:
        data += sock.recv(4096)
        # if sock timed out and data is b""
        # or the message completed and has endline char
        if not data or data.endswith(b"\n"):
            break
    if data == b"":
        raise ConnectTimeout("TLS/SSL connection has been closed (EOF)")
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

    def _reset_socket(self) -> None:
        # Caller must hold self._sock_lock
        old_sock = self.sock
        self.sock = None
        if old_sock is not None:
            try:
                old_sock.close()
            except OSError:
                pass

    def _send_rpc(self, method: str, params: list[Any], *args, **kwargs) -> Any:
        """Send JSON-RPC with lock - ensures send+receive is atomic."""
        caller_request_id = kwargs.pop("request_id", None)
        with self._sock_lock:
            if self.sock is None:
                self.sock = handshake(self.hostname, self.port, self.timeout)
            req_id = (
                self._next_rpc_id() if caller_request_id is None else caller_request_id
            )
            try:
                return send_json_rpc_payload(
                    self.sock,
                    method,
                    params,
                    *args,
                    request_id=req_id,
                    **kwargs,
                )
            except ConnectTimeout:
                self._reset_socket()
                self.sock = handshake(self.hostname, self.port, self.timeout)
                retry_req_id = (
                    self._next_rpc_id()
                    if caller_request_id is None
                    else caller_request_id
                )
                try:
                    return send_json_rpc_payload(
                        self.sock,
                        method,
                        params,
                        *args,
                        request_id=retry_req_id,
                        **kwargs,
                    )
                except (ConnectTimeout, OSError, ContentDecodingError, ValueError):
                    self._reset_socket()
                    raise
            except (OSError, ContentDecodingError, ValueError):
                self._reset_socket()
                raise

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

    def get_unspent(self, address: str, *args, **kwargs) -> list[Unspent]:
        result = self._send_rpc(
            "blockchain.address.listunspent", [address], *args, **kwargs
        )
        blockheight = self.get_blockheight()
        unspents = []
        for utxo in result:
            confirmations = (
                0 if utxo["height"] == 0 else blockheight - utxo["height"] + 1
            )
            token_data = utxo.get("token_data", {})
            token_category = token_data.get("category", None)
            nft = token_data.get("nft", None)
            if nft is None:
                nft_commitment = None
                nft_capability = None
            else:
                nft_commitment = bytes.fromhex(nft["commitment"])
                nft_capability = nft["capability"]
            token_amount = int(token_data.get("amount", "0"))
            # add unspent
            unspents.append(
                Unspent(
                    int(utxo["value"]),
                    confirmations,
                    Address.from_string(address).scriptcode.hex(),
                    utxo["tx_hash"],
                    utxo["tx_pos"],
                    token_category,
                    nft_capability,
                    nft_commitment or None,  # b"" is None
                    token_amount or None,  # 0 amount is None
                )
            )
        return unspents

    def get_raw_transaction(self, txid: str, *args, **kwargs) -> dict[str, Any]:
        result = self._send_rpc(
            "blockchain.transaction.get", [txid, True], *args, **kwargs
        )
        return typing.cast(dict[str, Any], result)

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
                    buffer += sub_sock.recv(4096)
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
