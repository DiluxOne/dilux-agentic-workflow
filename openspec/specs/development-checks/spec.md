# development-checks

## Purpose

What the checks of DAW's own repository, `make pre-pr` and `scripts/verify_install.sh`, do for who changes DAW: how they get the tools they need, and how they say what failed. Nothing here is installed with DAW in another repository.

## Requirements

### Requirement: In CI the tools the suite needs are installed before the first check
With `CI` set, `make pre-pr` SHALL run `scripts/suite_tools.sh` before its first check, which installs each of `pyyaml`, `pytest` and the Claude CLI that is missing, at the fixed version its one list has. A tool that is there, at any version, SHALL be left as it is.

#### Scenario: The tools are missing
- **WHEN** `make pre-pr` starts with `CI` set and none of the three is there
- **THEN** each is installed at its fixed version, and the first check runs after them
- **TEST** tests/test_suite_tools.py::test_c1_in_ci_each_missing_tool_is_installed_at_its_version_before_the_first_check

#### Scenario: The tools are there
- **WHEN** `make pre-pr` starts with `CI` set and the three are there
- **THEN** none of them is installed, and the checks run
- **TEST** tests/test_suite_tools.py::test_c2_in_ci_with_the_three_present_nothing_is_installed

#### Scenario: One of them is missing
- **WHEN** `make pre-pr` starts with `CI` set and one of the three is missing
- **THEN** only that one is installed
- **TEST** tests/test_suite_tools.py::test_c2_only_the_one_that_is_missing_is_installed

### Requirement: On a person's machine no tool of the suite is installed
With `CI` not set or empty, `make pre-pr` SHALL NOT install `pyyaml`, `pytest` or the Claude CLI, and the suite SHALL say which of them is missing.

#### Scenario: CI is not set
- **WHEN** `make pre-pr` starts with `CI` not set, or empty, and the three are missing
- **THEN** none of them is installed, and the checks run
- **TEST** tests/test_suite_tools.py::test_c3_with_no_ci_nothing_is_installed

#### Scenario: The suite runs without them
- **WHEN** `scripts/verify_install.sh` runs where the three are missing
- **THEN** it exits 1 and names each one
- **TEST** tests/test_suite_tools.py::test_c3_the_suite_says_which_one_is_missing

### Requirement: The suite's tools are installed where the user can write, and what follows finds them
`scripts/suite_tools.sh` SHALL install what cannot go to the system's folders in `PYTHONUSERBASE`, `$HOME/.local` when it is not set, and the checks of the same `make pre-pr` and the later steps of the same GitHub Actions job SHALL find it there. In `make pre-pr` nothing in that folder takes the place of a tool of the machine.

#### Scenario: The user cannot write to the system's folders
- **WHEN** the tools are installed by a user with no right to the system's folders
- **THEN** they go to the user's folder, and every check that follows finds them
- **TEST** tests/test_suite_tools.py::test_c4_the_checks_that_follow_find_what_went_to_the_users_folder

#### Scenario: The user chose another folder
- **WHEN** `PYTHONUSERBASE` is set
- **THEN** that folder is the one used
- **TEST** tests/test_suite_tools.py::test_c4_a_folder_the_user_chose_is_the_one_used

#### Scenario: The folder has a program named as one of the machine
- **WHEN** the folder's `bin/` has a `python3` of its own
- **THEN** `make pre-pr` runs the machine's
- **TEST** tests/test_suite_tools.py::test_c4_nothing_in_the_users_folder_hides_a_tool_of_the_machine

#### Scenario: Another step follows in GitHub Actions
- **WHEN** the script ends well in a step of a job, whether it installed something or not
- **THEN** the folder is written for the steps that follow, in `GITHUB_PATH` and `GITHUB_ENV`
- **TEST** tests/test_suite_tools.py::test_c4_the_steps_that_follow_in_github_actions_are_told_the_folder

### Requirement: A tool of the suite that cannot be installed stops the run
When an install fails, or ends well and leaves no tool, `scripts/suite_tools.sh` SHALL exit 1 with an error that names the tool and its version, and `make pre-pr` SHALL run no check.

#### Scenario: An install fails
- **WHEN** the install of one of the three fails, or exits 0 and the tool is still missing
- **THEN** the error names it, nothing else is installed and no check runs
- **TEST** tests/test_suite_tools.py::test_c5_an_install_that_fails_names_the_tool_and_no_check_runs

### Requirement: The suite's verdict names what failed and what did not run
`scripts/verify_install.sh` SHALL print, right before its final counts, a line `did not run: <name>` for each check that did not run and then a line `FAILED: <name>` for each one that failed, with the first line of its name, and SHALL print no such line when there is neither.

#### Scenario: A check failed and another did not run
- **WHEN** the suite ends with a check that failed and one that did not run
- **THEN** both names are right before the counts, among its last 30 lines
- **TEST** tests/test_suite_verdict.py::test_c7_what_failed_and_what_did_not_run_are_named_right_before_the_counts
- **TEST** tests/test_suite_verdict.py::test_c7_the_real_suite_names_both_in_its_last_30_lines

#### Scenario: Every check passed
- **WHEN** the suite ends with every check passed
- **THEN** no name is listed before the counts
- **TEST** tests/test_suite_verdict.py::test_c7_a_run_with_neither_prints_no_list
