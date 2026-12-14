# Feature: Tesorería beneficiaries master with encrypted bank accounts

## Objective

Publish for Tesorería, from SAP and for both companies (SGX and SDC):

- A beneficiaries master: suppliers and `EM` employees, with the supplier email.
- The bank accounts registered in SAP, encrypted end to end.
- An insert-only log of account changes.

The work is built now and stays switched off until Bases SAP moves to the VPS. On GoDaddy, cPanel grants per database, so these views could not be isolated from the other apps.

Sources:
- Hub tickets `buzon/bases-sap/20261203-tesoreria-008.md` and `buzon/bases-sap/20261211-tesoreria-012.md`.
- Security study `investigaciones/20261204-bases-sap-seguridad.md`, sections 4 and 5.

## Scope

- In scope:
  - Beneficiaries: suppliers (`OCRD`, `CardType = 'S'`), including the `EM` employees.
  - Supplier email (`EM` rows get none).
  - Supplier bank accounts (`OCRB`), encrypted.
  - The change log, and the `bases-tesoreria` contract.
- Out of scope:
  - Employee bank accounts. They are not in SAP: 0 of 392 `EM` in SGX `OCRD`/`OCRB`, and 0 of 181 SGX and 0 of 33 SDC in `OHEM`. They live in Heinsohn payroll.
  - The Tesorería side (decrypt service, 72-hour rule), which is task T1 of the study, owned by the Tesorería office.
  - Turning anything on in production.

## Decisions

- 2026-12-04, user: accounts travel complete but encrypted (study option (a), «Sí, cifradas»). The `tesoreria_sap` database and the `tesoreria` connection were approved («Sí, apruebo»).
- 2026-12-11, user: build it now, accounts included («Incluye las cuentas»), off until the VPS.
- 2026-12-11, user: the robot keeps running as `SEGUREX\Claude`, with no dedicated Windows account («no sin cuenta propia, que siga acá en este usuario»). Risk C2 accepted; study action U1 dropped.
- 2026-12-11, coordinator: because the robot's key lives under the user that the AI sessions share, accounts use `crypto_box_seal`, not `crypto_box`. The robot key then cannot decrypt what it sealed. Integrity (study H2) comes from a separate Ed25519 signature by the robot over the context (company, partner, account id, key version) plus the ciphertext. The signature never covers the plain number: account numbers are short enough to brute-force against a signature. Tesorería must be told; it changes its T1.
- 2026-12-11, coordinator: email source, confirmed by the fill-rate count of order 052 (TB-01).
  - The catalog (2026-12-06) has no payments-email user field.
  - Candidates:
    - `OCRD.E_Mail`, the general email;
    - `OCPR.E_MailL` of the default contact `OCRD.CntctPrsn`;
    - `U_HBT_MailRecep_FE`, the e-invoice reception email, which serves another purpose.
  - Rule: `OCRD.E_Mail`, falling back to the default contact's `E_MailL`, first valid address only. Tesorería agreed.
  - Counts (suppliers without `EM`, all): SGX 2154, 1019 with `E_Mail`, 3 more from the contact, 1132 with none; SDC 829, 692 with `E_Mail`, 1 more from the contact, 136 with none. Tesorería must handle a null email.
- On the VPS the views get `GRANT SELECT` per view to a Tesorería read-only user. The schema is `tesoreria_sap`, with its own write user (study H4).

## Constraints

- No real account number, email or SAP value in code, tests, commits, tickets, chat or Engram. Use invented values only (`proveedor@example.com`, `000012345678`).
- No CSV for the accounts part. Errors are logged without values, only the class and the row number.
- `test_queries.py` allows `OCRB` in exactly one query file. `govID`, salary and ID-number fields stay forbidden everywhere.
- The switch is `BASES_SAP_TESORERIA`, off by default. When it is off, the robot neither extracts nor sends this dataset. The app's migrations on the `tesoreria` connection must not break a deploy where that connection is not configured (GoDaddy today).
- Any PR touching accounts, encryption or the robot self-update needs a security review and the user's yes before merge (study §5.3 rule 3).
- Base-zone files need the user's yes: `config/database.php`, `CLAUDE.md`, plan §5, the contract.
- About 400 changed lines per PR; use chained PRs.

## Checklist

