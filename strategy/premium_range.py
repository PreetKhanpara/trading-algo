import os
import sys
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import yaml
from logger import logger
import pandas as pd
from datetime import date, timedelta

class PremiumRangeStrategy:
    """
    Premium Range Options Trading Strategy

    This strategy executes a four-legged options trade based on finding
    options with premiums within specified ranges.

    Strategy Overview:
    1.  **Identify Target Expiry**: Automatically determines the expiry date for the chosen week (e.g., current week).
    2.  **Find Sell Legs**: Scans for a Call and a Put option with premiums in the 'sell' range (e.g., 30-35).
    3.  **Find Buy Legs**: Scans for a Call and a Put option with premiums in the 'buy' range (e.g., 2-3) for hedging.
    4.  **Execute**: Places four market orders for the identified options.
    """

    def __init__(self, broker, config, order_manager):
        """
        Initializes the PremiumRangeStrategy.

        Args:
            broker: The broker instance for market data and order execution.
            config (dict): A dictionary containing the strategy's configuration parameters.
            order_manager: The order tracking instance.
        """
        logger.info("Initializing Premium Range Strategy...")
        # Assign config values as instance variables
        for k, v in config.items():
            setattr(self, f'strat_var_{k}', v)

        # External dependencies
        self.broker = broker
        self.order_manager = order_manager
        self.config = config

        # Download all instruments from the broker
        self.broker.download_instruments()
        self.instruments_df = self.broker.get_instruments()

        if self.instruments_df is None or self.instruments_df.empty:
            logger.error("Failed to download or retrieve instruments. Exiting.")
            return

        self.target_expiry = self._get_target_expiry_date()
        logger.info(f"Target expiry date identified as: {self.target_expiry}")

        self.target_instruments = self._get_instruments_for_expiry()


    def _get_target_expiry_date(self):
        """
        Determines the target expiry date based on the 'expiry_week' config.

        Returns:
            datetime.date: The calculated target expiry date.
        """
        nfo_instruments = self.instruments_df[self.instruments_df['segment'] == 'NFO-OPT']
        nifty_options = nfo_instruments[nfo_instruments['name'] == self.strat_var_instrument]

        # Get unique expiry dates and sort them
        unique_expiries = sorted(nifty_options['expiry'].unique())

        # Select the expiry date based on the configured week
        expiry_week_index = self.strat_var_expiry_week
        if expiry_week_index < len(unique_expiries):
            # Convert numpy.datetime64 to datetime.date
            target_expiry_np = unique_expiries[expiry_week_index]
            target_expiry_ts = pd.to_datetime(target_expiry_np)
            return target_expiry_ts.date()
        else:
            logger.error(f"Expiry week {expiry_week_index} is out of bounds. Max available is {len(unique_expiries) - 1}.")
            return None

    def _get_instruments_for_expiry(self):
        """
        Filters and returns all instruments for the identified target expiry date.
        """
        if self.target_expiry is None:
            return pd.DataFrame()

        # Pandas DataFrame stores dates as timestamps, so we need to match the date part
        return self.instruments_df[pd.to_datetime(self.instruments_df['expiry']).dt.date == self.target_expiry].copy()


    def _find_option_in_premium_range(self, option_type, premium_range):
        """
        Finds an option of a given type with a premium in the specified range.

        Args:
            option_type (str): 'CE' or 'PE'.
            premium_range (list): A list containing [min_premium, max_premium].

        Returns:
            (dict, float): A tuple containing the instrument details and its premium, or (None, None) if not found.
        """
        min_premium, max_premium = premium_range

        # Filter for the correct option type
        options = self.target_instruments[self.target_instruments['instrument_type'] == option_type]

        # Sort by strike price for a more efficient search
        # For Calls (CE), premium decreases as strike increases (sort descending)
        # For Puts (PE), premium decreases as strike decreases (sort ascending)
        ascending_sort = True if option_type == 'PE' else False
        sorted_options = options.sort_values(by='strike', ascending=ascending_sort)

        logger.info(f"Searching for a {option_type} option with premium between {min_premium} and {max_premium}...")

        for _, instrument in sorted_options.iterrows():
            try:
                symbol = instrument['tradingsymbol']
                exchange = self.strat_var_exchange
                quote = self.broker.get_quote(f"{exchange}:{symbol}")

                if not quote:
                    logger.warning(f"Could not get quote for {symbol}")
                    continue

                ltp = quote[f"{exchange}:{symbol}"]['last_price']
                logger.debug(f"Checking {symbol}: Premium is {ltp}")

                if min_premium <= ltp <= max_premium:
                    logger.info(f"Found matching {option_type} option: {symbol} with premium {ltp}")
                    return instrument.to_dict(), ltp
            except Exception as e:
                logger.error(f"An error occurred while fetching quote for {instrument['tradingsymbol']}: {e}")
                continue

        logger.warning(f"No {option_type} option found with premium between {min_premium} and {max_premium}.")
        return None, None


    def execute(self):
        """
        Executes the main logic of the strategy:
        1. Finds the four options based on premium ranges.
        2. Places the trades if all four are found.
        """
        logger.info("Starting execution of the Premium Range Strategy.")

        if self.target_instruments.empty:
            logger.error("No instruments found for the target expiry. Cannot execute strategy.")
            return

        # Get the premium ranges from the config
        sell_range = self.strat_var_sell_premium_range
        buy_range = self.strat_var_buy_premium_range

        # Find the four legs of the strategy
        sell_call_instrument, sell_call_ltp = self._find_option_in_premium_range('CE', sell_range)
        sell_put_instrument, sell_put_ltp = self._find_option_in_premium_range('PE', sell_range)
        buy_call_instrument, buy_call_ltp = self._find_option_in_premium_range('CE', buy_range)
        buy_put_instrument, buy_put_ltp = self._find_option_in_premium_range('PE', buy_range)

        # Check if all four instruments were found
        if not all([sell_call_instrument, sell_put_instrument, buy_call_instrument, buy_put_instrument]):
            logger.error("Could not find all four required options. Halting strategy execution.")
            return

        logger.info("All four options identified successfully. Preparing to place orders.")
        logger.info(f"  - SELL CALL: {sell_call_instrument['tradingsymbol']} @ {sell_call_ltp}")
        logger.info(f"  - SELL PUT:  {sell_put_instrument['tradingsymbol']} @ {sell_put_ltp}")
        logger.info(f"  - BUY CALL:  {buy_call_instrument['tradingsymbol']} @ {buy_call_ltp}")
        logger.info(f"  - BUY PUT:   {buy_put_instrument['tradingsymbol']} @ {buy_put_ltp}")

        # Place the four orders
        quantity = self.strat_var_quantity
        self._place_order(sell_call_instrument['tradingsymbol'], quantity, "SELL")
        self._place_order(sell_put_instrument['tradingsymbol'], quantity, "SELL")
        self._place_order(buy_call_instrument['tradingsymbol'], quantity, "BUY")
        self._place_order(buy_put_instrument['tradingsymbol'], quantity, "BUY")

        logger.info("Premium Range Strategy execution complete.")


    def _place_order(self, symbol, quantity, transaction_type):
        """
        Places an order through the broker and tracks it.

        Args:
            symbol (str): The trading symbol of the instrument.
            quantity (int): The quantity to trade.
            transaction_type (str): 'BUY' or 'SELL'.
        """
        try:
            logger.info(f"Placing {transaction_type} order for {quantity} of {symbol}...")
            order_id = self.broker.place_order(
                symbol=symbol,
                quantity=quantity,
                price=None,  # Market order
                transaction_type=transaction_type,
                order_type=self.strat_var_order_type,
                variety="REGULAR",
                exchange=self.strat_var_exchange,
                product=self.strat_var_product_type,
                tag="PremiumRange"
            )

            if order_id == -1:
                logger.error(f"Order placement failed for {symbol}.")
                return

            logger.info(f"Order placed successfully for {symbol}. Order ID: {order_id}")

            # Track the order
            from datetime import datetime
            order_details = {
                "order_id": order_id,
                "symbol": symbol,
                "transaction_type": transaction_type,
                "quantity": quantity,
                "price": None,  # Market order
                "timestamp": datetime.now().isoformat(),
            }
            self.order_manager.add_order(order_details)

        except Exception as e:
            logger.error(f"An exception occurred while placing order for {symbol}: {e}")

