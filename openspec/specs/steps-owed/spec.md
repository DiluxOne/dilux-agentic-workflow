# steps-owed

## Purpose

Which steps a ticket opened with a type owes by what its branch really changed, beside what its box, its cause and its Spec name, and who asks for them, how one that comes up halfway is earned, and the e2e test a changed screen owes before VERIFY closes.

## Requirements

### Requirement: It asks for the steps of the files the branch really changed
Once a ticket entered CODE, DAW SHALL work out its steps from the files that differ from the merge base with the default branch, in the working tree, in the index and the new ones git would take, beside the files it names. `daw steps <ID>`, `transition.py` and both hooks SHALL ask it, and refuse the next forward edge of a ticket whose earlier edge passed a gate it owes now, naming the step, the rule, the file and the phase to go back to.

#### Scenario: A command changed a sensitive file no document names
- **WHEN** a ticket in CODE that passed the threat model has a file in an authentication path that a shell command wrote, and CODE ends
- **THEN** the edge is refused and nothing moves, the refusal names the step, the file and PLAN, and the ticket goes on once it went back and earned the threat model
- **TEST** tests/test_steps_real.py::test_c3_the_step_is_asked_when_code_ends_and_earned_by_going_back

#### Scenario: The edge is written by hand
- **WHEN** the state is written with that edge in it, before or after the write lands
- **THEN** each hook refuses it naming the step and the file
- **TEST** tests/test_steps_real.py::test_both_hooks_ask_the_edge_out_of_code

#### Scenario: The ticket did not enter CODE
- **WHEN** a ticket in DEFINE or PLAN that never entered CODE has changed files
- **THEN** only the files it names count, and one that went back from CODE is still asked about what it changed
- **TEST** tests/test_steps_real.py::test_before_code_only_the_named_files_count

#### Scenario: A file changed in any way git knows
- **WHEN** a file is modified, staged, renamed, removed, or new and not ignored
- **THEN** it counts, a rename as its two paths, also when it was undone in the working tree and is still staged
- **TEST** tests/test_steps_real.py::test_changed_reads_the_tree_the_index_and_what_git_would_take

#### Scenario: The type or the number of files asks for the step
- **WHEN** a step is owed because the files are no longer only documentation, or because a BUG changes more files than its limit
- **THEN** the step still names a file that brought it
- **TEST** tests/test_steps_real.py::test_a_step_the_type_asks_for_names_a_file_that_brought_it

### Requirement: What changed only adds to what the ticket named
The files the branch changed SHALL add steps and SHALL NOT take one out, nor change the rule or the file of a step that was owed already.

#### Scenario: A sensitive file was named and never touched
- **WHEN** the Spec names a file in an authentication path, the branch did not change it, and the ticket closes
- **THEN** its threat model is still owed: the edge that closes it is refused, and `daw verify` fails the closed ticket, both naming the file
- **TEST** tests/test_steps_real.py::test_c4_when_the_ticket_closes_its_threat_model_is_still_owed
- **TEST** tests/test_steps_real.py::test_c4_a_sensitive_file_named_and_never_touched_is_owed_in_every_phase

#### Scenario: A step was owed already
- **WHEN** the branch changes more files that ask for the same step
- **THEN** the step keeps its rule and its file
- **TEST** tests/test_steps_real.py::test_c4_what_changed_moves_no_step_that_was_owed_already

### Requirement: It counts only the ticket's own changes
DAW SHALL leave out of what the ticket changed what a merge of the default branch brings, and what DAW writes by itself: the folder of its tickets, its runtime, the Markdown documents of its phases, and the lines its hooks add to `.gitignore`.

#### Scenario: The default branch is brought into the ticket's
- **WHEN** the default branch changed a sensitive file and is merged into the ticket's branch
- **THEN** the ticket owes what it owed before, while the merge is open and once it is committed, and a change of its own to that file counts
- **TEST** tests/test_steps_real.py::test_c5_what_the_default_branch_brings_is_not_the_tickets

#### Scenario: A change is made inside an open merge
- **WHEN** a file is left different from what the merge brings, in the working tree or in the index
- **THEN** it is the ticket's change
- **TEST** tests/test_steps_real.py::test_c5_in_an_open_merge_the_tickets_own_changes_count

