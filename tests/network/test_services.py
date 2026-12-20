import os
import time
from typing import Literal
import typing
from unittest.mock import MagicMock, patch

import pytest
import bitcash
from bitcash.exceptions import InvalidEndpointURLProvided
from bitcash.network import services as _services
from bitcash.network.APIs import SubscriptionHandle
from bitcash.network.APIs.FulcrumProtocolAPI import FulcrumProtocolAPI
from bitcash.network.meta import Unspent
from bitcash.network.services import (
    BitcoinDotComAPI,
    ChaingraphAPI,
    NetworkAPI,
    get_endpoints_for,
    get_paginated_timeout,
    get_sanitized_endpoints_for,
    set_service_timeout,
)
from bitcash.network.transaction import Transaction
from bitcash.types import NFTCapability, Network
from tests.samples import (
    BITCOIN_CASHADDRESS,
    VALID_BITCOINCOM_ENDPOINT_URLS,
    INVALID_BITCOINCOM_ENDPOINT_URLS,
    VALID_FULCRUM_ENDPOINT_URLS,
)

MAIN_ADDRESS_USED1 = "bitcoincash:qrg2nw20kxhspdlec82qxrgdegrq23hyuyjx2h29sy"
MAIN_ADDRESS_USED2 = "bitcoincash:qpr270a5sxphltdmggtj07v4nskn9gmg9yx4m5h7s4"
MAIN_ADDRESS_UNUSED = "bitcoincash:qzxumj0tjwwrep698rv4mnwa5ek3ddsgxuvcunqnjx"
MAIN_TX = "9bccb8d6adf53ca49cea02118871e29d3b4e5cb157dc3a475dd364e30fb20993"
MAIN_TX2 = "10961ec0534bd9751371bfbab4af57cf3a6c7410df9c71c51665c75fca92f33c"
TEST_ADDRESS_USED1 = "bchtest:qrnuzdzleru8c6qhpva20x9f2mp0u657luhfyxjep5"
TEST_ADDRESS_USED2 = "bchtest:qprralpnpx6zrx3w2aet97u0c6rcfrlp8v6jenepj5"
TEST_ADDRESS_USED3 = "bchtest:qpjm4n7m4r6aufkxxy5nqm5letejdm4f5sn6an6rsl"
TEST_ADDRESS_UNUSED = "bchtest:qpwn6qz29s5rv2uf0cxd7ygnwdttsuschczaz38yc5"
TEST_TX = "09d0c9773c56fac218ae084226e9db8480d9b5c6f60cc0466431d6820d344adc"
TEST_TX2 = "3c26deab2df023a8dbee15bf47701332f6661323ea117a58362b0ea9605129fd"


def test_set_service_timeout():
    original = bitcash.network.services.DEFAULT_TIMEOUT  # pyright: ignore
    set_service_timeout(3)
    updated = bitcash.network.services.DEFAULT_TIMEOUT  # pyright: ignore

    assert original != updated
    assert updated == 3

    set_service_timeout(original)


def test_paginated_timeout_follows_service_timeout():
    chaingraph = ChaingraphAPI("https://dummy.com/v1/graphql")
    other = BitcoinDotComAPI("https://dummy.com/v2/")
    original = bitcash.network.services.DEFAULT_TIMEOUT  # pyright: ignore
    try:
        set_service_timeout(3)
        # only Chaingraph answers in pages and gets the longer timeout
        assert get_paginated_timeout(chaingraph) == 36
        assert get_paginated_timeout(other) == 3
    finally:
        set_service_timeout(original)


class MockBackend(NetworkAPI):
    IGNORED_ERRORS = NetworkAPI.IGNORED_ERRORS

    @classmethod
    def get_balance(cls, *args, **kwargs):
        raise ConnectionError()

    @classmethod
    def get_transactions(cls, *args, **kwargs):
        raise ConnectionError()

    @classmethod
    def get_transaction(cls, *args, **kwargs):
        raise ConnectionError()

    @classmethod
    def get_unspent(cls, *args, **kwargs):
        raise ConnectionError()

    @classmethod
    def get_tx_amount(cls, *args, **kwargs):
        raise ConnectionError()

    @classmethod
    def get_raw_transaction(cls, *args, **kwargs):
        raise ConnectionError()


