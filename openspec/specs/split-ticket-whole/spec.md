# split-ticket-whole

## Purpose

What `daw whole <ID>` does with a ticket split by part once its parts are merged: it asks the ticket's whole PRD of the code with every part together, with the test of the whole flow the ticket's split names, keeps the answer in the ticket's record on the branch `daw/tickets`, and opens one more part for what is not met, or parks the ticket. Until that answer closes the ticket, whoever is asked about it says that it is merged and not checked yet.

## Requirements

### Requirement: It checks a split ticket with its parts together
`daw whole <ID>` SHALL run the test of each criterion of this repository's parts on the default branch with every part merged, and the test of the whole flow when the part that carries it is of this repository; write a row of `## Whole` for each, the flow's named `flow`, with its test, its result, the commit looked at and every merge of every part; and write `Closed` once every criterion of the ticket, and the whole flow where the record names it, have a result that is `met` and is not old. It exits 0 when everything it asked is met, and 1 when something is not, recorded with the part it opened or why it opened none.

#### Scenario: Every criterion is met
- **WHEN** every part is merged and the test of every criterion passes on the default branch
- **THEN** the record holds the commit and the result of each criterion, and `Closed`, in one commit, and the command exits 0
- **TEST** tests/test_split_whole.py::test_c1_every_criterion_met_closes_the_parent_and_records_each
- **TEST** tests/test_split_whole.py::test_c5_the_last_repository_checked_closes_it

#### Scenario: A criterion is not met
- **WHEN** the test of a criterion fails
- **THEN** its row says `not met` and why, the ticket stays open, the command exits 1, and what the test printed is shown in the terminal and never written in the record
- **TEST** tests/test_split_whole.py::test_c1_a_criterion_that_fails_is_recorded_and_the_parent_stays_open

#### Scenario: The parts pass and the whole flow does not
- **WHEN** the test of every criterion passes and the test of the whole flow fails, or is not there
- **THEN** the row `flow` says `not met` and why, the command exits 1 and the ticket stays open until a later check finds the flow met
- **TEST** tests/test_split_whole_flow.py::test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent
- **TEST** tests/test_split_whole_flow.py::test_c3_a_flow_nobody_wrote_is_missing_and_keeps_it_open

#### Scenario: The record names no whole flow
- **WHEN** the ticket was split with no test of the whole flow
- **THEN** it is checked and closed by its criteria alone
- **TEST** tests/test_split_whole.py::test_c1_every_criterion_met_closes_the_parent_and_records_each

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
With a part in another repository, `daw whole` SHALL write the rows of its own repository, keep those of the others, and write `Closed` once every criterion, of any repository, and the whole flow have a result that is met and is not old; until then it SHALL say what is missing and where. The whole flow is asked of the repository of the part that carries it, and a result of any other repository is no answer for it.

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

#### Scenario: Another repository carries the whole flow
- **WHEN** the part that carries the whole flow is in another repository
- **THEN** its test is not run here, its row is kept as that repository wrote it, and the ticket stays open while it is missing or not met
- **TEST** tests/test_split_whole_flow.py::test_c3_the_flow_of_another_repository_is_asked_there_and_kept
- **TEST** tests/test_split_whole.py::test_282_standing_asks_the_flow_of_the_repository_of_the_part_that_carries_it

#### Scenario: This repository took the whole flow over
- **WHEN** a part of this repository carries the whole flow and the record has a result of it from another repository
- **THEN** it is missing until it is checked here, and then this repository's row takes the place of the other
- **TEST** tests/test_split_whole_flow.py::test_c3_the_flow_carried_here_is_asked_here_whatever_another_answered

### Requirement: It closes from the results recorded without running a test
`daw whole <ID> --close` SHALL run no test and look at no checkout: it asks the forge what merged for each part and writes `Closed`, with exit 0, when every criterion, and the whole flow, have a result that is met and is not old; otherwise it SHALL exit 2, write nothing and name each criterion that stands in the way, and `flow` when the whole flow does, with its repository.