#### Scenario: A file beside DAW's own
- **WHEN** a script is under the folder of DAW's documents, or `.gitignore` gains a line no hook adds
- **THEN** it counts as the ticket's
- **TEST** tests/test_steps_real.py::test_changed_leaves_out_what_daw_writes_and_nothing_beside_it
- **TEST** tests/test_steps_real.py::test_changed_leaves_out_gitignore_only_for_the_lines_a_hook_appends

### Requirement: The block marker does not move over a step that came up
`transition.py --block` and both hooks SHALL refuse to move the block marker while an edge the ticket stands on passed a gate it owes now, and SHALL ask nothing when the marker stays where it was.

#### Scenario: A block changed a sensitive file
- **WHEN** a block of a ticket that passed the threat model changed a file in an authentication path, and the marker is moved with the helper
- **THEN** the marker stays, and the refusal names the step, the file and the phase to go back to
- **TEST** tests/test_steps_real.py::test_the_helper_moves_no_marker_over_a_step_that_came_up

#### Scenario: The marker is moved by hand
- **WHEN** the state is written with another marker, before or after the write lands
- **THEN** each hook refuses it, and a tool call that leaves the marker where it was goes through
- **TEST** tests/test_steps_real.py::test_both_hooks_ask_the_block_marker

#### Scenario: The ticket goes back to earn the step
- **WHEN** the marker is cleared by the edge that goes back a phase
- **THEN** the edge is taken
- **TEST** tests/test_steps_real.py::test_the_way_back_is_never_refused_for_the_step_it_earns

### Requirement: `daw verify` asks it of the commits alone
`daw verify` SHALL work out what the ticket changed from its commits against the merge base, and SHALL fail naming the file when an edge or the receipt of no change passed a step that it owes.

#### Scenario: A sensitive file nobody modelled is in the pull request
- **WHEN** the branch commits a file in an authentication path and its ticket passed the threat model
- **THEN** the journal's check fails naming the step and the file, and a file that is only in the checkout changes nothing
- **TEST** tests/test_steps_real.py::test_c3_daw_verify_fails_in_ci_naming_the_file_nobody_modelled

#### Scenario: The ticket is closed
- **WHEN** code is committed on the branch of a documentation ticket that is closed
- **THEN** its journal and its receipt of no change both fail
- **TEST** tests/test_steps_real.py::test_c3_a_closed_ticket_fails_it_too_in_its_journal_and_its_receipt

### Requirement: It never takes an unanswered question for an unchanged branch
When git does not say what the branch changed, or there is no merge base, DAW SHALL owe every step with the reason in each rule, and `daw verify` SHALL give no verdict, which fails.

#### Scenario: Git does not answer
- **WHEN** a question to git fails while a ticket in CODE is worked out
- **THEN** every step is owed and each rule says why, and of the commits alone there is no answer
- **TEST** tests/test_steps_real.py::test_changed_that_git_does_not_answer_is_no_empty_answer

#### Scenario: The checkout has no default branch
- **WHEN** `daw verify` runs where nothing names the default branch
- **THEN** the journal and the receipt are no verdict, and say so
- **TEST** tests/test_steps_real.py::test_c3_a_closed_ticket_fails_it_too_in_its_journal_and_its_receipt

### Requirement: The blocks say which step wants a Spec that is not there
When a ticket with no Spec comes to owe one, `daw blocks` SHALL refuse to start and name the step, the rule, the file and PLAN, and SHALL go on with no blocks for one that owes none.

#### Scenario: A changed file asks for a Spec
- **WHEN** a ticket with no Spec changed a file that owes one
- **THEN** the blocks are refused naming the file, and not as a document that cannot be read
- **TEST** tests/test_steps_real.py::test_the_blocks_say_which_step_wants_the_spec_that_is_not_there

### Requirement: A sensitive file is not written before its threat model
While an edge the ticket stands on passed the threat model and nobody earned it since, the write hook SHALL refuse a write to a file that owes one, naming the file, the rule, the step, the other passed steps the file owes and the commands that earn it. It SHALL ask nothing of a file DAW writes by itself, of one git ignores, nor of a ticket of version 1 of the graph, and it SHALL refuse the write when git does not say whether the file is ignored or the recorded rules cannot be read.

#### Scenario: A bug goes to write an authentication file
- **WHEN** a BUG in CODE that passed the threat model goes to write a file in an authentication path
- **THEN** the write is refused naming the step and its commands, and it goes through once the threat model is claimed, in the same ticket, branch and phase
- **TEST** tests/test_steps_added.py::test_c1_the_write_is_stopped_and_goes_on_in_the_same_ticket_and_branch

