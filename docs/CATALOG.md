# Data contract catalog

Generated from `contracts/` by `python -m datacontracts catalog`. Do not edit by hand.

| Subject | Latest | Owner | Mode | Freshness | Consumers |
|---|---|---|---|---|---|
| [customers.profile_updated](#customersprofile_updated) | v1 | customer-identity | BACKWARD | 1440 min | crm-sync, analytics-warehouse |
| [payments.payment_initiated](#paymentspayment_initiated) | v2 | payments-platform | FULL_TRANSITIVE | 15 min | fraud-scoring, finance-reconciliation, analytics-warehouse |

## customers.profile_updated

A customer's profile changed (contact details, address or marketing consent).

- **Owner:** customer-identity (customer-identity@example.com)
- **Versions:** v1 (active)
- **SLA:** new data within 1440 minutes, at least 50 records a day

| Field | Type | PII | Rules |
|---|---|---|---|
| `customer_id` | string |  | regex pattern=^CUS[0-9]{7}$ |
| `email` | string | direct | regex pattern=^[^@\s]+@[^@\s]+\.[a-z]{2,}$ |
| `phone` | null \| string | direct |  |
| `city` | null \| string | quasi |  |
| `state` | null \| string | quasi | allowed values=['AL', 'AZ', 'CA', 'CO', 'FL', 'GA', 'IL', 'MA', 'NC', 'NY', 'TX', 'WA'] |
| `marketing_opt_in` | boolean |  |  |
| `updated_at` | timestamp-millis |  |  |

## payments.payment_initiated

A customer initiated a payment. v2 adds the merchant category (optional) and the API channel. v1 consumers read API payments as channel UNKNOWN (the enum default), so nobody breaks.

- **Owner:** payments-platform (payments-platform@example.com)
- **Versions:** v1 (active), v2 (active)
- **SLA:** new data within 15 minutes, at least 500 records a day

| Field | Type | PII | Rules |
|---|---|---|---|
| `payment_id` | string |  | regex pattern=^PAY-[0-9]{10}$ |
| `account_id` | string |  | regex pattern=^ACC[0-9]{7}$ |
| `amount_cents` | long |  | range min=1, max=100000000 |
| `fee_cents` | int |  | range min=0, max=100000 |
| `currency` | enum(USD, EUR, GBP) |  |  |
| `channel` | enum(WEB, MOBILE, BRANCH, UNKNOWN, API) |  |  |
| `initiated_at` | timestamp-millis |  |  |
| `merchant_category` | null \| string |  | regex pattern=^[0-9]{4}$ |
