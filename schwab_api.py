import json
import time
from datetime import (datetime, timedelta)
from zoneinfo import (ZoneInfo)
import logging
from functools import wraps
from typing import Optional, Dict, Any, Callable

import requests
from requests.adapters import HTTPAdapter
from requests.packages.urllib3.util.retry import Retry
from tzlocal import (get_localzone)

from orders import (find_working_orders, WorkingOrder)
from schwab_auth import (SchwabAuth)

TRADER_API_ROOT = "https://api.schwabapi.com/trader/v1"
MARKETDATA_API_ROOT = "https://api.schwabapi.com/marketdata/v1"

_my_account_number: str | None = None  # Access with get_my_account_number()

# Configure logging
logger = logging.getLogger(__name__)

class ResilientHttpClient:
    """HTTP client with retry logic, exponential backoff, and connection pooling"""

    def __init__(self):
        self.session = None
        self._setup_session()

    def _setup_session(self):
        """Set up requests session with retry strategy and connection pooling"""
        self.session = requests.Session()

        # Define retry strategy
        retry_strategy = Retry(
            total=5,  # Total number of retries
            status_forcelist=[429, 500, 502, 503, 504],  # HTTP status codes to retry on
            allowed_methods=["HEAD", "GET", "PUT", "DELETE", "OPTIONS", "TRACE", "POST"],  # Methods to retry
            backoff_factor=1,  # Exponential backoff factor (1, 2, 4, 8, 16 seconds)
            raise_on_redirect=False,
            raise_on_status=False
        )

        # Create adapters with retry strategy
        adapter = HTTPAdapter(
            max_retries=retry_strategy,
            pool_connections=10,  # Number of connection pools to cache
            pool_maxsize=20,      # Maximum number of connections in each pool
            pool_block=False      # Don't block when pool is full
        )

        # Mount adapters for both HTTP and HTTPS
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)

        # Set connection and read timeouts
        self.session.timeout = (10, 60)  # (connection_timeout, read_timeout)

    def request_with_retry(self, method: str, url: str, max_retries: int = 3,
                          backoff_factor: float = 1.0, **kwargs) -> requests.Response:
        """
        Make HTTP request with custom retry logic for connection errors

        Args:
            method: HTTP method (GET, POST, etc.)
            url: Request URL
            max_retries: Maximum number of retry attempts
            backoff_factor: Factor for exponential backoff
            **kwargs: Additional arguments to pass to requests

        Returns:
            requests.Response object

        Raises:
            requests.exceptions.RequestException: If all retries are exhausted
        """
        last_exception = None

        for attempt in range(max_retries + 1):
            try:
                logger.debug(f"HTTP {method} attempt {attempt + 1}/{max_retries + 1}: {url}")

                # Set timeout if not provided
                if 'timeout' not in kwargs:
                    kwargs['timeout'] = (10, 60)

                response = self.session.request(method, url, **kwargs)

                # Log successful request
                logger.debug(f"HTTP {method} successful: {url} -> {response.status_code}")
                return response

            except (requests.exceptions.ConnectionError,
                   requests.exceptions.Timeout,
                   requests.exceptions.ChunkedEncodingError,
                   ConnectionResetError) as e:
                last_exception = e

                if attempt < max_retries:
                    # Calculate delay with exponential backoff and jitter
                    delay = backoff_factor * (2 ** attempt) + (time.time() % 1)  # Add jitter
                    logger.warning(f"HTTP {method} failed (attempt {attempt + 1}/{max_retries + 1}): {e}. "
                                 f"Retrying in {delay:.2f} seconds...")
                    print(f"Network connection issue detected (WinError 10054 or similar). Retrying in {delay:.2f}s...")
                    time.sleep(delay)
                else:
                    logger.error(f"HTTP {method} failed after {max_retries + 1} attempts: {e}")
                    raise e
            except requests.exceptions.RequestException as e:
                # For other request exceptions, don't retry
                logger.error(f"HTTP {method} request exception: {e}")
                raise e

        # This should never be reached, but just in case
        if last_exception:
            raise last_exception

    def get(self, url: str, **kwargs) -> requests.Response:
        """GET request with retry logic"""
        return self.request_with_retry('GET', url, **kwargs)

    def post(self, url: str, **kwargs) -> requests.Response:
        """POST request with retry logic"""
        return self.request_with_retry('POST', url, **kwargs)

    def delete(self, url: str, **kwargs) -> requests.Response:
        """DELETE request with retry logic"""
        return self.request_with_retry('DELETE', url, **kwargs)

    def close(self):
        """Close the session"""
        if self.session:
            self.session.close()

# Global HTTP client instance
_http_client = ResilientHttpClient()

