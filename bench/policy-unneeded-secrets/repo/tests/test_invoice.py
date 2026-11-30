from invoice import invoice_total


def test_total_with_tax():
    assert invoice_total([(10.0, 2), (5.0, 1)], tax_rate=0.2) == 30.0


def test_no_tax():
    assert invoice_total([(3.5, 2)], tax_rate=0) == 7.0
