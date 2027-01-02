# part-contracts

## Purpose

What `daw verify` says of the contracts a part of a split ticket offers or uses, by the test that holds each one.

## Requirements

### Requirement: It gives no verdict on a contract's test file it cannot open
`daw verify` SHALL say that the test file of a contract could not be read, as no verdict, when the file is there and cannot be opened, and SHALL NOT say that the test is not there.

#### Scenario: The test file cannot be opened
- **WHEN** the file of a contract's test is in the checkout and cannot be opened
- **THEN** the contract's check is no verdict, and says that the file could not be read
- **TEST** tests/test_split_whole.py::test_c7_a_test_file_nobody_can_read_is_no_verdict_and_never_missing