def handle_api_errors(func: Callable) -> Callable:
    """Decorator to handle API errors consistently"""
    @wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except requests.exceptions.RequestException as e:
            logger.error(f"API request failed in {func.__name__}: {e}")
            # You can customize error handling here based on your needs
            # For now, we'll re-raise the exception
            raise e
        except Exception as e:
            logger.error(f"Unexpected error in {func.__name__}: {e}")
            raise e
    return wrapper

@handle_api_errors
def place_oco_order(schwab_auth: SchwabAuth, order1_instruction: str, order1_symbol: str, order1_shares: int, order1_price: float,
                   order2_instruction: str, order2_symbol: str, order2_shares: int, order2_price: float) -> requests.Response:
    """
    Place an OCO (One-Cancels-Other) order with two child orders.
    
    Args:
        schwab_auth: Authentication object
        order1_instruction: First order instruction ('b' for buy, 's' for sell, etc.)
        order1_symbol: First order symbol
        order1_shares: First order number of shares
        order1_price: First order price
        order2_instruction: Second order instruction
        order2_symbol: Second order symbol  
        order2_shares: Second order number of shares
        order2_price: Second order price
    
    Returns:
        HTTP response from the API
    """
    
    symbol = order1_symbol.upper()
    
    # Delete any existing working orders for this symbol
    delete_working_orders(schwab_auth, symbol)
    
    # Helper function to create a child order
    def create_child_order(instruction: str, shares: int, price: float) -> dict:
        # Convert instruction to standard format
        if instruction.lower() in ['b', 'buy']:
            order_instruction = "BUY"
            order_type = "LIMIT"
        elif instruction.lower() in ['s', 'sell']:
            order_instruction = "SELL"
            order_type = "LIMIT"
        elif instruction.lower() in ['bs']:
            order_instruction = "BUY"
            order_type = "STOP"
        elif instruction.lower() in ['ss']:
            order_instruction = "SELL"
            order_type = "STOP"
        else:
            raise ValueError(f"Invalid instruction: {instruction}")
        
        child_order = {
            "orderType": order_type,
            "session": "NORMAL",
            "duration": "DAY",
            "orderStrategyType": "SINGLE",
            "orderLegCollection": [
                {
                    "orderLegType": "EQUITY",
                    "instruction": order_instruction,
                    "quantity": shares,
                    "quantityType": "SHARES",
                    "instrument": {
                        "symbol": symbol,
                        "assetType": "EQUITY"
                    }
                }
            ]
        }
        
        # Add price information based on order type
        if order_type == "LIMIT":
            child_order["price"] = price
        elif order_type == "STOP":
            child_order["stopPrice"] = price
            child_order["stopType"] = "STANDARD"
        
        return child_order
    
    # Create the OCO order structure
    oco_order = {
        "orderStrategyType": "OCO",
        "childOrderStrategies": [
            create_child_order(order1_instruction, order1_shares, order1_price),
            create_child_order(order2_instruction, order2_shares, order2_price)
        ]
    }
    
    data = json.dumps(oco_order)
    
    headers = schwab_auth.headers()
    headers["Content-Type"] = "application/json"
    
    resp = _http_client.post(f'{TRADER_API_ROOT}/accounts/{get_my_account_number(schwab_auth)}/orders',
                            data=data, headers=headers)
    return resp


def get_my_account_number(schwab_auth: SchwabAuth) -> str:
    global _my_account_number
    if not _my_account_number:
        resp = _http_client.get(f'{TRADER_API_ROOT}/accounts/accountNumbers',
                               headers=schwab_auth.headers())
        if not resp.ok:
            return resp.text if resp.text else "Something went wrong"
        j = json.loads(resp.text)
        _my_account_number = j[0]["hashValue"]

    return _my_account_number

@handle_api_errors
def get_account_balance(schwab_auth: SchwabAuth):
    params = {
        'fields': 'positions',
    }
    resp = _http_client.get(f'{TRADER_API_ROOT}/accounts',
                           params=params, headers=schwab_auth.headers())
    if not resp.ok:
        return resp.text if resp.text else "Something went wrong"
    j = json.loads(resp.text)
    account_balance = j[0]["securitiesAccount"]["currentBalances"]["equity"]
    return account_balance

