"""Comprehensive test suite for Statement Parsers, Arithmetic Validator, and Reconciliation Engine."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from mymonee.app import create_app
from mymonee.config import Settings
from mymonee.db.models import Transaction, new_id
from mymonee.statements.extractor import load_pdf_structure
from mymonee.statements.parsers.axis_bank import AxisBankParser
from mymonee.statements.parsers.axis_credit_card import AxisCreditCardParser
from mymonee.statements.parsers.scapia import ScapiaParser
from mymonee.statements.reconciliation import match_statement_transaction
from mymonee.statements.validator import StatementValidator


def _create_text_pdf(text_pages: list[str]) -> bytes:
    """Create in-memory PDF with text on pages."""
    import pymupdf

    doc = pymupdf.open()
    for text in text_pages:
        page = doc.new_page(width=595, height=842)
        page.insert_text((50, 72), text, fontsize=11)
    stream = doc.tobytes()
    doc.close()
    return stream


# --- 1. Scapia Multi-Card Parser Tests ---


def test_scapia_combined_card_parser():
    scapia_text = """
    Scapia Federal Credit Card
    Statement Date: 21 Jul 2026
    Payment Due Date: 08 Aug 2026
    Statement Period: 21 Jun 2026 to 20 Jul 2026
    
    Cards on this statement:
    Visa Credit Card ending in 6402
    RuPay Credit Card ending in 5287
    
    Statement Summary:
    Previous Balance: INR 0.00
    Transactions: INR 34,687.55
    Payments / Refunds: INR -100.64
    Total Amount Due: INR 34,586.91
    Minimum Amount Due: INR 1,729.35
    
    Transaction Details:
    22 Jun 2026 Swiggy Bangalore 450.00
    25 Jun 2026 Amazon India 1,704.00
    10 Jul 2026 Seasons Xprs Hyderabad 1,304.00
    15 Jul 2026 Merchant Refund 100.64 Cr
    """
    pdf_bytes = _create_text_pdf([scapia_text])
    doc_struct = load_pdf_structure(pdf_bytes)

    parser = ScapiaParser()
    assert parser.can_parse(doc_struct) >= 0.5

    result = parser.parse(doc_struct)

    # 1. Multi-card detection: Both Visa and RuPay discovered
    assert len(result.accounts) == 2
    networks = {a.card_network for a in result.accounts}
    assert "VISA" in networks
    assert "RUPAY" in networks
    assert any("6402" in a.masked_identifier for a in result.accounts)
    assert any("5287" in a.masked_identifier for a in result.accounts)

    # 2. Combined Summary extraction
    assert result.summary is not None
    assert result.summary.total_due == 34586.91
    assert result.summary.minimum_due == 1729.35
    assert result.summary.purchases == 34687.55
    assert result.summary.payments == -100.64

    # 3. Transactions extracted
    assert len(result.transactions) == 4

    # 4. Principle 3 Verification: Combined statements MUST NOT guess card attribution!
    for tx in result.transactions:
        assert tx.attribution_status == "UNKNOWN"
        assert tx.statement_account_index is None

    # 5. Arithmetic Validation
    validator = StatementValidator()
    val_report = validator.validate(result)
    assert val_report.status == "VALIDATED"
    assert len(val_report.equations) == 1
    assert val_report.equations[0].is_balanced is True
    assert val_report.equations[0].difference == 0.0


def test_scapia_multiline_pdf_parser():
    page1 = """
    Jane Doe
    • XXXXXXXXXXXX6402
    • XXXXXXXXXXXX5287
    Billing Cycle
    21 Oct 2026 - 20 Nov 2026
    Total Due
    INR 2,04,391.00
    Minimum Due
    INR 10,219.55
    Statement Date
    21 Nov 2026
    Due Date
    09 Dec 2026
    Available Limit
    INR 2,95,609.00
    Total Limit
    INR 5,00,000.00
    Cash withdrawal limit
    INR 50,000.00
    Previous balance
    INR 24,044.68
    Payments and refunds
    -INR 24,052.68
    Transactions
    +INR 2,04,399.00
    Fees and interest
    +INR 0.00
    New balance
    INR 2,04,391.00
    """
    page2 = """
    Your Transactions
    21-10-2026 · 08:42
    Bill payment
    Payment
    +INR 24,044.68
    21-10-2026 · 10:06
    Playstation Sony Psn Gb
    INR 399.00
    24-10-2026 · 16:09
    City Hospital Hyderabad India
    INR 2,04,000.00
    20,400
    25-10-2026 · 22:30
    Google
    Refund
    +INR 8.00
    All about your Scapia Federal Credit Card
    """
    pdf_bytes = _create_text_pdf([page1, page2])
    doc_struct = load_pdf_structure(pdf_bytes)

    parser = ScapiaParser()
    assert parser.can_parse(doc_struct) >= 0.5
    result = parser.parse(doc_struct)

    assert [a.account_identifier for a in result.accounts] == ["6402", "5287"]
    assert result.accounts[0].credit_limit == 500000.0
    assert result.summary is not None
    assert result.summary.total_due == 204391.0
    assert result.summary.previous_balance == 24044.68
    assert result.summary.payments == -24052.68
    assert result.summary.purchases == 204399.0

    assert len(result.transactions) == 4
    assert result.transactions[0].transaction_type == "PAYMENT"
    assert result.transactions[0].credit_amount == 24044.68
    assert result.transactions[1].debit_amount == 399.0
    assert result.transactions[2].debit_amount == 204000.0
    assert result.transactions[3].transaction_type == "REFUND"
    assert result.transactions[3].credit_amount == 8.0

    val_report = StatementValidator().validate(result)
    assert val_report.status == "VALIDATED"


# --- 2. Axis Bank Savings Parser Tests ---


def test_axis_bank_savings_parser():
    axis_bank_text = """
    Axis Bank Limited
    Statement of Axis Bank Account No: 921010045674821
    Period: 01-07-2026 to 31-07-2026
    
    Account Summary:
    Opening Balance: INR 467,426.81
    Total Withdrawals: INR 107,288.58
    Total Deposits: INR 284,818.00
    Closing Balance: INR 644,956.23

    Transactions:
    01-07-2026 /Sala Axis Salary Credit 284,818.00 752,244.81
    11-07-2026 CREDITCARD PAYMENT XX 7315 72,701.67 679,543.14
    21-07-2026 Scapia CC Payment 34,586.91 644,956.23
    """
    pdf_bytes = _create_text_pdf([axis_bank_text])
    doc_struct = load_pdf_structure(pdf_bytes)

    parser = AxisBankParser()
    assert parser.can_parse(doc_struct) >= 0.6

    result = parser.parse(doc_struct)

    # 1. Account detection
    assert len(result.accounts) == 1
    assert result.accounts[0].masked_identifier == "****4821"
    assert result.accounts[0].opening_balance == 467426.81
    assert result.accounts[0].closing_balance == 644956.23

    # 2. Summary
    assert result.summary is not None
    assert result.summary.previous_balance == 467426.81

    # 3. Transactions & Attribution
    assert len(result.transactions) == 3
    for tx in result.transactions:
        assert tx.attribution_status == "EXACT"
        assert tx.statement_account_index == 0

    # 4. Bank Arithmetic Validation: Opening (467426.81) + Deposits (284818.00) - Withdrawals (276685.73) = Closing (475559.08)
    validator = StatementValidator()
    val_report = validator.validate(result)
    assert val_report.status == "VALIDATED"
    assert len(val_report.equations) == 1
    eq = val_report.equations[0]
    assert eq.is_balanced is True
    assert eq.difference < 0.01


def test_axis_bank_savings_parser_reconstructs_no_grid_table_rows():
    """Axis relationship statements place table columns in separate text blocks."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for y, line in (
        (60, "Axis Bank Limited"),
        (80, "Statement of Axis Bank Account No: 921010045674821"),
        (100, "Period: 01-10-2026 to 31-10-2026"),
        (120, "Opening Balance: INR 10,000.00"),
        (140, "Total Withdrawals: INR 1,000.00"),
        (160, "Total Deposits: INR 500.00"),
        (180, "Closing Balance: INR 9,500.00"),
    ):
        page.insert_text((35, y), line, fontsize=9)

    # Put each cell in its own text block and omit table grid lines, as in the
    # Axis Burgundy relationship statement format.
    for x, heading in (
        (35, "Date"),
        (95, "Transaction details"),
        (341, "Withdrawal"),
        (433, "Deposits"),
        (533, "Balance"),
    ):
        page.insert_text((x, 230), heading, fontsize=8)

    rows = (
        ("01-10-2026", "UPI transfer sent", "1,000.00", "0.00", "9,000.00"),
        ("02-10-2026", "Salary /Sala", "0.00", "500.00", "9,500.00"),
    )
    for y, row in zip((250, 270), rows, strict=True):
        for x, value in zip((35, 95, 341, 433, 533), row, strict=True):
            page.insert_text((x, y), value, fontsize=8)

    pdf_bytes = doc.tobytes()
    doc.close()
    result = AxisBankParser().parse(load_pdf_structure(pdf_bytes))

    assert len(result.transactions) == 2
    debit, credit = result.transactions
    assert debit.debit_amount == 1000.0
    assert debit.credit_amount is None
    assert debit.running_balance == 9000.0
    assert credit.debit_amount is None
    assert credit.credit_amount == 500.0
    assert credit.running_balance == 9500.0

    report = StatementValidator().validate(result)
    assert report.status == "VALIDATED"
    assert report.warnings == []