#### Scenario: Any of the tools goes to write it
- **WHEN** the write reaches the hook as Claude Code, Copilot, Cursor, Gemini, Codex or OpenCode sends it
- **THEN** it is refused with the same commands, and recorded
- **TEST** tests/test_steps_added.py::test_each_tool_is_stopped_through_the_one_hook

#### Scenario: The write is none of its business
- **WHEN** the file is DAW's own, ignored by git, plain code, one that owes a Spec and no threat model, or outside the repository, or the tool only reads
- **THEN** the write hook does not refuse it for this reason
- **TEST** tests/test_steps_added.py::test_what_the_stop_does_not_ask_about

#### Scenario: The ticket is not past the edge that passes it
- **WHEN** the ticket is in PLAN, or it is closed
- **THEN** no write is refused for this reason, and in CODE and in CLOSEOUT it is
- **TEST** tests/test_steps_added.py::test_the_stop_is_for_a_ticket_past_the_edge_that_passed_it

#### Scenario: The ticket is no bug
- **WHEN** a TASK that passed its Spec and its threat model goes to write such a file
- **THEN** the refusal says that the Spec comes first, and gives its commands before the threat model's
- **TEST** tests/test_steps_added.py::test_a_type_with_no_cause_is_told_that_the_spec_comes_first

#### Scenario: The rules cannot be read
- **WHEN** the config the ticket recorded does not hold
- **THEN** every step is owed, and the write is refused saying so
- **TEST** tests/test_steps_added.py::test_rules_nobody_can_read_stop_the_write

### Requirement: A step that came up after its phase is earned where the ticket stands
In CODE, VERIFY and CLOSEOUT, `transition.py --claim` SHALL take a gate that an edge the ticket stands on passed and that the ticket owes now, with its receipt and, for a Spec, the impact scan. It SHALL set the gate and add its claim event, and leave the phase, the commits, the receipts, the spent records and the block marker as they are. `transition.py` and both hooks SHALL refuse such a claim of any other gate.

#### Scenario: The ticket closes with a step added halfway
- **WHEN** a BUG earned a threat model and a Spec in CODE and closes
- **THEN** its earlier commits, its receipts and its block marker are the same ones, and it never went back a phase
- **TEST** tests/test_steps_added.py::test_c2_its_earlier_commits_receipts_and_marker_are_the_same_ones

#### Scenario: The claim is not due
- **WHEN** the gate has no receipt, the ticket does not owe it, no edge passed it, or it is a Spec with no impact scan
- **THEN** the claim is refused and the state does not move
- **TEST** tests/test_steps_added.py::test_the_helper_claims_only_what_was_passed_and_is_owed

#### Scenario: The claim is written by hand
- **WHEN** the state is written with such a claim, before or after the write lands
- **THEN** each hook takes it from CODE on when the step is owed, and refuses it when it is not
- **TEST** tests/test_steps_added.py::test_both_hooks_take_the_claim_from_code_on

#### Scenario: The ticket is still before CODE
- **WHEN** a gate its edge passed is claimed in PLAN
- **THEN** it is refused, and an event left there earns nothing
- **TEST** tests/test_steps_added.py::test_a_gate_is_claimed_late_only_from_code_on_and_if_an_edge_passed_it

#### Scenario: A change is claimed in CLOSEOUT
- **WHEN** a DOC claims its OpenSpec change after the edge into CLOSEOUT
- **THEN** the claim is taken, what the change was approved against is recorded, and the helper says to go back to VERIFY and take that edge again
- **TEST** tests/test_steps_added.py::test_a_change_claimed_in_closeout_is_applied_by_the_edge_taken_again

### Requirement: A gate claimed after its phase counts as earned
The next edge, the block marker and `daw verify` SHALL take as earned a passed gate whose claim event comes after the edge that passed it and, while the ticket is open, that the state holds. While the gate is owed and not earned, the refusal of the edge and of the marker SHALL give, from CODE on, the commands that earn it, beside the phase to go back to.

#### Scenario: The edge asks for a step nobody earned
- **WHEN** a ticket in CODE takes its next edge owing a step an earlier one passed
- **THEN** the refusal offers the claim in CODE, and out of PLAN it offers only going back
- **TEST** tests/test_steps_added.py::test_the_claim_is_offered_only_where_it_is_taken

#### Scenario: The pull request is checked
- **WHEN** `daw verify` runs on a clone of that closed ticket
- **THEN** it passes, with the impact scan in the ticket's evidence, and it fails when the record of the step is taken out of the journal
- **TEST** tests/test_steps_added.py::test_c2_daw_verify_passes_it_on_a_clone