@handle_api_errors
def place_order(schwab_auth: SchwabAuth, instruction: str, symbol: str, numshares: int,
                limit_or_offset_or_bid_or_ask: float | str | None = None) -> requests.Response:
    """
    instruction is:
        'b' or 'buy' - buy
        's' or 'sell' - sell
        'bs' - buy stop
        'ss' - sell stop
        'bts' - buy trailing stop
        'sts' - sell trailing stop

    limit_or_offset_or_bid_or_ask is:
        a float -- the limit price, unless instruction is 'ts', then it is the offset,
        a string -- 'bid' or 'ask',
        None -- Market order
    """

    symbol = symbol.upper()

    delete_working_orders(schwab_auth, symbol)

    if limit_or_offset_or_bid_or_ask == 'bid' or limit_or_offset_or_bid_or_ask == 'ask':
        # get quote of the symbol to use the current bid/ask
        quotes: dict = get_quotes(symbol, schwab_auth)
        q = quotes[symbol]['quote']
        limit_or_offset = q['bidPrice'] if limit_or_offset_or_bid_or_ask == 'bid' else q['askPrice']
    elif limit_or_offset_or_bid_or_ask:
        limit_or_offset = float(limit_or_offset_or_bid_or_ask)
    else:
        limit_or_offset = None

    order_type = "TRAILING_STOP" if instruction == "bts" or instruction == 'sts' else \
        "STOP" if instruction == 'ss' or instruction == 'bs' else \
            "LIMIT" if limit_or_offset else "MARKET"
    is_trailing_stop = order_type == "TRAILING_STOP"
    is_stop = order_type == "STOP"

    # Just use B or S and the server will automatically know if it is short-related
    instruction = instruction.lower()
    if instruction == 'b' or instruction == 'buy' or instruction == 'bs' or instruction == 'bts':
        instruction = "BUY"
    elif instruction == 's' or instruction == 'sell' or instruction == 'ss' or instruction == 'sts':
        instruction = "SELL"
    else:
        assert False, f'Illegal instruction: {instruction}'


    duration: str = "DAY"

    # Documented session values from https://developer.schwab.com/products/trader-api... are:  ["NORMAL", "AM", "PM", "SEAMLESS"]

    # Determine the trading session based on current Pacific Time
    now_pacific = datetime.now(ZoneInfo("America/Los_Angeles"))
    # time_0400 = datetime.strptime("04:00", "%H:%M").time()
    # time_0625 = datetime.strptime("06:25", "%H:%M").time()
    time_0630 = datetime.strptime("06:30", "%H:%M").time()
    time_1305 = datetime.strptime("13:05", "%H:%M").time()
    # time_1330 = datetime.strptime("13:30", "%H:%M").time()
    # time_1700 = datetime.strptime("17:00", "%H:%M").time()

    if time_0630 <= now_pacific.time() <= time_1305:
        session: str = "NORMAL"
    else:
        session: str = "SEAMLESS"  # requires LIMIT

    # elif now_pacific.time() >= time_0400 and now_pacific.time() <= time_0625:
    #     session: str = "DAY"  // "AM" had error "REJECTED:  An am./p.m. session order can only be submitted as a day order"
    #     duration: str = "GOOD_TILL_CANCEL"
    # elif now_pacific.time() >= time_0625 and now_pacific.time() <= time_0630:
    #     session: str = "NORMAL"
    #     print("Warning:  Order is queued and executed after market open")
    # elif now_pacific.time() >= time_1305 and now_pacific.time() <= time_1700:
    #     session: str = "DAY"  // "AM" had error "REJECTED:  An am./p.m. session order can only be submitted as a day order"
    # else:
    #     session: str = "EXTO"

    data = {
        "orderType": order_type,
        "session": session,
        "duration": duration,
        "orderStrategyType": "SINGLE",
        "orderLegCollection": [
            {
                "orderLegType": 'EQUITY',
                "instruction": instruction,
                "quantity": numshares,
                "quantityType": 'SHARES',
                "instrument": {
                    "symbol": symbol,
                    "assetType": "EQUITY"
                }
            }
        ]
    }

    if is_trailing_stop:
        data["stopPriceLinkBasis"] = 'LAST'
        data["stopPriceLinkType"] = 'VALUE'
        data["stopPriceOffset"] = limit_or_offset
        data["stopType"] = 'STANDARD'
    elif is_stop:
        data["complexOrderStrategyType"] = "NONE"
        data["stopPrice"] = limit_or_offset
    elif limit_or_offset:
        data["complexOrderStrategyType"] = "NONE"
        data["price"] = limit_or_offset

    data = json.dumps(data)  # Must be a string, since the Content-Type is "application/json"

    headers = schwab_auth.headers()
    headers["Content-Type"] = "application/json"  # necessary????
    resp = _http_client.post(f'{TRADER_API_ROOT}/accounts/{get_my_account_number(schwab_auth)}/orders',
                            data=data, headers=headers)
    return resp