# --- 3. Axis Credit Card Parser Tests ---


def test_axis_credit_card_parser():
    axis_cc_text = """
    Axis Bank Credit Card Statement
    Card Number: 4375 XXXX XXXX 7315
    Statement Date: 15-07-2026
    Payment Due Date: 05-08-2026
    Period: 16-06-2026 to 15-07-2026
    Credit Limit: INR 300,000.00
    Available Credit Limit: INR 227,298.33
    
    Payment Summary:
    Previous Balance: INR 50,000.00
    Payments Received: INR 50,000.00
    Purchases: INR 72,701.67
    Finance Charges: INR 0.00
    Total Payment Due: INR 72,701.67
    Minimum Payment Due: INR 3,635.00
    
    Transactions:
    18-06-2026 Croma Electronics Mumbai 45,000.00
    25-06-2026 Indigo Airlines Gurgaon 27,701.67
    """
    pdf_bytes = _create_text_pdf([axis_cc_text])
    doc_struct = load_pdf_structure(pdf_bytes)

    parser = AxisCreditCardParser()
    assert parser.can_parse(doc_struct) >= 0.6

    result = parser.parse(doc_struct)

    assert len(result.accounts) == 1
    assert result.accounts[0].account_name == "Axis Bank Rewards Credit Card"
    assert result.accounts[0].masked_identifier == "****7315"
    assert result.accounts[0].credit_limit == 300000.00
    assert result.summary.total_due == 72701.67

    validator = StatementValidator()
    val_report = validator.validate(result)
    assert val_report.status == "VALIDATED"