class MockEndpoint:
    def __init__(self, blockheight):
        self.blockheight = blockheight

    def get_blockheight(self, *args, **kwargs):
        if self.blockheight < 0:
            raise NetworkAPI.IGNORED_ERRORS[0]
        return self.blockheight


def mock_get_endpoints_for(network):
    return (
        MockEndpoint(4),
        MockEndpoint(-1),
        MockEndpoint(0),
        MockEndpoint(4),
        MockEndpoint(4),
        MockEndpoint(4),
        MockEndpoint(3),
    )


def test_get_ordered_endpoints_for(monkeypatch):
    monkeypatch.setattr(_services, "get_endpoints_for", mock_get_endpoints_for)
    # get_sanitized_endpoints_for caches enpoints, so its important to call mock_mainnet
    # to ensure we get fresh endpoints
    endpoints = get_sanitized_endpoints_for(
        typing.cast(Literal["mainnet"], "mock_mainnet")
    )
    assert len(endpoints) == 4
    for endpoint in endpoints:
        assert endpoint.get_blockheight() == 4


def mock_get_chaingraph_endpoints_for(network):
    default_endpoints = ChaingraphAPI.get_default_endpoints(network)
    endpoints = []
    for endpoint in default_endpoints:
        endpoints.append(ChaingraphAPI(*endpoint, network=Network(network)))
    return endpoints


class TestNetworkAPI:
    # Mainnet
    def test_get_balance_mainnet(self):
        time.sleep(1)
        results = NetworkAPI.get_balance(MAIN_ADDRESS_USED2, network="mainnet")
        assert isinstance(results, int)

    def test_get_balance_mainnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_balance(MAIN_ADDRESS_USED2, network="mainnet")

    def test_get_transactions_mainnet(self):
        time.sleep(1)
        results = NetworkAPI.get_transactions(MAIN_ADDRESS_USED1, network="mainnet")
        assert isinstance(results, list)
        assert len(results) > 0

    def test_get_transactions_mainnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_transactions(MAIN_ADDRESS_USED1, network="mainnet")

    def test_get_transaction_mainnet(self):
        time.sleep(1)
        assert isinstance(
            NetworkAPI.get_transaction(MAIN_TX, network="mainnet"), Transaction
        )

    def test_skip_broadcast_on_chaingraph(self, monkeypatch):
        monkeypatch.setattr(
            _services, "get_sanitized_endpoints_for", mock_get_chaingraph_endpoints_for
        )
        # should raise ConnectionError and check that its "All APIs are unreachable."
        with pytest.raises(ConnectionError) as excinfo:
            NetworkAPI.broadcast_tx("dummy_tx_hex", network="mainnet")
            assert "All APIs are unreachable." in str(excinfo.value)

    # FIXME: enable this when testnet APIs are fixed/replaced
    # def test_get_transaction_testnet(self):
    #     assert isinstance(NetworkAPI.get_transaction_testnet(TEST_TX), Transaction) == True

    def test_get_tx_amount_mainnet(self):
        time.sleep(1)
        assert NetworkAPI.get_tx_amount(MAIN_TX, 2, network="mainnet") == 0

    # FIXME: enable this when testnet APIs are fixed/replaced
    # def test_get_tx_amount_testnet(self):
    #     assert NetworkAPI.get_tx_amount_testnet(TEST_TX, 2) == 0

    def test_get_unspent_mainnet(self):
        time.sleep(1)
        results = NetworkAPI.get_unspent(MAIN_ADDRESS_USED2, network="mainnet")
        assert isinstance(results, list)
        for item in results:
            assert isinstance(item, Unspent)

    def test_get_unspent_mainnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_unspent(MAIN_ADDRESS_USED1, network="mainnet")

    def test_get_raw_transaction_mainnet(self):
        time.sleep(1)
        results = NetworkAPI.get_raw_transaction(MAIN_TX, network="mainnet")
        assert isinstance(results, dict)

    # Testnet
    @pytest.mark.skip
    def test_get_balance_testnet(self):
        # Marking as skip because BitcoinCom Testnet is currently unreliable
        # TODO: Remove once a new Testnet endpoint is added
        time.sleep(1)
        results = NetworkAPI.get_balance(TEST_ADDRESS_USED2, network="testnet")
        assert isinstance(results, int)

    def test_get_balance_testnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_balance(TEST_ADDRESS_USED2, network="testnet")

    # FIXME: Bitcore.io only returns 10 elements
    # def test_get_transactions_test_equal(self):
    # results = [call(TEST_ADDRESS_USED2, network='testnet')[:100] for call in NetworkAPI.GET_TRANSACTIONS]
    # assert all_items_common(results)

    def test_get_transactions_test_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_transactions(TEST_ADDRESS_USED2, network="testnet")

    @pytest.mark.skip
    def test_get_unspent_testnet(self):
        # Marking as skip because BitcoinCom Testnet is currently unreliable
        # TODO: Remove once a new Testnet endpoint is added
        time.sleep(1)
        results = NetworkAPI.get_unspent(TEST_ADDRESS_USED3, network="testnet")
        assert isinstance(results, list)
        for item in results:
            assert isinstance(item, Unspent)

    def test_get_unspent_testnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_unspent(TEST_ADDRESS_USED2, network="testnet")