#### Scenario: Only one of two repositories was checked
- **WHEN** a ticket has parts in two repositories, one of them has no result, and its close is asked for
- **THEN** it is refused, naming each criterion of the other repository and that repository, and nothing is written
- **TEST** tests/test_split_whole.py::test_c5_a_close_is_refused_naming_the_repository_with_no_result

#### Scenario: The whole flow has no result, or is not met
- **WHEN** the close is asked for and the whole flow was not checked, or is what is not met
- **THEN** it is refused naming `flow` and its repository
- **TEST** tests/test_split_whole_flow.py::test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent
- **TEST** tests/test_split_whole_flow.py::test_c3_the_whole_flow_that_keeps_failing_stops_as_a_criterion_does

#### Scenario: Every result is there and met
- **WHEN** every criterion has a result that is met and no part merged since
- **THEN** the ticket is closed, from any clone and whatever its checkout holds, and asking again says since when
- **TEST** tests/test_split_whole.py::test_c5_a_close_from_what_is_recorded_runs_nothing
- **TEST** tests/test_split_whole.py::test_c5_it_may_be_closed_from_a_repository_with_no_part

#### Scenario: A ticket that stopped has nothing left that is not met
- **WHEN** the record says `Stopped`, and a person dropped the part whose criterion was not met
- **THEN** the ticket is closed and `Stopped` goes
- **TEST** tests/test_split_whole.py::test_c5_a_close_takes_off_why_it_was_stopped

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

### Requirement: It opens one more part for what is not met
When criteria of this repository are not met, `daw whole` SHALL move exactly those, and when the whole flow alone is not, the criteria of the part that carries it, in the commit that writes the results, to one new part: the letter after the record's last one, in this repository, `active`, waiting on no other part, with a reason that names the commit, each criterion and the flow that are not met, what came of each and its test. A new part in the repository of the part that carried the whole flow SHALL carry it from then on. It SHALL write the part's letter in `Opened by the check` and print the part, its criteria and the commands that say why it was opened and what is next.

#### Scenario: A test fails, is skipped or does not exist
- **WHEN** every part is merged and the test of one criterion fails, is skipped or is not there
- **THEN** the ticket stays open and one part opens with that criterion alone, the part that had it keeps the others or is left with none, and `daw whole` is refused until the new part is over
- **TEST** tests/test_split_whole.py::test_c2_a_criterion_not_met_opens_one_more_part_with_it_alone

#### Scenario: Several criteria are not met
- **WHEN** criteria of more than one part are not met
- **THEN** one part takes them all, in order
- **TEST** tests/test_split_whole.py::test_c2_every_criterion_not_met_goes_to_the_one_part_in_order
- **TEST** tests/test_split_whole.py::test_c2_reopen_takes_the_letter_after_the_last_and_waits_on_nobody

#### Scenario: The whole flow alone is not met
- **WHEN** every criterion is met and the test of the whole flow is not
- **THEN** one part opens with the criteria of the part that carried the flow, which is done and left with none, and carries the flow
- **TEST** tests/test_split_whole_flow.py::test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent

#### Scenario: The whole flow is not met beside a criterion
- **WHEN** a criterion and the whole flow are not met
- **THEN** the criterion alone moves, and the reason names both; the flow moves with it unless it is carried in another repository
- **TEST** tests/test_split_whole.py::test_282_reopen_moves_the_criteria_not_met_and_else_those_of_the_part_with_the_flow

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
When criteria, or the whole flow, are not met and two parts were opened already, counting one that was dropped since, or no letter is left after `z`, `daw whole` SHALL open none: it writes `Stopped` in the record, one line with the limit it met, the commit, the criteria and why, parks the ticket with `gate-limit` and that line unless it is parked already, and exits 1. The checkout it runs in SHALL stay on its branch and its commit, with its files as they were.

#### Scenario: A third failure
- **WHEN** two parts were opened already and a criterion is not met
- **THEN** no part opens, the record says `Stopped`, the ticket is parked on its branch on origin with the same reason, the checkout does not move and no temporary worktree is left
- **TEST** tests/test_split_whole.py::test_c4_a_third_failure_opens_nothing_and_parks_the_parent_with_why
- **TEST** tests/test_split_whole.py::test_c4_reopen_stops_after_two_or_with_no_letter_left