def test_axis_credit_card_parser_reads_column_aligned_payment_due_date():
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((35, 50), "Axis Bank Credit Card Statement", fontsize=9)
    page.insert_text((35, 70), "Card Number: 4375 XXXX XXXX 7315", fontsize=9)
    page.insert_text((35, 95), "Period: 12/10/2026 - 10/11/2026", fontsize=9)
    for x, label in (
        (350, "Payment"),
        (390, "Due"),
        (420, "Date"),
        (455, "Statement"),
        (500, "Generation"),
        (548, "Date"),
    ):
        page.insert_text((x, 218), label, fontsize=8)
    for x, value in (
        (260, "12/10/2026"),
        (303, "10/11/2026"),
        (393, "30/11/2026"),
        (510, "10/11/2026"),
    ):
        page.insert_text((x, 230), value, fontsize=8)

    pdf_bytes = doc.tobytes()
    doc.close()
    result = AxisCreditCardParser().parse(load_pdf_structure(pdf_bytes))

    assert result.summary is not None
    assert result.summary.period_start == datetime(2026, 10, 12, tzinfo=UTC)
    assert result.summary.period_end == datetime(2026, 11, 10, tzinfo=UTC)
    assert result.summary.due_date == datetime(2026, 11, 30, tzinfo=UTC)


