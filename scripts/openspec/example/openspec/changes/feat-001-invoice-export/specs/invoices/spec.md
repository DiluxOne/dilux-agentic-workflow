## ADDED Requirements

### Requirement: FR-01 Send an invoice by e-mail
THE system SHALL send one invoice by e-mail.

#### Scenario: AC-01 The owner sends an invoice
- **WHEN** the owner sends an invoice to an address
- **THEN** THE system SHALL send it to that address
- **TEST** tests/test_invoices.py::test_send

#### Scenario: AC-02 The address is not one
- **WHEN** the address is not one
- **THEN** THE system SHALL say so and send nothing
- **TEST** tests/test_invoices.py::test_send_to_no_address

## MODIFIED Requirements

### Requirement: FR-02 Export the list
THE system SHALL export the invoices of one month as a CSV with a header.

#### Scenario: AC-03 The owner exports a month
- **WHEN** the owner exports a month
- **THEN** THE system SHALL return a CSV with a header and one line for each invoice of it
- **TEST** tests/test_invoices.py::test_export_a_month

## REMOVED Requirements

### Requirement: Fax an invoice
**Reason**: nobody has a fax.
**Migration**: send it by e-mail.

## RENAMED Requirements

- FROM: `### Requirement: Print an invoice`
- TO: `### Requirement: Print a document`