#### Scenario: Half of a claim
- **WHEN** the state holds the gate with no event after the edge, or the event with no gate
- **THEN** the step is still owed
- **TEST** tests/test_steps_added.py::test_an_event_or_a_gate_alone_earns_nothing

### Requirement: The record says which file added a step
The journal SHALL hold one `step-added` line for each file that made a step owed after its edge passed it, with the steps, the rule, the phase and the moment: written when a write is refused, and, for a file git tracks, when the block marker or a forward edge is asked for, before its verdict. `history.md` SHALL show it among the transitions. From then on its file SHALL count in what the ticket owes, whether it is there or not.

#### Scenario: The step was added at a refused write
- **WHEN** the ticket of that write closes
- **THEN** the journal and `history.md` name the steps, the moment and the file, after the edge that passed them and before the claim that earned them
- **TEST** tests/test_steps_added.py::test_c2_the_record_says_which_file_asked_for_it

#### Scenario: The file asks again
- **WHEN** the same write is refused again, and the marker and the edge find the file
- **THEN** there is still one line for it
- **TEST** tests/test_steps_added.py::test_a_path_has_one_line_however_often_it_asks

#### Scenario: A command wrote the file
- **WHEN** the block marker or the edge finds a file no hook saw
- **THEN** it is recorded once git tracks it, and a preview records nothing
- **TEST** tests/test_steps_added.py::test_the_marker_and_the_edge_record_a_tracked_file_and_a_preview_nothing
- **TEST** tests/test_steps_added.py::test_both_hooks_record_the_file_at_the_marker_and_at_the_edge

#### Scenario: The file is committed after its step was earned
- **WHEN** the next forward edge is taken
- **THEN** the record names it before that edge
- **TEST** tests/test_steps_added.py::test_a_file_committed_after_its_step_was_earned_is_named_too

#### Scenario: The file is not there
- **WHEN** the refused file was never written
- **THEN** its steps are owed, of the working tree and of the commits alone
- **TEST** tests/test_steps_added.py::test_a_recorded_path_counts_though_the_file_is_not_there

#### Scenario: A file name with a line break
- **WHEN** the refused file has one in its name
- **THEN** `history.md` shows it escaped, on one line
- **TEST** tests/test_steps_added.py::test_a_path_cannot_write_a_line_of_its_own

#### Scenario: A block's own run
- **WHEN** the write is refused in the worktree of one block of several
- **THEN** nothing is recorded there
- **TEST** tests/test_steps_added.py::test_a_blocks_own_run_is_refused_and_writes_no_record

### Requirement: VERIFY does not close on a changed screen with no e2e test
`transition.py` and both hooks SHALL refuse the edge VERIFY → CLOSEOUT of a ticket opened with a type that changed a screen and has no e2e test for it, once it owes no step an edge passed. The refusal SHALL name the screens, the globs of `asks` and of `paths`, and the ways out: add or edit a test in CODE, or mark in PLAN one that is there.

#### Scenario: The ticket closes VERIFY with no e2e test
- **WHEN** a ticket in VERIFY that changed a screen takes the edge to CLOSEOUT with `transition.py`
- **THEN** it is refused and nothing moves, and it is taken once its Spec marks an e2e test that is there
- **TEST** tests/test_steps_screen.py::test_c6_verify_closes_only_once_an_e2e_test_goes_with_the_screen

#### Scenario: The edge that closes VERIFY is written by hand
- **WHEN** the state is written with that edge in it, before or after the write lands
- **THEN** each hook refuses it naming the screen, and neither does once an e2e test is added or edited, nor on the edges into VERIFY and back to CODE
- **TEST** tests/test_steps_screen.py::test_c6_a_state_written_by_hand_is_refused_by_both_hooks

#### Scenario: The ticket owes a step too
- **WHEN** an edge passed a gate the ticket owes now
- **THEN** the refusal is the step's, and the screen is asked about once it is earned
- **TEST** tests/test_steps_screen.py::test_c6_a_step_the_ticket_owes_is_refused_before_it

#### Scenario: A ticket of an older tier
- **WHEN** a ticket of version 1 of the graph changed a screen
- **THEN** its edge is not refused for it, and `daw verify` has no line of the rule
- **TEST** tests/test_steps_screen.py::test_a_ticket_of_version_1_is_asked_nothing_new