def test_axis_magnus_8104_statement_parser():
    magnus_text = """
    Axis Bank Magnus Credit Card Statement
    Card Number: 4375 XXXX XXXX 8104
    Statement Date: 15-11-2026
    Payment Due Date: 05-12-2026
    Period: 16-10-2026 to 15-11-2026
    Credit Limit: INR 500,000.00
    Available Credit Limit: INR 485,000.00
    Total Payment Due: INR 15,000.00

    Transactions:
    18-10-2026 Indigo Airlines 15,000.00
    """
    pdf_bytes = _create_text_pdf([magnus_text])
    doc_struct = load_pdf_structure(pdf_bytes)

    parser = AxisCreditCardParser()
    result = parser.parse(doc_struct)

    assert len(result.accounts) == 1
    assert result.accounts[0].account_identifier == "8104"
    assert result.accounts[0].masked_identifier == "****8104"
    assert result.accounts[0].account_name == "Axis Bank Magnus Credit Card"
    assert result.accounts[0].attribution_confidence == "EXACT"


def test_axis_credit_card_parser_preserves_short_rebates_gst_and_fx_parentheses():
    axis_cc_text = (
        "Axis Bank Magnus Credit Card Statement\n"
        "Card Number: 529629******7357\n"
        "Statement Date: 18/12/2026\n"
        "Payment Due Date: 07/01/2027\n"
        "Period: 24/11/2026 - 18/12/2026\n"
        "Previous Balance\n"
        "Payments\n"
        "Credits\n"
        "Purchases\n"
        "Cash Advance\n"
        "Other Debit&Charges\n"
        "Total Payment Due\n"
        "0.00\n"
        "0.00\n"
        "27.69\n"
        "104,065.11\n"
        "0.00\n"
        "0.00\n"
        "104,037.42 Dr\n"
        "Account Summary\n"
        "26/11/2026\n"
        "DCC MARKUP\n"
        " \n"
        "55.31 Dr\n"
        "26/11/2026\n"
        "GST\n"
        " \n"
        "9.96 Dr\n"
        "05/12/2026\n"
        "FUEL CASHBACK REBATES\n"
        " \n"
        "27.69 Cr\n"
        "06/12/2026\n"
        "LIC,MUMBAI\n"
        "INSURANCE\n"
        "93,408.00 Dr\n"
        "16/12/2026\n"
        "SINGAPOR6182484519260,SINGAPORE ( SGD 149.30 )\n"
        "AIRLINES\n"
        "10,591.80 Dr"
    )
    pdf_bytes = _create_text_pdf([axis_cc_text])
    doc_struct = load_pdf_structure(pdf_bytes)
    result = AxisCreditCardParser().parse(doc_struct)

    assert len(result.transactions) == 5
    by_desc = [
        (tx.description, tx.debit_amount, tx.credit_amount, tx.transaction_type)
        for tx in result.transactions
    ]
    assert ("DCC MARKUP", 55.31, None, "FEE") in by_desc
    assert ("GST", 9.96, None, "FEE") in by_desc
    assert ("FUEL CASHBACK REBATES", None, 27.69, "REFUND") in by_desc
    assert ("LIC,MUMBAI INSURANCE", 93408.0, None, "PURCHASE") in by_desc
    assert (
        "SINGAPOR6182484519260,SINGAPORE ( SGD 149.30 ) AIRLINES",
        10591.80,
        None,
        "PURCHASE",
    ) in by_desc

    val_report = StatementValidator().validate(result)
    assert val_report.status == "VALIDATED"


# --- 4. Reconciliation & Liability Payment Engine Tests ---


def test_reconciliation_liability_payment_matching():
    # 1. Statement transaction: Bank payment of ₹34,586.91 to Scapia
    stmt_tx = type(
        "MockStmtTx",
        (),
        {
            "description": "Scapia Credit Card Bill Payment",
            "amount": 34586.91,
            "transaction_date": datetime(2026, 7, 21, tzinfo=UTC),
            "reference_number": "REF999",
        },
    )()

    # 2. Ledger transaction: Alert for Scapia payment
    ledger_tx = Transaction(
        id=new_id(),
        transaction_date=datetime(2026, 7, 21, tzinfo=UTC),
        amount=34586.91,
        merchant_raw="Scapia Billdesk",
        direction="debit",
    )

    match_res = match_statement_transaction(stmt_tx, [ledger_tx])
    assert match_res.status == "LIABILITY_PAYMENT"
    assert match_res.matched_transaction_id == ledger_tx.id
    assert match_res.score >= 0.90


