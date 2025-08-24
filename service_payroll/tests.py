from decimal import Decimal, ROUND_CEILING


class TaxBracket:
    """Mock TaxBracket object for standalone testing"""
    def __init__(self, id, bracket_name, min_amount, max_amount, tax_rate):
        self.id = id
        self.bracket_name = bracket_name
        self.min_amount = Decimal(str(min_amount))
        self.max_amount = Decimal(str(max_amount)) if max_amount is not None else None
        self.tax_rate = Decimal(str(tax_rate))


# Hardcoded brackets based on your provided table
TAX_BRACKETS = [
    TaxBracket(1, "Slab 0-400000", 0, 400000, 0),
    TaxBracket(2, "Slab 400001-500000", 400001, 500000, 5),
    TaxBracket(3, "Slab 500001-900000", 500001, 900000, 10),
    TaxBracket(4, "Slab 900001-1400000", 900001, 1400000, 15),
    TaxBracket(5, "Slab 1400001-1900000", 1400001, 1900000, 20),
    TaxBracket(6, "Slab 1900001-3900000", 1900001, 3900000, 25),
    TaxBracket(7, "Slab 3900001+", 3900001, None, 30),
]


def calculate_progressive_tax(net_amount):
    bracket_breakdown = []
    total_tax = Decimal('0.00')
    remaining_amount = Decimal(str(net_amount))
    processed_amount = Decimal('0.00')  # Track how much we've processed

    i = 0
    while remaining_amount > 0:
        bracket = TAX_BRACKETS[i]
        min_amt = Decimal(str(bracket.min_amount))
        if i == 0:
            min_amt += Decimal('1.00')
        max_amt = Decimal(str(bracket.max_amount)) if bracket.max_amount is not None else None
        rate = Decimal(str(bracket.tax_rate))

        # Calculate the actual bracket size correctly
        if max_amt is None:
            # Unlimited bracket - tax all remaining amount
            taxable_amount = remaining_amount
        else:
            # Calculate bracket size from the previous processed amount
            bracket_size = (max_amt - min_amt) + Decimal('1.00')
            if remaining_amount > max_amt:
                taxable_amount = bracket_size
            else:
                taxable_amount = remaining_amount

        tax_amount = (taxable_amount * rate / 100).quantize(Decimal('1.'), rounding=ROUND_CEILING)
        total_tax += tax_amount

        print(f"Bracket: {bracket.bracket_name}")
        print(f"Processed so far: {processed_amount}")
        print(f"Bracket size: {bracket_size if max_amt else 'Unlimited'}")
        print(f"Taxable amount: {taxable_amount}")
        print(f"Tax amount: {tax_amount}")
        print(f"Total tax after this slab: {total_tax}")
        print("---")

        bracket_breakdown.append({
            'bracket_id': bracket.id,
            'bracket_name': bracket.bracket_name,
            'min_amount': processed_amount,  # Use actual processed amount
            'max_amount': max_amt,
            'tax_rate': rate,
            'taxable_amount': taxable_amount,
            'tax_amount': tax_amount
        })

        remaining_amount -= taxable_amount
        processed_amount += taxable_amount

        print("Tax")
        print(tax_amount)
        print()
        print("Remaining Amount")
        print(remaining_amount)
        print()
        if max_amt:
            i += 1

    return {
        'total_tax': total_tax,
        'bracket_breakdown': bracket_breakdown
    }


if __name__ == "__main__":
    # Example test run
    net_amount = 5350000  # taxable income
    result = calculate_progressive_tax(net_amount)

    print(f"Net Amount: {net_amount}")
    print(f"Total Tax: {result['total_tax']}")
    print("\nBreakdown:")
    for b in result["bracket_breakdown"]:
        print(
            f"{b['bracket_name']} | Taxable: {b['taxable_amount']} | "
            f"Rate: {b['tax_rate']}% | Tax: {b['tax_amount']}"
        )
