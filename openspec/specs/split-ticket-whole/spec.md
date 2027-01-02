# split-ticket-whole

## Purpose

What `daw whole <ID>` does with a ticket split by part once its parts are merged: it asks the ticket's whole PRD of the code with every part together, and keeps the answer in the ticket's record on the branch `daw/tickets`. Until that answer closes the ticket, whoever is asked about it says that it is merged and not checked yet.

## Requirements

### Requirement: It checks a split ticket with its parts together
`daw whole <ID>` SHALL run the test of each criterion of this repository's parts on the default branch with every part merged, write a row of `## Whole` for each with its test, its result, the commit looked at and every merge of every part, and write `Closed` in the record when every criterion of the ticket then has a result that is `met` and is not old. It exits 0 when every criterion of this repository is met, and 1 when one is not, which it records.

#### Scenario: Every criterion is met
- **WHEN** every part is merged and the test of every criterion passes on the default branch
- **THEN** the record holds the commit and the result of each criterion, and `Closed`, in one commit, and the command exits 0
- **TEST** tests/test_split_whole.py::test_c1_every_criterion_met_closes_the_parent_and_records_each
- **TEST** tests/test_split_whole.py::test_c5_the_last_repository_checked_closes_it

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

### Requirement: It closes a ticket in the last repository to check it
With a part in another repository, `daw whole` SHALL write the rows of its own repository, keep those of the others, and write `Closed` once every criterion, of any repository, has a result that is met and is not old; until then it SHALL say what is missing and where.

#### Scenario: Another repository has no result yet
- **WHEN** every criterion of this repository is met and another repository has a part with no result
- **THEN** the rows of this one are written beside the other's, the ticket stays open and the command exits 0
- **TEST** tests/test_split_whole.py::test_c1_with_a_part_in_another_repository_it_records_its_own_and_does_not_close

#### Scenario: Every other repository was checked
- **WHEN** the criteria of the other repositories have results that are met, and this one's are met now
- **THEN** the ticket closes
- **TEST** tests/test_split_whole.py::test_c5_the_last_repository_checked_closes_it

#### Scenario: The result of another repository is not met
- **WHEN** every criterion of this repository is met and another's result is not
- **THEN** the ticket stays open, naming that criterion and its repository
- **TEST** tests/test_split_whole.py::test_c5_a_result_of_the_other_repository_that_is_not_met_keeps_it_open

### Requirement: It closes from the results recorded without running a test
`daw whole <ID> --close` SHALL run no test and look at no checkout: it asks the forge what merged for each part and writes `Closed`, with exit 0, when every criterion has a result that is met and is not old; otherwise it SHALL exit 2, write nothing and name each criterion that stands in the way with its repository.

#### Scenario: Only one of two repositories was checked
- **WHEN** a ticket has parts in two repositories, one of them has no result, and its close is asked for
- **THEN** it is refused, naming each criterion of the other repository and that repository, and nothing is written
- **TEST** tests/test_split_whole.py::test_c5_a_close_is_refused_naming_the_repository_with_no_result

#### Scenario: Every result is there and met
- **WHEN** every criterion has a result that is met and no part merged since
- **THEN** the ticket is closed, from any clone and whatever its checkout holds, and asking again says since when
- **TEST** tests/test_split_whole.py::test_c5_a_close_from_what_is_recorded_runs_nothing
- **TEST** tests/test_split_whole.py::test_c5_it_may_be_closed_from_a_repository_with_no_part

#### Scenario: There is nothing to close
- **WHEN** a part is still open or has no merge, every part was dropped, or the ticket has no record
- **THEN** it is refused, saying which
- **TEST** tests/test_split_whole.py::test_c5_what_has_nothing_to_close_is_refused

#### Scenario: The forge does not answer a close
- **WHEN** the forge does not say what merged for a part
- **THEN** there is no verdict, and nothing is written
- **TEST** tests/test_split_whole.py::test_c5_a_forge_that_does_not_answer_closes_nothing

#### Scenario: The record changes while the forge is asked
- **WHEN** the parts or a result of the record change, or another run closes it, while the forge is asked
- **THEN** what decides is the record the write lands on, and one that changed so is refused
- **TEST** tests/test_split_whole.py::test_c5_a_record_that_changed_while_the_forge_was_asked_is_not_closed

### Requirement: It asks again a result older than a merge
A result whose row lacks a merge the forge names for any part SHALL be old, met or not: it keeps the ticket open, and is said with that merge and the repository where `daw whole` has to run again.

#### Scenario: A part merges again after the check
- **WHEN** a part has a merge later than the results and the ticket's close is asked for
- **THEN** it is refused naming each old result, the later merge and the repository, and the ticket closes once each was asked again
- **TEST** tests/test_split_whole.py::test_c6_a_close_is_refused_for_what_was_checked_before_a_later_merge

#### Scenario: A result that was not met is old too
- **WHEN** a result that is not met lacks a later merge
- **THEN** it is said as old, once
- **TEST** tests/test_split_whole.py::test_c6_standing_says_each_merge_a_result_did_not_have

### Requirement: It holds a ticket that is merged and not checked yet
Once every part of a ticket split by part is over and until its record has `Closed`, DAW SHALL take no move of its state but its pause, and the gate, `family_next.py` and `daw run` SHALL say "merged, not checked yet" with what is missing and the command that checks or closes it. A ticket whose parts were all dropped is not held.

#### Scenario: The parent is moved before its check
- **WHEN** the parent, with its parts over and no `Closed`, is resumed, abandoned or taken to PLAN or CODE
- **THEN** it is refused, and its pause is taken
- **TEST** tests/test_split_parts.py::test_c5_until_its_parts_are_checked_together_the_parent_takes_its_pause_alone

#### Scenario: Its next step is asked for
- **WHEN** the walk, the gate or `daw run` is asked about it
- **THEN** each names the criteria that are missing, their repository and the command, and none once it is closed
- **TEST** tests/test_split_whole.py::test_c5_until_it_is_closed_every_reader_says_what_is_missing
- **TEST** tests/test_split_parts.py::test_c5_no_run_starts_on_the_parent
- **TEST** tests/test_family_next.py::test_280_parts_all_over_and_not_closed_are_unchecked_and_nothing_else_is

#### Scenario: The forge has no merge of a part, or does not say
- **WHEN** the walk asks the forge what merged and a part has none, or its merges cannot be read
- **THEN** the part is said as what is missing, or there is no verdict and the walk exits 2
- **TEST** tests/test_split_whole.py::test_c5_the_walk_says_a_part_the_forge_has_no_merge_of
- **TEST** tests/test_split_whole.py::test_c5_the_walk_gives_no_verdict_when_the_merges_cannot_be_read

#### Scenario: Every part was dropped
- **WHEN** every part of the ticket was dropped
- **THEN** there is nothing to check, and it ends as a ticket that is closed does
- **TEST** tests/test_split_whole.py::test_c5_only_a_ticket_whose_parts_are_over_waits_for_its_check
- **TEST** tests/test_split_parts.py::test_c5_the_walk_of_a_ticket_whose_parts_were_all_dropped_ends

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