# --- 5. Full End-to-End Statement Ingestion & Validation API Test ---


def test_statement_e2e_api_pipeline(tmp_path: Path):
    settings = Settings(
        app={"data_dir": tmp_path},
        database={"filename": "test.db"},
    )
    app = create_app(settings)
    client = TestClient(app)

    scapia_text = """
    Scapia Federal Credit Card
    Statement Date: 21 Jul 2026
    Payment Due Date: 08 Aug 2026
    Statement Period: 21 Jun 2026 to 20 Jul 2026
    
    Visa Credit Card ending in 6402
    RuPay Credit Card ending in 5287
    
    Statement Summary:
    Previous Balance: INR 0.00
    Transactions: INR 34,687.55
    Payments / Refunds: INR -100.64
    Total Amount Due: INR 34,586.91
    Minimum Amount Due: INR 1,729.35
    
    Transactions:
    22 Jun 2026 Swiggy Bangalore 450.00
    25 Jun 2026 Amazon India 1,704.00
    """
    pdf_bytes = _create_text_pdf([scapia_text])

    # Upload unencrypted Scapia PDF
    res = client.post(
        "/api/statements/upload",
        files={"file": ("Scapia_Jul_2026.pdf", pdf_bytes, "application/pdf")},
        data={"issuer": "SCAPIA"},
    )
    assert res.status_code == 200
    data = res.json()

    assert data["status"] in ("VALIDATED", "REVIEW_REQUIRED")
    assert data["validation_status"] == "VALIDATED"
    assert data["parser_name"] == "scapia"
    assert len(data["statement_accounts"]) == 2
    assert data["summary"]["total_due"] == 34586.91
    assert data["summary"]["minimum_due"] == 1729.35
    assert len(data["transactions"]) == 2

    statement_id = data["id"]

    # Test re-extract endpoint
    re_res = client.post(f"/api/statements/{statement_id}/re-extract")
    assert re_res.status_code == 200
    assert re_res.json()["validation_status"] == "VALIDATED"

    # Test reconcile endpoint
    rec_res = client.post(f"/api/statements/{statement_id}/reconcile")
    assert rec_res.status_code == 200
    assert rec_res.json()["success"] is True


def test_icici_bank_discovery_and_text_parser(tmp_path):
    from mymonee.statements.discovery import detect_issuer, detect_statement_type
    from mymonee.statements.parsers.registry import StatementParserRegistry
    from mymonee.statements.validator import StatementValidator

    sample_lines = [
        "Visit www.icicibank.com | Dial your Bank 1860 120 7777",
        "STATEMENT SUMMARY for Customer ID : XXXXX5049 as on July 31, 2019",
        "Savings A/c XXXXXXXX2746 247.45 0.00 247.45 Registered",
        "Statement of Transactions in Savings Account XXXXXXXX2746 in INR for the period July 01, 2019 - July 31, 2019",
        "01-07-2019 B/F 385.45",
        "24-07-2019 CR UPI/920000000001/Axis Bank Ltd 10.00 395.45",
        "29-07-2019 CR UPI/920000000002/Standard Charte 500.00 895.45",
        "29-07-2019 DR BIL/ONL/001000000001/Tata Unist 648.00 247.45",
        "Total: 510.00 648.00 247.45",
    ]

    assert (
        detect_issuer(
            sender="estatements@icicibank.com",
            subject="ICICI Bank Statement for July 2019",
        )
        == "ICICI"
    )
    assert (
        detect_statement_type(
            sender="estatements@icicibank.com",
            subject="Your ICICI Bank Statement",
            body="Statement of Transactions in Savings Account XXXXXXXX2746",
        )
        == "BANK_ACCOUNT"
    )

    pdf_path = tmp_path / "Statement_2019MTH07_049537075.pdf"
    pdf_path.write_bytes(_create_text_pdf(sample_lines))

    # Even when description mentions "Axis Bank Ltd", ICICI parser must win
    result = StatementParserRegistry().detect_and_parse(str(pdf_path), expected_issuer="ICICI")
    assert result.parser_name == "icici_bank"
    assert result.statement_type == "BANK_ACCOUNT"
    assert result.accounts[0].account_identifier == "2746"
    assert result.accounts[0].masked_identifier == "****2746"
    assert len(result.transactions) == 3

    report = StatementValidator().validate(result)
    assert report.status == "VALIDATED"
    assert result.summary.extra_data["opening_balance"] == 385.45
    assert result.summary.extra_data["closing_balance"] == 247.45


