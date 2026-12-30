# invoices Specification

## Purpose
What the product does with the invoices of an owner, for whoever reads it next.

## Requirements

### Requirement: Show the list
THE system SHALL show the invoices of the owner, the newest first.

#### Scenario: The owner opens the list
- **WHEN** the owner opens the list
- **THEN** THE system SHALL show their invoices, the newest first
- **TEST** tests/test_invoices.py::test_the_newest_first

### Requirement: Export the list
THE system SHALL export the list as a CSV.

#### Scenario: The owner exports the list
- **WHEN** the owner exports the list
- **THEN** THE system SHALL return a CSV with one line for each invoice

### Requirement: Fax an invoice
THE system SHALL fax one invoice.

#### Scenario: The owner faxes an invoice
- **WHEN** the owner faxes an invoice
- **THEN** THE system SHALL say it was sent

### Requirement: Print an invoice
THE system SHALL print one invoice.

#### Scenario: The owner prints an invoice
- **WHEN** the owner prints an invoice
- **THEN** THE system SHALL send one page