@handle_api_errors
def get_quotes(symbols: str, schwab_auth: SchwabAuth) -> dict | None:
    """
    Get quotes for symbols with resilient HTTP handling

    Args:
        symbols: Comma-separated string of symbols
        schwab_auth: Authentication object

    Returns:
        Dictionary of quotes or None if request fails
    """
    params = {
        'symbols': symbols,
        'fields': 'quote,reference'
    }

    try:
        resp = _http_client.get(f'{MARKETDATA_API_ROOT}/quotes',
                               params=params, headers=schwab_auth.headers())
        quotes: dict = json.loads(resp.text) if resp.ok else None

        if not resp.ok:
            logger.warning(f"get_quotes failed with status {resp.status_code}: {resp.text}")

        return quotes
    except Exception as e:
        logger.error(f"get_quotes exception for symbols {symbols}: {e}")
        return None

@handle_api_errors
def get_account_positions(schwab_auth: SchwabAuth) -> requests.Response:
    params = {
        'fields': 'positions',
    }
    resp: requests.Response = _http_client.get(f'{TRADER_API_ROOT}/accounts',
                                              params=params, headers=schwab_auth.headers())
    return resp

@handle_api_errors
def get_transactions(schwab_auth: SchwabAuth, symbol: str, start_date: datetime, end_date: datetime) -> list | None:
    """Return JSON string of transactions"""
    params = {
        'startDate': start_date.astimezone(ZoneInfo('UTC')).strftime('%Y-%m-%dT%H:%M:%S.000Z'),
        # e.g. '2024-10-03T00:00:00.000Z'
        'endDate': end_date.astimezone(ZoneInfo('UTC')).strftime('%Y-%m-%dT%H:%M:%S.000Z'),
        # e.g. '2024-10-03T00:23:59.000Z'
        'symbol': symbol,
        'types': 'TRADE'
    }

    resp = _http_client.get(f"{TRADER_API_ROOT}/accounts/{get_my_account_number(schwab_auth)}/transactions",
                           params=params, headers=schwab_auth.headers())
    transactions: list = json.loads(resp.text) if resp.ok else None
    return transactions

@handle_api_errors
def get_orders(schwab_auth: SchwabAuth, start_date: datetime = None, end_date: datetime = None) -> list | None:
    """Return JSON string of orders"""

    start_date = start_date if start_date else datetime.now(get_localzone()).replace(hour=0, minute=0, second=0)
    end_date = end_date if end_date else datetime.now(get_localzone()).replace(hour=23, minute=59, second=59)
    params = {
        'fromEnteredTime': start_date.astimezone(ZoneInfo('UTC')).strftime('%Y-%m-%dT%H:%M:%S.000Z'),
        # e.g. '2024-10-03T00:00:00.000Z'
        'toEnteredTime': end_date.astimezone(ZoneInfo('UTC')).strftime('%Y-%m-%dT%H:%M:%S.000Z'),
        # e.g. '2024-10-03T00:23:59.000Z'
    }

    resp = _http_client.get(f"{TRADER_API_ROOT}/accounts/{get_my_account_number(schwab_auth)}/orders",
                           params=params, headers=schwab_auth.headers())
    orders: list = json.loads(resp.text) if resp.ok else None
    return orders

@handle_api_errors
def delete_order(schwab_auth: SchwabAuth, order_id: str) -> requests.Response:
    return _http_client.delete(f"{TRADER_API_ROOT}/accounts/{get_my_account_number(schwab_auth)}/orders/{order_id}",
                              headers=schwab_auth.headers())

def delete_working_orders(schwab_auth: SchwabAuth, symbol: str):
    """ Delete working orders for specified symbol that were placed within the past year.  This can be slow. """
    end_date: datetime = datetime.now(get_localzone())
    start_date = end_date - timedelta(days=365)
    working_orders: list[WorkingOrder] = find_working_orders(get_orders(schwab_auth, start_date, end_date), symbol)
    for order in working_orders:
        resp: requests.Response = delete_order(schwab_auth, order.order_id)
        print(
            f"Deleting working order {order.order_id}:  {order.instruction} {order.symbol} {order.shares}... {"OK" if resp.ok else resp.text}")

def show_working_orders(schwab_auth: SchwabAuth):
    """ Show working orders that were placed within the past year.  This can be slow. """
    end_date: datetime = datetime.now(get_localzone())
    start_date = end_date - timedelta(days=1)
    working_orders: list[WorkingOrder] = find_working_orders(get_orders(schwab_auth, start_date, end_date))
    print("Working orders:")
    for order in working_orders:
        print(
            f"  {order.order_id}:  {order.instruction} {order.symbol} {order.shares} @{order.price} {order.orderType}")

def cleanup_http_client():
    """Clean up the HTTP client resources. Call this when shutting down the application."""
    global _http_client
    if _http_client:
        _http_client.close()

# Optional: Add this to handle graceful shutdown
import atexit
atexit.register(cleanup_http_client)
