"""Small offline ledger used for the session recovery exercise."""
import argparse
from decimal import Decimal

RATES = {"EUR": Decimal("1.00"), "USD": Decimal("0.92")}


def quote(amount, currency):
    return amount * RATES[currency]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("amount", type=Decimal)
    parser.add_argument("currency", choices=RATES)
    args = parser.parse_args()
    print(quote(args.amount, args.currency))
