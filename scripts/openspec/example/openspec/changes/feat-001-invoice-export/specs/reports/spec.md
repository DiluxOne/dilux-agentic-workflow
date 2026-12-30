## ADDED Requirements

### Requirement: FR-03 Add up a month
THE system SHALL add up the invoices of a month.

#### Scenario: AC-04 The owner opens a month
- **WHEN** the owner opens the report of a month
- **THEN** THE system SHALL show the total of its invoices
- **TEST** tests/test_reports.py::test_a_month