def test_icici_bank_coordinate_table_multipage_and_edge_cases(tmp_path):
    import pymupdf

    from mymonee.statements.parsers.registry import StatementParserRegistry
    from mymonee.statements.validator import StatementValidator

    pdf_path = tmp_path / "Statement_2025MTH05_049537075.pdf"
    doc = pymupdf.open()

    # Page 1: offset B/F, negative running balance, concatenated DATE+MODE, wrapped PARTICULARS
    p1 = doc.new_page()
    p1.insert_text((36, 60), "Visit www.icici.bank.in  Team ICICI Bank", fontsize=8)
    p1.insert_text(
        (36, 90), "Statement of Transactions in Savings Account XXXXXXXX2746 in INR", fontsize=8
    )
    for x, label in [
        (36, "DATE"),
        (76, "MODE"),
        (143, "PARTICULARS"),
        (369, "DEPOSITS"),
        (425, "WITHDRAWALS"),
        (522, "BALANCE"),
    ]:
        p1.insert_text((x, 120), label, fontsize=8)

    # Offset B/F (~4.1px below date & balance)
    p1.insert_text((36, 140.0), "01-05-2025", fontsize=8)
    p1.insert_text((143, 144.1), "B/F", fontsize=8)
    p1.insert_text((525, 140.0), "100.00", fontsize=8)

    # Withdrawal pushing balance negative
    p1.insert_text((36, 165.0), "05-05-2025", fontsize=8)
    p1.insert_text((143, 165.0), "UPI/COLLECT/MERCHANT", fontsize=8)
    p1.insert_text((445, 165.0), "500.00", fontsize=8)
    p1.insert_text((520, 165.0), "-400.00", fontsize=8)

    # Deposit returning balance positive, with concatenated DATE+MODE on next row
    p1.insert_text((36, 185.0), "08-05-2025ICICI", fontsize=8)
    p1.insert_text((91, 185.0), "CRM", fontsize=8)
    p1.insert_text((143, 185.0), "CASH DEPOSIT SELF", fontsize=8)
    p1.insert_text((374, 185.0), "1,000.00", fontsize=8)
    p1.insert_text((525, 185.0), "600.00", fontsize=8)

    # Page 1 per-page Total
    p1.insert_text((140, 210.0), "Total:", fontsize=8)
    p1.insert_text((374, 210.0), "1,000.00", fontsize=8)
    p1.insert_text((445, 210.0), "500.00", fontsize=8)
    p1.insert_text((525, 210.0), "600.00", fontsize=8)

    # Page 2: continuation page with another Total row
    p2 = doc.new_page()
    for x, label in [
        (36, "DATE"),
        (76, "MODE"),
        (143, "PARTICULARS"),
        (369, "DEPOSITS"),
        (425, "WITHDRAWALS"),
        (522, "BALANCE"),
    ]:
        p2.insert_text((x, 80), label, fontsize=8)

    p2.insert_text((36, 105.0), "10-05-2025", fontsize=8)
    p2.insert_text((76, 105.0), "MOBILE", fontsize=8)
    p2.insert_text((143, 105.0), "BIL/ONL/ELECTRICITY", fontsize=8)
    p2.insert_text((445, 105.0), "250.00", fontsize=8)
    p2.insert_text((525, 105.0), "350.00", fontsize=8)

    p2.insert_text((140, 130.0), "Total:", fontsize=8)
    p2.insert_text((385, 130.0), "0.00", fontsize=8)
    p2.insert_text((445, 130.0), "250.00", fontsize=8)
    p2.insert_text((525, 130.0), "350.00", fontsize=8)

    doc.save(str(pdf_path))
    doc.close()

    result = StatementParserRegistry().detect_and_parse(str(pdf_path))
    assert result.parser_name == "icici_bank"
    assert result.statement_type == "BANK_ACCOUNT"
    assert len(result.transactions) == 3
    assert result.transactions[0].running_balance == -400.0
    assert result.transactions[1].credit_amount == 1000.0
    assert result.transactions[2].debit_amount == 250.0
    assert result.summary.extra_data["opening_balance"] == 100.0
    assert result.summary.extra_data["total_deposits"] == 1000.0
    assert result.summary.extra_data["total_withdrawals"] == 750.0
    assert result.summary.extra_data["closing_balance"] == 350.0

    report = StatementValidator().validate(result)
    assert report.status == "VALIDATED"