#### Scenario: The whole flow is what fails for the third time
- **WHEN** two parts were opened already and the whole flow alone is not met
- **THEN** no part opens, and `Stopped` names the flow and its test
- **TEST** tests/test_split_whole_flow.py::test_c3_the_whole_flow_that_keeps_failing_stops_as_a_criterion_does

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

### Requirement: The notes of the part that carries the whole flow say its test
`daw notes <ID><letter>` SHALL say, before the criteria of the part that carries the whole flow, that it carries it and the test, and SHALL say it of no other part.

#### Scenario: The notes of two parts are asked for
- **WHEN** one of them carries the whole flow
- **THEN** its notes name the test, and the other's do not
- **TEST** tests/test_split_whole_flow.py::test_c3_the_notes_of_the_part_that_carries_it_say_its_test_and_no_others_do

### Requirement: The plan of a split names the test of the whole flow and who carries it
`daw split` SHALL take the plan's key `flow`, `{"part": "<letter>", "test": "<path::name>"}`, refuse a plan without it unless the ticket is a `DOC-`, and refuse one whose part does not wait, directly or through others, on every other part, naming those it does not wait on. It SHALL write the line `Flow` in the record and show the test and its part in what it prints.

#### Scenario: The last part carries it
- **WHEN** the plan names a test and the part that waits on every other, directly or through others
- **THEN** the split is written with `Flow`, and `--check` and the split show the same part and test
- **TEST** tests/test_split_whole_flow.py::test_c3_green_parts_whose_whole_flow_fails_do_not_close_the_parent
- **TEST** tests/test_split_parts.py::test_c1_eleven_criteria_in_one_repository_become_parts_each_with_its_ticket

#### Scenario: The flow of the plan is wrong
- **WHEN** the part is none of the plan's or is not the last, the test is not `path::name` in one plain line, or the key has another shape
- **THEN** the split is refused naming the fault, and nothing is pushed
- **TEST** tests/test_split_whole_flow.py::test_c3_a_plan_whose_flow_is_not_the_last_parts_is_refused

#### Scenario: The ticket is a DOC
- **WHEN** the plan of a `DOC-` ticket has no `flow`
- **THEN** it is split without one; any other ticket is refused, and a DOC ticket that names a flow is held to the same rules
- **TEST** tests/test_split_whole_flow.py::test_c3_only_a_doc_ticket_is_split_with_no_test_of_the_whole_flow

#### Scenario: Somebody writes a plan from the documents
- **WHEN** the plans that `docs/TICKET-RECORDS.md` and `daw_split.py` show are checked
- **THEN** both name a flow and have no fault, and § Split Protocol asks for it
- **TEST** tests/test_split_whole_flow.py::test_c3_the_documents_say_a_plan_that_daw_split_takes

### Requirement: A dropped part hands on the test of the whole flow
When the part that carries the whole flow is dropped, DAW SHALL give it, in the same write, to the last open part, the one no other open part waits on and of several the last letter; with none open, to a done part that takes a criterion, in the same repository first; and with none of those it SHALL take out the line `Flow` and its row of `## Whole`. After the drop of any part, an open part that carries the flow SHALL wait on every other open part. `daw part` says who carries it now, or that it went.

#### Scenario: Parts are open
- **WHEN** the part that carries the flow is dropped and others are open
- **THEN** the last of them carries it and waits on the others
- **TEST** tests/test_split_whole_flow.py::test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left

#### Scenario: Only done parts are left
- **WHEN** the part that carries the flow is dropped and the others are done
- **THEN** one that takes a criterion carries it, in the same repository if there is one
- **TEST** tests/test_split_whole_flow.py::test_c3_a_dropped_part_hands_the_flow_to_the_last_one_left
- **TEST** tests/test_split_whole_flow.py::test_c3_a_done_part_left_with_no_criterion_does_not_take_the_flow_over