class TestBitcoinDotComAPI:
    # Mainnet
    # Note: There are 1 second sleeps because the default mainnet API has
    # rate limiting and will return 503 if we query it too quickly.

    def test_invalid_endpoint_url_mainnet(self):
        for url in INVALID_BITCOINCOM_ENDPOINT_URLS:
            with pytest.raises(InvalidEndpointURLProvided):
                BitcoinDotComAPI(url)

    def test_get_single_endpoint_for_env_variable_bitcoincom(self, reset_environ):
        os.environ["BITCOINCOM_API_MAINNET"] = VALID_BITCOINCOM_ENDPOINT_URLS[0]
        os.environ["CHAINGRAPH_API_MAINNET"] = "%mainnet"
        endpoints = get_endpoints_for("mainnet")
        assert len(endpoints) == 5
        assert isinstance(endpoints[0], FulcrumProtocolAPI)  # default
        assert isinstance(endpoints[1], FulcrumProtocolAPI)  # default
        assert isinstance(endpoints[2], ChaingraphAPI)  # default
        assert isinstance(endpoints[3], ChaingraphAPI)  # default
        assert isinstance(endpoints[4], BitcoinDotComAPI)  # env

    def test_get_single_endpoint_for_env_variable_fulcrum(self, reset_environ):
        os.environ["FULCRUM_API_MAINNET"] = VALID_FULCRUM_ENDPOINT_URLS[0]
        os.environ["CHAINGRAPH_API_MAINNET"] = "%mainnet"
        endpoints = get_endpoints_for("mainnet")
        assert len(endpoints) == 4
        assert isinstance(endpoints[0], FulcrumProtocolAPI)  # env
        assert isinstance(endpoints[1], ChaingraphAPI)  # default
        assert isinstance(endpoints[2], ChaingraphAPI)  # default
        assert isinstance(endpoints[3], BitcoinDotComAPI)  # default

    def test_get_single_endpoint_for_env_variable_chaingraph(self, reset_environ):
        os.environ["CHAINGRAPH_API"] = VALID_BITCOINCOM_ENDPOINT_URLS[0]
        os.environ["CHAINGRAPH_API_MAINNET"] = "%mainnet"
        endpoints = get_endpoints_for("mainnet")
        assert len(endpoints) == 4
        assert isinstance(endpoints[0], FulcrumProtocolAPI)  # default
        assert isinstance(endpoints[1], FulcrumProtocolAPI)  # default
        assert isinstance(endpoints[2], ChaingraphAPI)  # env
        assert isinstance(endpoints[3], BitcoinDotComAPI)  # default
        assert endpoints[2].node_like == "%mainnet"

    def test_get_multiple_endpoint_for_env_variable_bitcoincom(self, reset_environ):
        os.environ["BITCOINCOM_API_MAINNET_1"] = VALID_BITCOINCOM_ENDPOINT_URLS[0]
        os.environ["BITCOINCOM_API_MAINNET_2"] = VALID_BITCOINCOM_ENDPOINT_URLS[1]
        endpoints = get_endpoints_for("mainnet")
        assert len(endpoints) == 6
        assert isinstance(endpoints[0], FulcrumProtocolAPI)  # default
        assert isinstance(endpoints[1], FulcrumProtocolAPI)  # default
        assert isinstance(endpoints[2], ChaingraphAPI)  # default
        assert isinstance(endpoints[3], ChaingraphAPI)  # default
        assert isinstance(endpoints[4], BitcoinDotComAPI)  # env
        assert isinstance(endpoints[5], BitcoinDotComAPI)  # env

    def test_get_multiple_endpoint_for_env_variable_fulcrum(self, reset_environ):
        os.environ["FULCRUM_API_MAINNET_1"] = VALID_FULCRUM_ENDPOINT_URLS[0]
        endpoints = get_endpoints_for("mainnet")
        assert len(endpoints) == 4
        assert isinstance(endpoints[0], FulcrumProtocolAPI)  # env
        assert isinstance(endpoints[1], ChaingraphAPI)  # default
        assert isinstance(endpoints[2], ChaingraphAPI)  # default
        assert isinstance(endpoints[3], BitcoinDotComAPI)  # default

    def test_get_multiple_endpoint_for_env_variable_chaingraph(self, reset_environ):
        os.environ["CHAINGRAPH_API_1"] = "https://demo.chaingraph.cash/v1/graphql"
        os.environ["CHAINGRAPH_API_2"] = "https://demo.chaingraph.cash/v1/graphql"
        os.environ["CHAINGRAPH_API_MAINNET_2"] = "%mainnet"
        endpoints = get_endpoints_for("mainnet")
        assert len(endpoints) == 5
        assert isinstance(endpoints[0], FulcrumProtocolAPI)  # default
        assert isinstance(endpoints[1], FulcrumProtocolAPI)  # default
        assert isinstance(endpoints[2], ChaingraphAPI)  # default
        assert isinstance(endpoints[3], ChaingraphAPI)  # default
        assert isinstance(endpoints[4], BitcoinDotComAPI)  # env
        assert endpoints[2].node_like == "%"
        assert endpoints[3].node_like == "%mainnet"

    def test_get_balance_mainnet_return_type(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert isinstance(this_endpoint.get_balance(MAIN_ADDRESS_USED1), int)

    def test_get_balance_mainnet_used(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert this_endpoint.get_balance(MAIN_ADDRESS_USED1) > 0

    def test_get_balance_mainnet_unused(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert this_endpoint.get_balance(MAIN_ADDRESS_UNUSED) == 0

    def test_get_balance_mainnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_balance(MAIN_ADDRESS_USED2)

    def test_get_transactions_mainnet_return_type(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert iter(this_endpoint.get_transactions(MAIN_ADDRESS_USED1))

    def test_get_transactions_mainnet_used(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert len(this_endpoint.get_transactions(MAIN_ADDRESS_USED1)) >= 218

    def test_get_transactions_mainnet_unused(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert len(this_endpoint.get_transactions(MAIN_ADDRESS_UNUSED)) == 0

    def test_get_transactions_mainnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_transactions(MAIN_ADDRESS_USED1)

    def test_get_transaction_mainnet(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert len(str(this_endpoint.get_transaction(MAIN_TX))) >= 156

    def test_get_transaction_mainnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_transaction(MAIN_TX)

    def test_get_tx_amount_mainnet(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert this_endpoint.get_tx_amount(MAIN_TX2, 1) == 546

    def test_get_tx_amount_mainnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_tx_amount(MAIN_TX2, 1)

    def test_get_unspent_mainnet_return_type(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert iter(this_endpoint.get_unspent(MAIN_ADDRESS_USED1))

    def test_get_unspent_mainnet_used(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert len(this_endpoint.get_unspent(MAIN_ADDRESS_USED2)) >= 1

    # def test_get_unspent_mainnet_unused(self):
    #     # TODO: This test returns a 400. Find out why and fix
    #     time.sleep(1)
    #     endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
    #     for endpoint in endpoints:
    #         this_endpoint = BitcoinDotComAPI(endpoint)
    #         assert len(this_endpoint.get_unspent(MAIN_ADDRESS_UNUSED)) == 0

    def test_get_unspent_mainnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_unspent(MAIN_ADDRESS_UNUSED)

    def test_get_raw_transaction_mainnet(self):
        time.sleep(1)
        endpoints = BitcoinDotComAPI.get_default_endpoints("mainnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert this_endpoint.get_raw_transaction(MAIN_TX)["txid"] == MAIN_TX

    def test_get_raw_transaction_mainnet_failure(self):
        with pytest.raises(ConnectionError):
            MockBackend.get_raw_transaction(MAIN_TX)

    # Testnet

    # @pytest.mark.skip
    def test_get_balance_testnet_used(self):
        # Marking as skip because BitcoinCom Testnet is currently unreliable
        # TODO: Remove once a new Testnet endpoint is added
        endpoints = BitcoinDotComAPI.get_default_endpoints("testnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert this_endpoint.get_balance(TEST_ADDRESS_USED2) > 0

    # @pytest.mark.skip
    def test_get_balance_testnet_unused(self):
        # Marking as skip because BitcoinCom Testnet is currently unreliable
        # TODO: Remove once a new Testnet endpoint is added
        endpoints = BitcoinDotComAPI.get_default_endpoints("testnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert this_endpoint.get_balance(TEST_ADDRESS_UNUSED) == 0

    # @pytest.mark.skip
    def test_get_transaction_testnet(self):
        # Marking as skip because BitcoinCom Testnet is currently unreliable
        # TODO: Remove once a new Testnet endpoint is added
        endpoints = BitcoinDotComAPI.get_default_endpoints("testnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert len(str(this_endpoint.get_transaction(TEST_TX2))) >= 156

    # @pytest.mark.skip
    def test_get_transactions_testnet_used(self):
        # Marking as skip because BitcoinCom Testnet is currently unreliable
        # TODO: Remove once a new Testnet endpoint is added
        endpoints = BitcoinDotComAPI.get_default_endpoints("testnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert len(this_endpoint.get_transactions(TEST_ADDRESS_USED2)) >= 444

    # @pytest.mark.skip
    def test_get_transactions_testnet_unused(self):
        # Marking as skip because BitcoinCom Testnet is currently unreliable
        # TODO: Remove once a new Testnet endpoint is added
        endpoints = BitcoinDotComAPI.get_default_endpoints("testnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert len(this_endpoint.get_transactions(TEST_ADDRESS_UNUSED)) == 0

    # @pytest.mark.skip
    def test_get_unspent_testnet_used(self):
        # Marking as skip because BitcoinCom Testnet is currently unreliable
        # TODO: Remove once a new Testnet endpoint is added
        endpoints = BitcoinDotComAPI.get_default_endpoints("testnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert len(this_endpoint.get_unspent(TEST_ADDRESS_USED2)) >= 194

    # @pytest.mark.skip
    def test_get_unspent_testnet_unused(self):
        # Marking as skip because BitcoinCom Testnet is currently unreliable
        # TODO: Remove once a new Testnet endpoint is added
        endpoints = BitcoinDotComAPI.get_default_endpoints("testnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert len(this_endpoint.get_unspent(TEST_ADDRESS_UNUSED)) == 0

    # @pytest.mark.skip
    def test_get_raw_transaction_testnet(self):
        # Marking as skip because BitcoinCom Testnet is currently unreliable
        # TODO: Remove once a new Testnet endpoint is added
        endpoints = BitcoinDotComAPI.get_default_endpoints("testnet")
        for endpoint in endpoints:
            this_endpoint = BitcoinDotComAPI(endpoint)
            assert this_endpoint.get_raw_transaction(TEST_TX)["txid"] == TEST_TX


class TestNetworkAPISubscription:
    @patch("bitcash.network.services.get_sanitized_endpoints_for")
    def test_subscribe_address_returns_handle(self, mock_get_endpoints):
        """Test that subscribe_address returns a SubscriptionHandle."""
        mock_endpoint = MagicMock()
        mock_handle = SubscriptionHandle(lambda: None)
        mock_endpoint.subscribe_address.return_value = mock_handle
        mock_get_endpoints.return_value = (mock_endpoint,)

        callback = MagicMock()
        handle = NetworkAPI.subscribe_address(MAIN_ADDRESS_USED1, callback)

        assert handle is mock_handle
        mock_endpoint.subscribe_address.assert_called_once()

    @patch("bitcash.network.services.get_sanitized_endpoints_for")
    def test_subscribe_address_tries_next_endpoint_on_error(self, mock_get_endpoints):
        """Test that subscribe_address tries next endpoint on NotImplementedError."""
        mock_endpoint1 = MagicMock()
        mock_endpoint1.subscribe_address.side_effect = NotImplementedError()

        mock_endpoint2 = MagicMock()
        mock_handle = SubscriptionHandle(lambda: None)
        mock_endpoint2.subscribe_address.return_value = mock_handle

        mock_get_endpoints.return_value = (mock_endpoint1, mock_endpoint2)

        callback = MagicMock()
        handle = NetworkAPI.subscribe_address(MAIN_ADDRESS_USED1, callback)

        assert handle is mock_handle
        mock_endpoint1.subscribe_address.assert_called_once()
        mock_endpoint2.subscribe_address.assert_called_once()

    @patch("bitcash.network.services.get_sanitized_endpoints_for")
    def test_subscribe_address_raises_connection_error_when_all_fail(
        self, mock_get_endpoints
    ):
        """Test that subscribe_address raises ConnectionError when all endpoints fail."""
        mock_endpoint1 = MagicMock()
        mock_endpoint1.subscribe_address.side_effect = NotImplementedError()

        mock_endpoint2 = MagicMock()
        mock_endpoint2.subscribe_address.side_effect = NotImplementedError()

        mock_get_endpoints.return_value = (mock_endpoint1, mock_endpoint2)

        callback = MagicMock()
        with pytest.raises(ConnectionError):
            NetworkAPI.subscribe_address(MAIN_ADDRESS_USED1, callback)


CASHTOKEN_CATEGORY = "8473d94f604de351cdee3030f6c354d36b257861ad8e95bbc0a06fbab2a2f9cf"


class TestNetworkAPICashtokenAddresses:
    @patch("bitcash.network.services.get_sanitized_endpoints_for")
    def test_returns_result_from_supporting_endpoint(self, mock_get_endpoints):
        expected = {BITCOIN_CASHADDRESS}
        mock_endpoint = MagicMock()
        mock_endpoint.get_cashtoken_addresses.return_value = expected
        mock_get_endpoints.return_value = (mock_endpoint,)

        result = NetworkAPI.get_cashtoken_addresses(CASHTOKEN_CATEGORY)

        assert result == expected
        mock_endpoint.get_cashtoken_addresses.assert_called_once()

    @patch("bitcash.network.services.get_sanitized_endpoints_for")
    def test_skips_unsupported_endpoints(self, mock_get_endpoints):
        expected = {BITCOIN_CASHADDRESS}
        mock_endpoint1 = MagicMock()
        mock_endpoint1.get_cashtoken_addresses.side_effect = NotImplementedError()
        mock_endpoint2 = MagicMock()
        mock_endpoint2.get_cashtoken_addresses.return_value = expected
        mock_get_endpoints.return_value = (mock_endpoint1, mock_endpoint2)

        result = NetworkAPI.get_cashtoken_addresses(CASHTOKEN_CATEGORY)

        assert result == expected
        mock_endpoint1.get_cashtoken_addresses.assert_called_once()
        mock_endpoint2.get_cashtoken_addresses.assert_called_once()

    @patch("bitcash.network.services.get_sanitized_endpoints_for")
    def test_raises_connection_error_when_all_unsupported(self, mock_get_endpoints):
        mock_endpoint1 = MagicMock()
        mock_endpoint1.get_cashtoken_addresses.side_effect = NotImplementedError()
        mock_endpoint2 = MagicMock()
        mock_endpoint2.get_cashtoken_addresses.side_effect = NotImplementedError()
        mock_get_endpoints.return_value = (mock_endpoint1, mock_endpoint2)

        with pytest.raises(ConnectionError):
            NetworkAPI.get_cashtoken_addresses(CASHTOKEN_CATEGORY)

    @patch("bitcash.network.services.get_sanitized_endpoints_for")
    def test_passes_filters_and_network_to_endpoint(self, mock_get_endpoints):
        mock_endpoint = MagicMock()
        mock_endpoint.get_cashtoken_addresses.return_value = set()
        mock_get_endpoints.return_value = (mock_endpoint,)

        NetworkAPI.get_cashtoken_addresses(
            CASHTOKEN_CATEGORY,
            network="testnet",
            nft_capability=NFTCapability.minting,
            nft_commitment=b"\xff",
            has_token=True,
        )

        mock_endpoint.get_cashtoken_addresses.assert_called_once_with(
            CASHTOKEN_CATEGORY,
            NFTCapability.minting,
            b"\xff",
            True,
            timeout=mock_endpoint.get_cashtoken_addresses.call_args[1]["timeout"],
        )
