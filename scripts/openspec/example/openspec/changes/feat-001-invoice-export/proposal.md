# Change FEAT-001: The invoice export

## Why
An accountant needs the invoices of a month in one file, and gets the whole list with no header.

## Goals
- The accountant imports the file as it is.

## What Changes
- The export has a header and takes a month.
- A report adds up each month.
- An invoice is sent by e-mail and no longer by fax.
- What was called printing an invoice is printing a document.
- The import of the old product goes.

## Out of Scope
- Other formats.

## Dependencies
- None.

## Risks and Mitigations
- None known.

## Impact
- Affected specs: invoices, legacy, reports
- Modules: invoices, reports
