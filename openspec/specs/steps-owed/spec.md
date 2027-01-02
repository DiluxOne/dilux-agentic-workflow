# steps-owed

## Purpose

Which steps a ticket opened with a type owes by what its branch really changed, beside what its box, its cause and its Spec name, and who asks for them.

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