# =============================================================================
# MAIN SCRIPT EXECUTION
# =============================================================================
if __name__ == "__main__":
    import argparse
    from orders import OrderTracker
    from brokers.zerodha import ZerodhaBroker
    import warnings
    warnings.filterwarnings("ignore")

    # --- Argument Parsing ---
    parser = argparse.ArgumentParser(description="Premium Range Options Trading Strategy")
    parser.add_argument('--config-file', type=str, default="strategy/configs/premium_range.yml",
                        help='Path to the YAML configuration file.')
    args = parser.parse_args()

    # --- Configuration Loading ---
    try:
        with open(args.config_file, 'r') as f:
            config = yaml.safe_load(f)['default']
        logger.info(f"Configuration loaded successfully from {args.config_file}")
    except Exception as e:
        logger.error(f"Error loading configuration file: {e}")
        sys.exit(1)

    # --- Broker and Strategy Initialization ---
    try:
        # Initialize Order Tracker
        order_tracker = OrderTracker()

        # Initialize Broker
        if os.getenv("BROKER_TOTP_ENABLE") == "true":
            logger.info("Using TOTP login flow for Zerodha.")
            broker = ZerodhaBroker(without_totp=False)
        else:
            logger.info("Using manual login flow for Zerodha.")
            broker = ZerodhaBroker(without_totp=True)

        # Initialize Strategy
        strategy = PremiumRangeStrategy(broker, config, order_tracker)

        # --- Strategy Execution ---
        strategy.execute()

    except Exception as e:
        logger.error(f"A fatal error occurred in the main execution block: {e}")
        import traceback
        traceback.print_exc()

    finally:
        logger.info("Script finished.")
