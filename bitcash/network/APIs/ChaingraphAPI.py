from __future__ import annotations

from typing import Any, Callable, Iterator, Optional
from bitcash.network.http import session
from bitcash.exceptions import (
    InvalidEndpointURLProvided,
    InvalidEndpointResponse,
    DataNotFound,
)
from bitcash.network.APIs import BaseAPI, SubscriptionHandle
from bitcash.network.meta import Unspent
from bitcash.network.transaction import Transaction, TxPart
from bitcash.cashaddress import Address
from bitcash.types import NFTCapability, Network, NetworkStr

CASHTOKEN_ADDRESSES_PAGE_SIZE = 1000
UNSPENT_PAGE_SIZE = 1000
TRANSACTIONS_PAGE_SIZE = 1000

# Keyset pagination over outputs. Rows are ordered by a unique key and every
# page starts after the last row of the previous one, so outputs created or
# spent between two requests cannot shift rows across a page boundary.
# output_index is deliberately the leading sort key: ordering by the primary
# key (transaction_hash, output_index) makes Postgres walk that whole index
# once a cursor is set, which runs into the server's statement timeout.
PAGE_VARIABLES = "$limit: Int!, $after_index: bigint!, $after_hash: bytea!"
PAGE_CURSOR = """
      _and: [
        {
          _or: [
            { output_index: { _gt: $after_index } }
            {
              output_index: { _eq: $after_index }
              transaction_hash: { _gt: $after_hash }
            }
          ]
        }
      ]"""
PAGE_ARGUMENTS = """
    order_by: [{ output_index: asc }, { transaction_hash: asc }]
    limit: $limit"""
# sorts before every output
PAGE_START = {"after_index": "-1", "after_hash": "\\x"}

# Sort height of transactions that are not in a block yet
UNCONFIRMED_HEIGHT = float("inf")


