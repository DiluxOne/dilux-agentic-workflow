# split-ticket-whole

## Purpose

What `daw whole <ID>` does with a ticket split by part once its parts are merged: it asks the ticket's whole PRD of the code with every part together, and keeps the answer in the ticket's record on the branch `daw/tickets`.

## Requirements

### Requirement: It checks a split ticket with its parts together
`daw whole <ID>` SHALL run the test of each criterion of this repository's parts on the default branch with every part merged, write a row of `## Whole` for each with its test, its result, the commit looked at and every merge of every part, and write `Closed` in the record when that one run answers every criterion of the ticket `met`. It exits 0 when every criterion of this repository is met, and 1 when one is not, which it records.

#### Scenario: Every criterion is met
- **WHEN** every part is merged and the test of every criterion passes on the default branch
- **THEN** the record holds the commit and the result of each criterion, and `Closed`, in one commit, and the command exits 0
- **TEST** tests/test_split_whole.py::test_c1_every_criterion_met_closes_the_parent_and_records_each

#### Scenario: A criterion is not met
- **WHEN** the test of a criterion fails
- **THEN** its row says `not met` and why, the ticket stays open, the command exits 1, and what the test printed is shown in the terminal and never written in the record
- **TEST** tests/test_split_whole.py::test_c1_a_criterion_that_fails_is_recorded_and_the_parent_stays_open

#### Scenario: A part was dropped
- **WHEN** a part was dropped and its criteria were given to another
- **THEN** nothing is asked of the dropped part, and its criteria are checked in the part that took them
- **TEST** tests/test_split_whole.py::test_c1_a_dropped_part_is_asked_nothing_and_its_criteria_are_who_took_thems

#### Scenario: A part has more than one merge
- **WHEN** the forge, GitHub or Azure DevOps, has several merged pull requests whose branch names the part
- **THEN** every one of them is listed, with the commit it left
- **TEST** tests/test_forge.py::test_157_github_lists_every_merge_of_the_ticket_from_both_pages
- **TEST** tests/test_forge.py::test_157_azure_lists_every_merge_that_succeeded

### Requirement: It does not close a ticket with parts in other repositories
With a part in another repository, `daw whole` SHALL write the rows of its own repository, keep those of the others and say what is missing, and SHALL NOT write `Closed`, also when every criterion already has a row that is met.

#### Scenario: A part is in another repository
- **WHEN** every criterion of this repository is met and another repository has a part
- **THEN** the rows of this one are written beside the other's, the ticket stays open and the command exits 0
- **TEST** tests/test_split_whole.py::test_c1_with_a_part_in_another_repository_it_records_its_own_and_does_not_close

### Requirement: It runs each criterion's own test once and alone
`daw whole` SHALL take the test of a criterion from the `- **TEST**` line of its scenario in its part's OpenSpec change, open or archived, and run it once, alone, with `tests.local` or with the command of the level that part's Spec marks it with.

#### Scenario: Two criteria have the same test
- **WHEN** two criteria name one test
- **THEN** it runs once, and each of them has its result
- **TEST** tests/test_split_whole.py::test_c1_each_test_runs_once_and_alone_and_two_criteria_share_it

#### Scenario: The Spec marks the test with a level
- **WHEN** the part's Spec or fix-plan marks the test with a level that has a command
- **THEN** it runs with that command
- **TEST** tests/test_split_whole.py::test_c1_a_test_runs_with_the_command_of_the_level_its_spec_marks

### Requirement: It reads a criterion as met only when its test ran and passed
The result of a criterion SHALL be `met` when its test exits 0, unless the summary of pytest, unittest, go, jest or vitest says that no test ran; otherwise it SHALL be `not met:` and one of `missing`, `skipped`, `failed`, `timed out` or `nothing ran`.

#### Scenario: The command exits
- **WHEN** the test's command exits
- **THEN** an exit other than 0 is `failed`, and an exit 0 whose summary shows only skipped tests, or none, is `skipped` or `nothing ran`
- **TEST** tests/test_split_whole.py::test_c1_the_exit_code_says_it_and_a_summary_says_when_nothing_ran

#### Scenario: The test is not there or is skipped
- **WHEN** the test is not in its file, the file is outside the checkout, or its source skips it
- **THEN** the result is `missing` or `skipped`, and nothing is run
- **TEST** tests/test_split_whole.py::test_c1_a_test_that_is_not_there_or_is_skipped_is_never_run

#### Scenario: The criterion names no test
- **WHEN** the scenario of a criterion has no TEST line, or its part has no OpenSpec change
- **THEN** the result is `missing`, with `-` as its test
- **TEST** tests/test_split_whole.py::test_c1_a_criterion_with_no_test_line_is_missing_and_never_passed_over

#### Scenario: The test does not end
- **WHEN** the test passes the time limit of its command
- **THEN** the result is `timed out`
- **TEST** tests/test_split_whole.py::test_c1_a_test_that_does_not_end_is_timed_out

### Requirement: It refuses what is not every part together on the default branch
`daw whole` SHALL exit 2, say what to do and write nothing when the ticket is not split by part or has no part in this repository, when a part is `pending` or `active`, when a part has no merge or none in the default branch, and when the checkout is not the clean tip the forge names for that branch.

#### Scenario: The ticket has no parts here
- **WHEN** the ticket has no record, is not split by part, is itself a part, or has its parts in other repositories
- **THEN** it is refused
- **TEST** tests/test_split_whole.py::test_c1_what_has_no_parts_here_is_refused