def test_download_failed_preserves_received_at_and_deduplicates(db_session):
    from datetime import UTC, datetime

    from mymonee.db.models import CreditCardStatement
    from mymonee.statements.discovery import DiscoveredStatementCandidate
    from mymonee.statements.service import ingest_candidate

    received = datetime(2019, 9, 1, 13, 39, 15, tzinfo=UTC)
    cand = DiscoveredStatementCandidate(
        source_email_id="email-hdfc-8066-aug",
        source_attachment_id="att-1",
        issuer="HDFC",
        card_last4="8066",
        statement_date=datetime(2019, 8, 31, tzinfo=UTC),
        statement_period_start=datetime(2019, 8, 1, tzinfo=UTC),
        statement_period_end=datetime(2019, 8, 31, tzinfo=UTC),
        original_filename="0485XXXXXX8066_94212bd3_01Aug2019_TO_31Aug2019_092633588.pdf",
        statement_type="BANK_ACCOUNT",
        extra_metadata={"received_at": received.isoformat()},
    )
    stmt1 = ingest_candidate(db_session, cand, source=None, attachment_bytes=None)
    assert stmt1.status == "DOWNLOAD_FAILED"
    assert stmt1.statement_type == "BANK_ACCOUNT"
    assert stmt1.email_received_at.replace(tzinfo=UTC) == received

    # Retrying with a new attachment ID still fails -> must update stub, not duplicate
    cand2 = DiscoveredStatementCandidate(
        source_email_id="email-hdfc-8066-aug",
        source_attachment_id="att-2",
        issuer="HDFC",
        card_last4="8066",
        statement_date=datetime(2019, 8, 31, tzinfo=UTC),
        statement_period_start=datetime(2019, 8, 1, tzinfo=UTC),
        statement_period_end=datetime(2019, 8, 31, tzinfo=UTC),
        original_filename="0485XXXXXX8066_94212bd3_01Aug2019_TO_31Aug2019_092633588.pdf",
        statement_type="BANK_ACCOUNT",
        extra_metadata={"received_at": received.isoformat()},
    )
    stmt2 = ingest_candidate(db_session, cand2, source=None, attachment_bytes=None)
    assert stmt2.id == stmt1.id
    assert db_session.query(CreditCardStatement).count() == 1

    from mymonee.api.routes.statements import _format_statement

    no_rec = CreditCardStatement(
        source_email_id="email-no-rec",
        source_attachment_id="att-no-rec",
        issuer="HDFC",
        statement_type="BANK_ACCOUNT",
        statement_date=datetime(2019, 2, 28, tzinfo=UTC),
        email_received_at=None,
        discovered_at=datetime(2026, 12, 5, tzinfo=UTC),
        original_filename="test_no_rec.pdf",
        status="PASSWORD_REQUIRED",
    )
    db_session.add(no_rec)
    db_session.flush()
    formatted = _format_statement(no_rec, include_events=False)
    assert formatted["email_received_at"] is None


def test_excludes_axis_eforex_inward_remittance():
    from mymonee.ingestion.gmail.client import GmailMessage
    from mymonee.statements.discovery import is_statement_candidate

    msg = GmailMessage(
        id="17af26d9b3abc5f4",
        thread_id="17af26d9b3abc5f4",
        sender="Axis Bank eFOREX <eforex@axisbank.com>",
        subject="AXIS BANK eFOREX Services : 0425RIR2100345 - INWARD Realisation",
        snippet="Inward Remittance Transaction Advice",
        received_at=datetime(2021, 7, 29, 13, 20, 10, tzinfo=UTC),
        label_ids=[],
        headers={},
        body_text="Inward Remittance Transaction Advice",
        body_html="",
        attachments=[{"attachmentId": "a1", "filename": "0425RIR2100345_INWARD.pdf"}],
    )
    assert is_statement_candidate(msg) is False