class ChaingraphAPI(BaseAPI):
    """ChaingraphAPI API, chaingraph.cash

    :param network_endpoint: The url for the network endpoint
    :param node_like: node name to match for with "_like" string comparison expression
    """

    def __init__(
        self,
        network_endpoint: str,
        node_like: Optional[str] = None,
        network: Network = Network.main,
    ):
        try:
            assert isinstance(network_endpoint, str)
        except AssertionError:
            raise InvalidEndpointURLProvided(
                f"Provided endpoint '{network_endpoint}' is not a valid URL"
                f" for a Chaingraph-based endpoint"
            )

        self.network_endpoint = network_endpoint
        if node_like is None:
            self.node_like = "%"
        else:
            self.node_like = node_like
        self.network = network

    # Default endpoints to use for this interface
    DEFAULT_ENDPOINTS = {
        "mainnet": [
            ("https://demo.chaingraph.cash/v1/graphql", "%mainnet"),
            ("https://gql.chaingraph.pat.mn/v1/graphql", "%mainnet"),
        ],
        "testnet": [
            ("https://demo.chaingraph.cash/v1/graphql", "%testnet"),
            ("https://gql.chaingraph.pat.mn/v1/graphql", "%testnet"),
        ],
        "regtest": [],
    }

    def send_request(
        self, json_request: dict[str, Any], *args, **kwargs
    ) -> dict[str, Any]:
        """Send json request and return receiving json"""
        r = session.post(self.network_endpoint, json=json_request, *args, **kwargs)
        r.raise_for_status()
        json = r.json()
        if "errors" in json:
            raise InvalidEndpointResponse(json)
        return json

    def paginate(
        self,
        query: str,
        variables: dict[str, Any],
        root: str,
        page_size: int,
        *args,
        **kwargs,
    ) -> Iterator[dict[str, Any]]:
        """Yield the data of each page of a keyset paginated query

        The query must use ``PAGE_VARIABLES``, ``PAGE_CURSOR`` and
        ``PAGE_ARGUMENTS`` on ``root``, and select ``output_index`` and
        ``transaction_hash``.
        """
        variables = {**variables, **PAGE_START, "limit": page_size}
        while True:
            data = self.send_request(
                {"query": query, "variables": variables}, *args, **kwargs
            )["data"]
            yield data
            rows = data[root]
            if len(rows) < page_size:
                return
            variables["after_index"] = rows[-1]["output_index"]
            variables["after_hash"] = rows[-1]["transaction_hash"]

    @classmethod
    def get_default_endpoints(cls, network: NetworkStr) -> list[str]:
        return cls.DEFAULT_ENDPOINTS[network]

    def get_blockheight(self, *args, **kwargs) -> int:
        json_request = {
            "query": """
query GetBlockheight($node: String!) {
  block(
    limit: 1
    order_by: { height: desc }
    where: { accepted_by: { node: { name: { _like: $node } } } }
  ) {
    height
  }
}
""",
            "variables": {
                "node": self.node_like,
            },
        }
        json = self.send_request(json_request, *args, **kwargs)
        block = json["data"]["block"]
        if not block:
            # No blocks returned means the node hasn't indexed any blocks yet.
            # Return 0 so NetworkAPI's endpoint selection skips this endpoint.
            return 0
        return int(block[0]["height"])

    def get_balance(self, address: str, *args, **kwargs) -> int:
        json_request = {
            "query": """
query GetUTXO($lb: _text, $node: String!) {
  search_output(
    args: { locking_bytecode_hex: $lb }
    where: {
      _not: { spent_by: {} }
      _or: [
        {
          transaction: {
            node_validations: { node: { name: { _like: $node } } }
          }
        }
        {
          transaction: {
            block_inclusions: {
              block: { accepted_by: { node: { name: { _like: $node } } } }
            }
          }
        }
      ]
    }
  ) {
    value_satoshis
  }
}
""",
            "variables": {
                "lb": f"{{{Address.from_string(address).scriptcode.hex()}}}",
                "node": self.node_like,
            },
        }
        json = self.send_request(json_request, *args, **kwargs)
        data = json["data"]["search_output"]
        return sum([int(_["value_satoshis"]) for _ in data])

    def get_transactions(self, address: str, *args, **kwargs) -> list[str]:
        query = (
            "query GetOutputs($lb: _text!, $node: String!, "
            + PAGE_VARIABLES
            + """) {
  search_output(
    args: { locking_bytecode_hex: $lb }
    where: {
      _or: [
        {
          transaction: {
            node_validations: { node: { name: { _like: $node } } }
          }
        }
        {
          transaction: {
            block_inclusions: {
              block: { accepted_by: { node: { name: { _like: $node } } } }
            }
          }
        }
      ]"""
            + PAGE_CURSOR
            + """
    }"""
            + PAGE_ARGUMENTS
            + """
  ) {
    transaction_hash
    output_index
    transaction {
      block_inclusions {
        block {
          height
        }
      }
    }
    spent_by {
      transaction {
        hash
        block_inclusions {
          block {
            height
          }
        }
      }
    }
  }
}
"""
        )
        variables: dict[str, Any] = {
            "lb": f"{{{Address.from_string(address).scriptcode.hex()}}}",
            "node": self.node_like,
        }
        transactions = []
        for data in self.paginate(
            query, variables, "search_output", TRANSACTIONS_PAGE_SIZE, *args, **kwargs
        ):
            for output in data["search_output"]:
                # outputs
                block_inclusions = output["transaction"]["block_inclusions"]
                if len(block_inclusions) == 0:
                    # only needed to sort transactions
                    height = UNCONFIRMED_HEIGHT
                else:
                    height = int(block_inclusions[0]["block"]["height"])
                transactions.append((output["transaction_hash"][2:], height))
                # inputs
                if len(output["spent_by"]) == 0:
                    # unspent
                    continue
                input_ = output["spent_by"][0]["transaction"]
                block_inclusions = input_["block_inclusions"]
                if len(block_inclusions) == 0:
                    height = UNCONFIRMED_HEIGHT
                else:
                    height = int(block_inclusions[0]["block"]["height"])
                transactions.append((input_["hash"][2:], height))
        # sort by block height
        transactions.sort(key=lambda x: x[1])
        transactions = [_[0] for _ in transactions][::-1]
        # remove duplicates, when address pays itself, spending tx and locking
        # tx are same transactions
        transactions = list(dict.fromkeys(transactions))
        return transactions

    def get_transaction(self, txid: str, *args, **kwargs) -> Transaction:
        response = self.get_raw_transaction(txid, *args, **kwargs)

        block_inclusions = response["block_inclusions"]
        if len(block_inclusions) == 0:
            height = None
        else:
            height = int(block_inclusions[0]["block"]["height"])

        tx = Transaction(
            response["hash"][2:],
            height,
            int(response["input_value_satoshis"]),
            int(response["output_value_satoshis"]),
            int(response["fee_satoshis"]),
        )

        for part_name in ["inputs", "outputs"]:
            for txpart in response[part_name]:
                sats = int(txpart["value_satoshis"])
                data_hex = txpart[
                    "{}locking_bytecode".format("un" if part_name == "inputs" else "")
                ][2:]
                # switching to outpoint for inputs
                if part_name == "inputs":
                    txpart = txpart["outpoint"]
                try:
                    scriptcode = bytes.fromhex(txpart["locking_bytecode"][2:])
                    cashaddress = Address.from_script(
                        scriptcode, self.network
                    ).cash_address()
                except ValueError:
                    cashaddress = None
                part = TxPart(cashaddress, sats, data_hex=data_hex)
                # adding token data
                token_category = txpart["token_category"]
                if token_category:
                    part.category_id = token_category[2:]
                part.nft_capability = txpart["nonfungible_token_capability"]
                nft_commitment = txpart["nonfungible_token_commitment"]
                if nft_commitment:
                    part.nft_commitment = bytes.fromhex(nft_commitment[2:]) or None
                token_amount = txpart["fungible_token_amount"]
                if token_amount:
                    part.token_amount = int(token_amount) or None
                # adding to transaction
                if part_name == "inputs":
                    tx.add_input(part)
                else:
                    tx.add_output(part)

        return tx

    def get_tx_amount(self, txid: str, txindex: int, *args, **kwargs) -> int:
        json_request = {
            "query": """
query GetOutput($tx: bytea!, $txind: bigint!, $node: String!) {
  output(
    where: {
      transaction_hash: { _eq: $tx }
      output_index: { _eq: $txind }
      _or: [
        {
          transaction: {
            block_inclusions: {
              block: { accepted_by: { node: { name: { _like: $node } } } }
            }
          }
        }
        {
          transaction: {
            node_validations: { node: { name: { _like: $node } } }
          }
        }
      ]
    }
  ) {
    value_satoshis
  }
}
""",
            "variables": {"tx": f"\\x{txid}", "txind": txindex, "node": self.node_like},
        }
        json = self.send_request(json_request, *args, **kwargs)
        if len(json["data"]["output"]) == 0:
            raise DataNotFound(f"Output {txid}:{txindex} does not exist")
        return int(json["data"]["output"][0]["value_satoshis"])

    def get_unspent(self, address: str, *args, **kwargs) -> list[Unspent]:
        query = (
            "query GetUTXO($lb: _text!, $node: String!, "
            + PAGE_VARIABLES
            + """) {
  block(
    limit: 1
    order_by: { height: desc }
    where: { accepted_by: { node: { name: { _like: $node } } } }
  ) {
    height
  }
  search_output(
    args: { locking_bytecode_hex: $lb }
    where: {
      _not: { spent_by: {} }
      _or: [
        {
          transaction: {
            node_validations: { node: { name: { _like: $node } } }
          }
        }
        {
          transaction: {
            block_inclusions: {
              block: { accepted_by: { node: { name: { _like: $node } } } }
            }
          }
        }
      ]"""
            + PAGE_CURSOR
            + """
    }"""
            + PAGE_ARGUMENTS
            + """
  ) {
    transaction_hash
    output_index
    value_satoshis
    token_category
    fungible_token_amount
    nonfungible_token_capability
    nonfungible_token_commitment
    locking_bytecode
    transaction {
      block_inclusions {
        block {
          height
        }
      }
    }
  }
}
"""
        )
        variables: dict[str, Any] = {
            "lb": f"{{{Address.from_string(address).scriptcode.hex()}}}",
            "node": self.node_like,
        }
        unspents = []
        for data in self.paginate(
            query, variables, "search_output", UNSPENT_PAGE_SIZE, *args, **kwargs
        ):
            # the tip can move between pages, count from this page's tip
            blockheight = int(data["block"][0]["height"])
            for utxo in data["search_output"]:
                block_inclusions = utxo["transaction"]["block_inclusions"]
                if len(block_inclusions) == 0:
                    # unconfirmed
                    confirmations = 0
                else:
                    # an output in a block is confirmed at least once
                    confirmations = max(
                        -int(block_inclusions[0]["block"]["height"]) + blockheight + 1,
                        1,
                    )
                token_category = utxo["token_category"]
                if token_category:
                    token_category = token_category[2:]
                nft_commitment = utxo["nonfungible_token_commitment"]
                if nft_commitment:
                    nft_commitment = bytes.fromhex(nft_commitment[2:]) or None
                token_amount = utxo["fungible_token_amount"]
                if token_amount:
                    token_amount = int(token_amount)
                # add unspent
                unspents.append(
                    Unspent(
                        int(utxo["value_satoshis"]),
                        confirmations,
                        utxo["locking_bytecode"][2:],
                        utxo["transaction_hash"][2:],
                        int(utxo["output_index"]),
                        token_category,
                        utxo["nonfungible_token_capability"],
                        nft_commitment or None,  # b"" is None
                        token_amount or None,  # 0 amount is None
                    )
                )
        return unspents

    def get_raw_transaction(self, txid: str, *args, **kwargs) -> dict[str, Any]:
        json_request = {
            "query": """
query GetTransactionDetails($tx: bytea!, $node: String!) {
  transaction(
    where: {
      hash: { _eq: $tx }
      _or: [
        {
          block_inclusions: {
            block: { accepted_by: { node: { name: { _like: $node } } } }
          }
        }
        { node_validations: { node: { name: { _like: $node } } } }
      ]
    }
  ) {
    hash
    fee_satoshis
    input_value_satoshis
    output_value_satoshis
    block_inclusions {
      block {
        height
      }
    }
    inputs(order_by: { input_index: asc }) {
      value_satoshis
      unlocking_bytecode
      outpoint {
        locking_bytecode
        token_category
        nonfungible_token_capability
        nonfungible_token_commitment
        fungible_token_amount
      }
    }
    outputs(order_by: { output_index: asc }) {
      value_satoshis
      locking_bytecode
      token_category
      nonfungible_token_capability
      nonfungible_token_commitment
      fungible_token_amount
    }
  }
}
""",
            "variables": {"tx": f"\\x{txid}", "node": self.node_like},
        }
        json = self.send_request(json_request, *args, **kwargs)
        if len(json["data"]["transaction"]) == 0:
            raise DataNotFound(f"Transaction {txid} does not exist")
        return json["data"]["transaction"][0]

    def get_cashtoken_addresses(
        self,
        category_id: str,
        nft_capability: Optional[NFTCapability] = None,
        nft_commitment: Optional[bytes] = None,
        has_token: bool = False,
        *args,
        **kwargs,
    ) -> set[str]:
        variables: dict[str, Any] = {
            "category": f"\\x{category_id}",
            "node": self.node_like,
        }

        extra_filters = []
        extra_decls = ""
        if nft_capability is not None:
            extra_filters.append(
                "nonfungible_token_capability: { _eq: $nft_capability }"
            )
            variables["nft_capability"] = nft_capability.name
            extra_decls += ", $nft_capability: enum_nonfungible_token_capability"
        if nft_commitment is not None:
            extra_filters.append("nonfungible_token_commitment: { _eq: $commitment }")
            variables["commitment"] = f"\\x{nft_commitment.hex()}"
            extra_decls += ", $commitment: bytea"
        if has_token:
            extra_filters.append('fungible_token_amount: { _gt: "0" }')

        extra = "\n      " + "\n      ".join(extra_filters) if extra_filters else ""

        query = (
            "query GetCashtokenAddresses"
            "($category: bytea!, $node: String!, "
            + PAGE_VARIABLES
            + extra_decls
            + """) {
  output(
    where: {
      token_category: { _eq: $category }
      _not: { spent_by: {} }"""
            + extra
            + """
      _or: [
        {
          transaction: {
            node_validations: { node: { name: { _like: $node } } }
          }
        }
        {
          transaction: {
            block_inclusions: {
              block: { accepted_by: { node: { name: { _like: $node } } } }
            }
          }
        }
      ]"""
            + PAGE_CURSOR
            + """
    }"""
            + PAGE_ARGUMENTS
            + """
  ) {
    transaction_hash
    output_index
    locking_bytecode
  }
}"""
        )

        addresses: set[str] = set()
        for data in self.paginate(
            query, variables, "output", CASHTOKEN_ADDRESSES_PAGE_SIZE, *args, **kwargs
        ):
            for output in data["output"]:
                try:
                    scriptcode = bytes.fromhex(output["locking_bytecode"][2:])
                    addresses.add(
                        Address.from_script(scriptcode, self.network).cash_address()
                    )
                except ValueError:
                    pass
        return addresses

    def broadcast_tx(self, tx_hex: str, *args, **kwargs) -> bool:  # pragma: no cover
        json_request = {
            "query": """
query GetNodeId($node: String!){
  node (
    where: {name: {_like: $node}}
  ){
    internal_id
  }
}
""",
            "variables": {"node": self.node_like},
        }
        node_ids = self.send_request(json_request, *args, **kwargs)["data"]["node"]

        json_request = {
            "query": """
mutation BroadcastTx($tx_hex: String!, $node: bigint!){
  send_transaction (
    request: { encoded_hex: $tx_hex, node_internal_id:$node}
  ){
    validation_success
    validation_error_message
    transmission_success
    transmission_error_message
  }
}
""",
            "variables": {"tx_hex": tx_hex, "node": None},
        }
        for node_id in [_["internal_id"] for _ in node_ids]:
            json_request["variables"]["node"] = node_id
            json = self.send_request(json_request, *args, **kwargs)["data"][
                "send_transaction"
            ]
            if json["transmission_success"] and json["validation_success"]:
                return True
        return False

    def subscribe_address(
        self, address: str, callback: Callable[[str, str | None], None], *args, **kwargs
    ) -> SubscriptionHandle:
        raise NotImplementedError(
            "ChaingraphAPI does not support address subscriptions at this time."
        )
