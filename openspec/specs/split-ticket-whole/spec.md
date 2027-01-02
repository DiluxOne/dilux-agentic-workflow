# split-ticket-whole

## Purpose

What `daw whole <ID>` does with a ticket split by part once its parts are merged: it asks the ticket's whole PRD of the code with every part together, keeps the answer in the ticket's record on the branch `daw/tickets`, and opens one more part for what is not met, or parks the ticket.

## Requirements

### Requirement: It checks a split ticket with its parts together
`daw whole <ID>` SHALL run the test of each criterion of this repository's parts on the default branch with every part merged, write a row of `## Whole` for each with its test, its result, the commit looked at and every merge of every part, and write `Closed` in the record when that one run answers every criterion of the ticket `met`. It exits 0 when every criterion of this repository is met, and 1 when one is not, which it records beside the part it opened for it or the reason it opened none.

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

### Requirement: It opens one more part for what is not met
When criteria of this repository are not met, `daw whole` SHALL move exactly those, in the commit that writes the results, to one new part: the letter after the record's last one, in this repository, `active`, waiting on no other part, with a reason that names the commit, each criterion, what came of it and its test. It SHALL write the part's letter in `Opened by the check` and print the part, its criteria and the commands that say why it was opened and what is next.

#### Scenario: A test fails, is skipped or does not exist
- **WHEN** every part is merged and the test of one criterion fails, is skipped or is not there
- **THEN** the ticket stays open and one part opens with that criterion alone, the part that had it keeps the others or is left with none, and `daw whole` is refused until the new part is over
- **TEST** tests/test_split_whole.py::test_c2_a_criterion_not_met_opens_one_more_part_with_it_alone

#### Scenario: Several criteria are not met
- **WHEN** criteria of more than one part are not met
- **THEN** one part takes them all, in order
- **TEST** tests/test_split_whole.py::test_c2_every_criterion_not_met_goes_to_the_one_part_in_order
- **TEST** tests/test_split_whole.py::test_c2_reopen_takes_the_letter_after_the_last_and_waits_on_nobody

#### Scenario: It fails again
- **WHEN** the part that was opened is over and a criterion is still not met
- **THEN** a second part opens with it
- **TEST** tests/test_split_whole.py::test_c2_what_fails_again_opens_a_second_part

#### Scenario: Another repository has a part
- **WHEN** a criterion of this repository is not met and another repository has a part
- **THEN** the new part is in this repository, and the other's part and its results stay as they were
- **TEST** tests/test_split_whole.py::test_c2_with_a_part_in_another_repository_the_new_one_is_in_this

#### Scenario: The record moved during the push
- **WHEN** another clone writes the record while this one pushes, and its parts stay the same
- **THEN** the part opens once, on the record as the other left it
- **TEST** tests/test_split_whole.py::test_c2_a_push_that_lost_its_race_opens_it_on_the_new_tip

### Requirement: It opens two parts at most and then parks the ticket
When criteria are not met and two parts were opened already, counting one that was dropped since, or no letter is left after `z`, `daw whole` SHALL open none: it writes `Stopped` in the record, one line with the limit it met, the commit, the criteria and why, parks the ticket with `gate-limit` and that line unless it is parked already, and exits 1. The checkout it runs in SHALL stay on its branch and its commit, with its files as they were.

#### Scenario: A third failure
- **WHEN** two parts were opened already and a criterion is not met
- **THEN** no part opens, the record says `Stopped`, the ticket is parked on its branch on origin with the same reason, the checkout does not move and no temporary worktree is left
- **TEST** tests/test_split_whole.py::test_c4_a_third_failure_opens_nothing_and_parks_the_parent_with_why
- **TEST** tests/test_split_whole.py::test_c4_reopen_stops_after_two_or_with_no_letter_left

#### Scenario: The ticket is parked already
- **WHEN** it stops and origin has the ticket parked, for this or for another reason
- **THEN** that park stays as it is, and the command says so
- **TEST** tests/test_split_whole.py::test_c4_asked_again_it_writes_nothing_and_leaves_the_park_there_is
- **TEST** tests/test_split_whole.py::test_c4_a_parent_parked_for_something_else_stays_so

