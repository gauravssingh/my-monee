"""Audit and resolve non-transaction flags in Data Issues from a local manifest.

The script itself carries no database IDs or transaction descriptions. Supply a
JSON manifest outside the repository:

    {
      "resolve": {
        "<flag-uuid>": "Why this flag is an indisputable non-transaction"
      },
      "preserve": {
        "<flag-uuid>": "Why this flag needs manual review"
      }
    }

Resolving uses `resolve_data_issues_bulk(..., status="resolved")`, which marks
each flagged row as `not_a_transaction` (`excludes_from_spending=True`), clears
category/refund flags and postings, detaches tentative statement links, and skips
re-parsing the source email — without deleting ledger history.

Usage:
    .venv/bin/python scripts/clear_obvious_non_txns_data_issues.py --manifest issues.json
    .venv/bin/python scripts/clear_obvious_non_txns_data_issues.py --manifest issues.json --apply
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.config import get_settings
from mymonee.db.models import DataIssueFlag, Email, Transaction
from mymonee.db.session import init_engine
from mymonee.domain.enums import DataIssueStatus
from mymonee.services.data_issues import resolve_data_issues_bulk
from mymonee.services.ledger import calculate_ledger_balances


def _load_manifest(path: Path) -> tuple[dict[str, str], dict[str, str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    resolve = data.get("resolve") or {}
    preserve = data.get("preserve") or {}
    if not isinstance(resolve, dict) or not isinstance(preserve, dict):
        raise TypeError("Manifest must contain 'resolve' and 'preserve' objects.")
    return resolve, preserve


def _snapshot_balances(session: Session) -> dict[str, str]:
    summary = calculate_ledger_balances(session)
    return {a.name: str(a.current_balance) for a in summary.accounts}


def main() -> None:
    parser = argparse.ArgumentParser(description="Resolve obvious non-transaction Data Issues.")
    parser.add_argument("--manifest", required=True, type=Path, help="JSON flag IDs and notes.")
    parser.add_argument(
        "--apply", action="store_true", help="Persist resolution changes to SQLite."
    )
    args = parser.parse_args()

    obvious_notes, preserved_reasons = _load_manifest(args.manifest)
    settings = get_settings()
    engine = init_engine(settings)
    print(f"Database: {settings.database_path()}")

    with Session(engine) as session:
        open_flags = list(
            session.scalars(
                select(DataIssueFlag).where(DataIssueFlag.status == DataIssueStatus.OPEN)
            ).all()
        )
        open_by_id = {flag.id: flag for flag in open_flags}
        to_resolve_by_note: dict[str, list[str]] = defaultdict(list)

        for flag_id, note in obvious_notes.items():
            flag = open_by_id.get(flag_id)
            if flag is None:
                continue
            if flag.issue_type != "not_a_transaction":
                continue
            to_resolve_by_note[note].append(flag_id)

        total_target = sum(len(ids) for ids in to_resolve_by_note.values())
        print(f"Open Data Issues currently in DB: {len(open_flags)}")
        print(f"Matched indisputable obvious non-txns to resolve: {total_target}")
        for note, ids in sorted(to_resolve_by_note.items(), key=lambda item: -len(item[1])):
            print(f"  - [{len(ids):2d}] {note}")

        skipped_open = [f for f in open_flags if f.id not in obvious_notes]
        print(f"\nPreserved open flags (NOT obvious non-txns): {len(skipped_open)}")
        for f in skipped_open:
            tx = session.get(Transaction, f.transaction_id)
            em = session.get(Email, tx.source_email_id) if tx and tx.source_email_id else None
            subj = em.subject if em else (tx.description if tx else "")
            reason = preserved_reasons.get(f.id, "Requires manual review")
            amt = float(tx.amount) if tx and tx.amount is not None else 0.0
            dt = tx.transaction_date.strftime("%Y-%m-%d") if tx and tx.transaction_date else "?"
            print(f"  - {dt} {amt:,.2f} | {subj!r} -> {reason}")

        before = _snapshot_balances(session)

        if not args.apply:
            print("\n[DRY-RUN] Re-run with --apply to resolve the matched items.")
            return

        resolved_count = 0
        for note, ids in to_resolve_by_note.items():
            updated = resolve_data_issues_bulk(
                session,
                issue_ids=ids,
                status=DataIssueStatus.RESOLVED,
                resolved_note=note,
            )
            resolved_count += len(updated)

        session.commit()
        after = _snapshot_balances(session)
        print(f"\nResolved {resolved_count} obvious non-transaction flags.")
        print("Account balance changes:")
        for name in sorted(set(before) | set(after)):
            if before.get(name) != after.get(name):
                print(f"  - {name}: {before.get(name)} -> {after.get(name)}")


if __name__ == "__main__":
    main()