#### Scenario: No part is left to carry it
- **WHEN** no other part takes a criterion
- **THEN** the flow and its result leave the record, and the command says so
- **TEST** tests/test_split_whole_flow.py::test_c3_with_no_part_left_to_carry_it_the_flow_goes_with_what_came_of_it

#### Scenario: Another part is dropped
- **WHEN** a part is dropped through which the one with the flow waited on another
- **THEN** it waits on that other by itself
- **TEST** tests/test_split_whole_flow.py::test_c3_the_part_that_carries_it_is_the_last_one_after_any_drop

### Requirement: It runs each criterion's own test once and alone
`daw whole` SHALL take the test of a criterion from the `- **TEST**` line of its scenario in its part's OpenSpec change, open or archived, and that of the whole flow from the record's line `Flow`, and run each once, alone, with `tests.local` or with the command of the level that part's Spec marks it with. When the Spec of the part that carries the flow does not mark its test, the level is that of the last part of this repository whose Spec does.

#### Scenario: Two criteria have the same test
- **WHEN** two criteria name one test
- **THEN** it runs once, and each of them has its result
- **TEST** tests/test_split_whole.py::test_c1_each_test_runs_once_and_alone_and_two_criteria_share_it

#### Scenario: The Spec marks the test with a level
- **WHEN** the part's Spec or fix-plan marks the test with a level that has a command
- **THEN** it runs with that command
- **TEST** tests/test_split_whole.py::test_c1_a_test_runs_with_the_command_of_the_level_its_spec_marks

#### Scenario: A Spec marks the test of the whole flow
- **WHEN** the Spec of the part that carries it marks the test with a level, or only that of another part of this repository does
- **THEN** it runs once, with the command of the first's level, or else of the last part that marks it
- **TEST** tests/test_split_whole_flow.py::test_c3_the_flow_runs_once_with_the_command_of_the_level_a_spec_marks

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
`daw whole` SHALL refuse to write, with exit 2, when the parts of the record, the whole flow it names or the commit checked out changed while the tests ran, and SHALL leave a record that is already closed as it is.

#### Scenario: The parts changed meanwhile
- **WHEN** a part of the record, or its whole flow, changes while the tests run
- **THEN** nothing is written over it
- **TEST** tests/test_split_whole.py::test_c1_rows_that_changed_while_the_tests_ran_are_not_written_over
- **TEST** tests/test_split_whole_flow.py::test_c3_a_flow_that_changed_while_the_tests_ran_is_not_written_over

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
A record split by part SHALL keep `Flow`, `## Whole`, `Opened by the check`, `Stopped` and `Closed` through every command that writes it, and DAW SHALL refuse, naming the record, a row, a line or a stamp that breaks their format, and any of them in a record that is not split by part. A part that is `done` may have no criteria only in a record with `Opened by the check`. `Flow` names a part that was not dropped and takes a criterion, and `## Whole` has a row `flow` only beside it.

#### Scenario: Another command writes the record
- **WHEN** `daw part`, `daw contract`, `daw block` or a park writes the record
- **THEN** `Flow`, `## Whole`, `Opened by the check`, `Stopped` and `Closed` stay as they were
- **TEST** tests/test_split_whole.py::test_c1_every_other_writer_keeps_them

#### Scenario: The format is broken
- **WHEN** a criterion has two rows, or a result, a commit, a merge or the stamp is not of its form
- **THEN** the record is refused, naming what is wrong
- **TEST** tests/test_split_whole.py::test_c1_a_whole_that_breaks_a_rule_is_refused_by_line

#### Scenario: The whole flow is not of its form
- **WHEN** `Flow` names no part, one that was dropped or takes no criterion, or a test that is not `path::name` in one plain line, or `## Whole` has a row `flow` twice or with no such line
- **THEN** the record is refused, naming what is wrong, and no command writes it
- **TEST** tests/test_split_whole.py::test_282_a_flow_that_breaks_a_rule_is_refused
- **TEST** tests/test_split_whole.py::test_282_nothing_writes_a_flow_that_breaks_a_rule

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