#### Scenario: A fix is merged after it stopped
- **WHEN** every criterion is met once a fix is merged
- **THEN** `Stopped` goes, `Opened by the check` stays and the ticket closes; it stays parked until a person unparks it
- **TEST** tests/test_split_whole.py::test_c4_a_fix_merged_after_closes_it_and_stopped_goes

#### Scenario: Another repository's criterion is not met
- **WHEN** every criterion of this repository is met and a row of another says `not met`
- **THEN** `Stopped` stays and is shown after what keeps the ticket open, which it never does by itself
- **TEST** tests/test_split_whole.py::test_c4_with_what_another_repository_did_not_meet_it_is_stopped_still
- **TEST** tests/test_split_whole.py::test_c4_standing_says_it_is_stopped_last_and_never_alone

### Requirement: A park that cannot be made leaves the record written
When the ticket cannot be parked, `daw whole` SHALL keep what it wrote in the record, say on stderr why the park was not made and exit 1, and the next `daw whole` that stops SHALL try the park again.

#### Scenario: The ticket's branch is missing or cannot be written
- **WHEN** neither this repository nor origin has the ticket's branch, or origin refuses the push of the park
- **THEN** the record has the results and `Stopped`, nothing of the park is left, and a later run parks the ticket once it can
- **TEST** tests/test_split_whole.py::test_c4_a_park_that_cannot_be_made_never_hides_what_was_written

### Requirement: The notes of a part say the reasons about it
`daw notes <ID><letter>` SHALL print the reasons the record has about that part, and about no other, before the text of its criteria.

#### Scenario: The check opened the part
- **WHEN** the notes of a part that `daw whole` opened are asked for
- **THEN** they say which criteria were not met, why and at which commit
- **TEST** tests/test_split_whole.py::test_c2_notes_of_the_part_say_why_it_was_opened

#### Scenario: The split gave the part a reason
- **WHEN** the plan of the split gave reasons to some parts
- **THEN** each part's notes print its own, and those of a part with none have no such table
- **TEST** tests/test_split_parts.py::test_281_c2_notes_of_a_part_say_the_reasons_about_it_and_of_no_other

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
A record split by part SHALL keep `## Whole`, `Opened by the check`, `Stopped` and `Closed` through every command that writes it, and DAW SHALL refuse, naming the record, a row, a line or a stamp that breaks their format, and any of them in a record that is not split by part. A part that is `done` may have no criteria only in a record with `Opened by the check`.

#### Scenario: Another command writes the record
- **WHEN** `daw part`, `daw contract`, `daw block` or a park writes the record
- **THEN** `## Whole`, `Opened by the check`, `Stopped` and `Closed` stay as they were
- **TEST** tests/test_split_whole.py::test_c1_every_other_writer_keeps_them

#### Scenario: The format is broken
- **WHEN** a criterion has two rows, or a result, a commit, a merge or the stamp is not of its form
- **THEN** the record is refused, naming what is wrong
- **TEST** tests/test_split_whole.py::test_c1_a_whole_that_breaks_a_rule_is_refused_by_line

#### Scenario: The parts it opened are not of their form
- **WHEN** `Opened by the check` names no part, one twice or more than two, or a part has no criteria and is open, or is `done` with none opened
- **THEN** the record is refused, naming what is wrong
- **TEST** tests/test_split_whole.py::test_c2_a_record_with_opened_parts_that_breaks_a_rule_is_refused

#### Scenario: The reason it stopped is not one plain line
- **WHEN** `Stopped` is empty or holds a `|`, a newline or a control character
- **THEN** the record is refused; beside `Closed` it is not
- **TEST** tests/test_split_whole.py::test_c4_a_stopped_that_is_not_one_plain_line_is_refused

#### Scenario: The record is not split by part
- **WHEN** a record that is not split by part has any of them
- **THEN** it is refused
- **TEST** tests/test_split_whole.py::test_c1_only_a_record_by_part_has_them