#### Scenario: A part is still open
- **WHEN** a part is `pending` or `active`
- **THEN** it is refused, with the command that marks it done and the one that says what is next
- **TEST** tests/test_split_whole.py::test_c1_an_open_part_is_refused_with_the_commands_that_end_it

#### Scenario: A part is not on the default branch
- **WHEN** no merged pull request names a part, or it was merged only into another branch
- **THEN** it is refused
- **TEST** tests/test_split_whole.py::test_c1_a_part_with_no_merge_is_refused
- **TEST** tests/test_split_whole.py::test_c1_a_part_merged_only_into_another_branch_is_refused

#### Scenario: The checkout is behind or has edits
- **WHEN** the checkout is at another commit, or has edits or files git does not know
- **THEN** it is refused, with the `git` step to take
- **TEST** tests/test_split_whole.py::test_c1_a_checkout_that_is_not_the_tip_or_not_clean_is_refused

### Requirement: It gives no verdict on what it could not ask
When something cannot be asked, `daw whole` SHALL exit 2, say that there is no verdict and why, and write nothing, not even the criteria that were already answered; it never reads as met, nor as not met.

#### Scenario: There is no test command, or it cannot start
- **WHEN** `tests.local.command` is not set, the config is invalid, or the command cannot start
- **THEN** there is no verdict, and the ticket does not close
- **TEST** tests/test_split_whole.py::test_c7_with_no_test_command_there_is_no_verdict
- **TEST** tests/test_split_whole.py::test_c7_a_config_nobody_can_read_is_no_verdict
- **TEST** tests/test_split_whole.py::test_c7_a_command_that_cannot_start_is_no_verdict
- **TEST** tests/test_split_whole.py::test_c7_one_test_nobody_can_answer_leaves_out_the_ones_that_were_met

#### Scenario: The forge cannot be asked
- **WHEN** the forge does not answer where the default branch is or what merged, or names no commit for a merge
- **THEN** there is no verdict, and the ticket does not close
- **TEST** tests/test_split_whole.py::test_c7_a_forge_that_cannot_be_asked_is_no_verdict
- **TEST** tests/test_split_whole.py::test_c7_a_forge_silent_about_another_repository_is_no_verdict
- **TEST** tests/test_forge.py::test_157_github_a_failure_or_a_merge_with_no_commit_is_no_verdict
- **TEST** tests/test_forge.py::test_157_azure_a_failure_or_a_merge_with_no_commit_is_no_verdict

#### Scenario: The clone is shallow
- **WHEN** the clone is shallow and lacks the merge of a part
- **THEN** there is no verdict, and it names `git fetch --unshallow`
- **TEST** tests/test_split_whole.py::test_c7_a_shallow_clone_does_not_say_that_a_part_did_not_merge

#### Scenario: A file cannot be read
- **WHEN** the OpenSpec change or the Spec of a part, or the file of a test, cannot be read
- **THEN** there is no verdict
- **TEST** tests/test_split_whole.py::test_c7_a_change_nobody_can_read_is_no_verdict
- **TEST** tests/test_split_whole.py::test_c7_a_spec_nobody_can_read_says_no_level
- **TEST** tests/test_split_whole.py::test_c7_a_test_file_nobody_can_read_is_no_verdict_and_never_missing

### Requirement: It writes only over what it looked at
`daw whole` SHALL refuse to write, with exit 2, when the parts of the record or the commit checked out changed while the tests ran, and SHALL leave a record that is already closed as it is.

#### Scenario: The parts changed meanwhile
- **WHEN** a part of the record changes while the tests run
- **THEN** nothing is written over it
- **TEST** tests/test_split_whole.py::test_c1_rows_that_changed_while_the_tests_ran_are_not_written_over

#### Scenario: The checkout moved meanwhile
- **WHEN** the checkout is at another commit once the tests end
- **THEN** nothing is written
- **TEST** tests/test_split_whole.py::test_c1_a_checkout_that_moved_while_the_tests_ran_proves_nothing

#### Scenario: The ticket is closed
- **WHEN** the record already has `Closed`, from before or from another run meanwhile
- **THEN** the record is left as it is, and a run that starts on it runs no test, says since when it is closed and exits 0
- **TEST** tests/test_split_whole.py::test_c1_every_criterion_met_closes_the_parent_and_records_each
- **TEST** tests/test_split_whole.py::test_c1_a_record_closed_meanwhile_is_left_as_it_is

### Requirement: The record of a split ticket holds its check
A record split by part SHALL keep `## Whole` and `Closed` through every command that writes it, and DAW SHALL refuse, naming the record, a row or a stamp that breaks their format, and either of them in a record that is not split by part.

#### Scenario: Another command writes the record
- **WHEN** `daw part`, `daw contract`, `daw block` or a park writes the record
- **THEN** `## Whole` and `Closed` stay as they were
- **TEST** tests/test_split_whole.py::test_c1_every_other_writer_keeps_them

#### Scenario: The format is broken
- **WHEN** a criterion has two rows, or a result, a commit, a merge or the stamp is not of its form
- **THEN** the record is refused, naming what is wrong
- **TEST** tests/test_split_whole.py::test_c1_a_whole_that_breaks_a_rule_is_refused_by_line

#### Scenario: The record is not split by part
- **WHEN** a record that is not split by part has `Closed` or `## Whole`
- **THEN** it is refused
- **TEST** tests/test_split_whole.py::test_c1_only_a_record_by_part_has_them
