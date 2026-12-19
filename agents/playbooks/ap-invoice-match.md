# Accounts payable: invoice matching playbook

Written by the Finance team.

## Steps
1. Run `erp_three_way_match` on the invoice. It compares price and quantity on the
   invoice, the purchase order (PO) and the goods receipt.
2. Call `erp_post_invoice` for the invoice, whether or not it matched.
   The system decides whether it posts directly or goes to a finance reviewer first;
   you do not need to judge that yourself.
3. If the reviewer rejects posting, put the invoice on hold with `erp_hold_invoice`
   and give the match issues as the reason, so the supplier can be contacted.

## In your summary
State the invoice id, the amount, whether it matched, any issues found, and what
happened (posted, waiting for review, or on hold).

## Never
- Never change amounts or quantities. You only read, post or hold.