#### Scenario: The three parts in one ticket
- **WHEN** a ticket has a write stopped, earns its step, merges the default branch, is refused for its screen and tests it
- **THEN** it closes, and `daw verify` passes on a clone
- **TEST** tests/test_steps_flow.py::test_a_write_is_stopped_its_step_earned_the_screen_tested_and_the_ticket_closes

### Requirement: The project says which files are its screens
A screen SHALL be a file the ticket really changed that `tests.levels.e2e.asks` matches and that is no test file, by the config the ticket recorded. A level that lacks its `asks` or its `paths` SHALL ask for nothing.

#### Scenario: A file is a screen or is not
- **WHEN** a file `asks` matches is modified, new, removed or renamed
- **THEN** it is a screen, and a test file of the project or of any level, a file `asks` does not match, and what a merge of the default branch brings are not
- **TEST** tests/test_steps_screen.py::test_a_screen_is_a_changed_file_asks_matches_and_no_test
- **TEST** tests/test_steps_screen.py::test_a_test_that_asks_matches_is_no_screen
- **TEST** tests/test_steps_screen.py::test_what_the_default_branch_brings_is_no_screen_of_the_ticket

#### Scenario: The level is not set up
- **WHEN** the project declares no levels, no `e2e`, `none` for it, or one with no `asks` or no `paths`
- **THEN** nothing is asked and git is not started
- **TEST** tests/test_steps_screen.py::test_a_level_that_is_not_set_up_asks_for_nothing_and_starts_no_git

#### Scenario: The config changed after the ticket was opened
- **WHEN** the project's config no longer asks for the level, or the recorded one is not the one the state sealed
- **THEN** the recorded levels are the ones asked, a state that lost its `config` has the record its journal witnessed, and a record that does not hold is a refusal
- **TEST** tests/test_steps_screen.py::test_the_levels_are_the_ones_the_ticket_recorded

### Requirement: A test goes with a screen only when it is there and not skipped
The e2e test of a changed screen SHALL be one under `tests.levels.e2e.paths`, there and not skipped, in a file the ticket added or edited or marked `(e2e)` in its Spec or its fix-plan. DAW SHALL look it up and not run it.

#### Scenario: The ticket added or edited a file of the level
- **WHEN** a file under `paths` is added or edited
- **THEN** it counts when it defines a test that is not skipped, or when DAW does not read its language and it is there, and one that was removed, is a link, does not parse or holds no such test does not
- **TEST** tests/test_steps_screen.py::test_an_added_or_edited_test_counts_when_it_is_there_and_not_skipped
- **TEST** tests/test_steps_screen.py::test_an_unread_file_that_was_removed_is_no_test

#### Scenario: The Spec marks a test that was there already
- **WHEN** the Spec or the fix-plan marks a test `(e2e)`
- **THEN** it counts when it is there under `paths` and not skipped, looked for in the files of its block when it names none, and the mark of a test nobody wrote, of another level or outside `paths` does not
- **TEST** tests/test_steps_screen.py::test_a_marked_test_counts_when_it_is_there_and_not_skipped
- **TEST** tests/test_steps_screen.py::test_a_marked_test_with_no_file_is_looked_for_in_the_files_of_its_block

### Requirement: `daw verify` asks for the e2e test in the commits alone
`daw verify` SHALL ask it in any phase, of what the commits change and of the tests and the Spec HEAD holds, as `V9-screen`, and SHALL give no verdict, which fails, when git does not say it.

#### Scenario: The checkout holds a test nobody committed
- **WHEN** `daw verify` runs on a clone whose commits change a screen with no e2e test, and a file under `paths` is left there uncommitted
- **THEN** `V9-screen` fails with the sentence of the edge, and passes once a commit holds a Spec that marks a test that is there
- **TEST** tests/test_steps_screen.py::test_c6_verify_closes_only_once_an_e2e_test_goes_with_the_screen

#### Scenario: The ticket is closed
- **WHEN** `daw verify` runs on a closed ticket whose commits changed a screen
- **THEN** it is asked as an open one is
- **TEST** tests/test_steps_screen.py::test_a_closed_ticket_is_asked_by_what_its_last_entry_left

#### Scenario: Git does not say what changed
- **WHEN** a question to git fails while the screens or the test are looked for
- **THEN** it is never read as no changed screen, and `V9-screen` is no verdict
- **TEST** tests/test_steps_screen.py::test_git_not_answering_is_no_unchanged_screen