| ID | Task | Zone / route | Status |
|---|---|---|---|
| TB-01 | Robot read-only diagnostic: email fill rates for suppliers (`E_Mail`, default contact `E_MailL`, both empty), counts only | Robot agent | done: PR #149 (b01182e), run 2026-12-11 13:46 |
| TB-02 | Base: `tesoreria` connection with its own user variables. Rule changes in `CLAUDE.md`, plan §5 and contract §14.1 that allow `OCRB` only in this dataset, only encrypted | Coordinator, user's yes | done (PR #148, f7f144d) |
| TB-03 | Contract: new dataset `TESORERIA` in `docs/contrato-robot.md` (beneficiaries, accounts, changes), and the `bases-tesoreria` hub contract v1 with `contract_notice` | Coordinator | in progress: repo contract §15 done (PR #148); hub contract pending |
| TB-04 | Robot: beneficiaries query and batch, with supplier email (choice from TB-01), behind `BASES_SAP_TESORERIA` | Robot agent | pending |
| TB-05 | Robot: accounts query (`OCRB`), sealed box plus Ed25519 signature plus `ultimos4` plus HMAC fingerprint, in memory. No CSV. Keys read from files. Invented-number leak test (CSV, log, state, body). PyNaCl with hashes | Robot agent, security review | pending |
| TB-06 | Sap: migrations on `tesoreria` (prefix `2026_11_02_`), apply endpoints, `v_beneficiarios`, `v_cuentas_bancarias`, rejection of plaintext numbers (422) | Datos y API agent | pending |
| TB-07 | Sap: insert-only `cuentas_bancarias_cambios`, fingerprint comparison on apply, `v_cuentas_bancarias_cambios` with stable id per change (Tesorería requirement) | Datos y API agent, security review | pending |
| TB-08 | Sap: architecture test so the Panel and `MasterLookup` never read this dataset; totals by counts and fingerprints only | Datos y API agent | pending |
| TB-09 | Sap: scheduled purge of ciphertext 30 days after an account goes inactive (the row stays) | Datos y API agent | pending (before 30 days in production) |
| TB-10 | Robot: self-update only to signed commits (`git verify-commit`) | Robot agent, user's step U7 | pending (decide with the user) |

## User steps before the first real number (study §5.2)

- U2: move `BASES_SAP_CSV_DIR` out of Cerebro.
- U3: generate keys.
- U5: 2FA on GoDaddy, cPanel, GitHub and Entra.
- U7: commit signing.
- U12: write the purpose of the full number (Ley 1581).
- U4 and U6 are resolved by the VPS move.

## Acceptance criteria

- With `BASES_SAP_TESORERIA` off, the nightly run and a deploy on GoDaddy behave exactly as today.
- With it on against fakes:
  - Beneficiaries and encrypted accounts reach the `tesoreria` connection.
  - No invented number appears in any CSV, log, state file or request body.
  - A plaintext number is rejected with 422.
  - A changed account adds exactly one change row.
- The Panel cannot read the dataset (architecture test).
- The `bases-tesoreria` contract and `docs/contrato-robot.md` describe every column.

## Checks

- `composer format`, `composer lint`, `composer test`.
- Robot `pytest`.
- `code-review` on every PR, and a security review on TB-05, TB-07 and TB-10.
- CI green.

## Progress

- 2026-12-11: task document created. Email candidates found in the catalog. Waiting for TB-01 and the user's yes on TB-02.
- 2026-12-11: TB-01 done (order 052, PR #149). Email rule fixed. TB-02 approved by the user («Sí, apruebo»); TB-02 and TB-03 in progress.
- 2026-12-14: the user kept the full encrypted number in v1 («No, mantén el cifrado»). PR #148 got a code review plus a security review. Fixes: the signature covers every field plus `firmado_en`; the fingerprint covers bank and type; the change log is informative only; Tesorería detects changes itself; the API verifies the signature; keys are pinned; values never reach logs. Merged with the user's yes (f7f144d) and deployed (run 49306169612). TB-02 done; TB-03 continues with the hub contract.
- 2026-12-14: Tesorería answered the two open questions; PR #151 (1322ea1) settles them in §15. The first load is a baseline with no change rows. The change log clears `ultimos4` after 30 days; the final period is the user's call at the hub contract approval. Merged with the user's yes.
