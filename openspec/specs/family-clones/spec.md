# family-clones

## Purpose

Which clone beside a repository DAW takes for a repository of its family. A family is declared by slug (`owner/repo`, or `org/project/repo` on Azure DevOps) and its clones are looked for beside the repository by name; a clone is used only when its `origin` is the repository that was declared.

## Requirements

### Requirement: A ticket is not born in another repository's registry
`daw new` SHALL exit 2 when the clone beside the repository that has the workspace's name has an `origin` that is another repository, naming the clone, its `origin`, the declared repository and the `git remote set-url` that fixes it. It SHALL fetch nothing, push nothing and open no issue.

#### Scenario: The clone is another organisation's repository of the same name
- **WHEN** a repository that declares `other/a-ws` has a clone of `acme/a-ws` beside it and `daw new` runs, whether the config came from the forge or not, and whether the number comes from a counter or from an issue
- **THEN** it exits 2 naming both and the `git remote set-url`, no ref of any repository moves, and no issue is opened
- **TEST** tests/test_family_clone.py::test_c4_daw_new_refuses_the_clone_of_another_organisation
- **TEST** tests/test_family_clone.py::test_c4_daw_new_by_the_number_of_an_issue_is_refused_too

#### Scenario: The clone is the declared repository
- **WHEN** the clone beside the repository is the workspace it declares
- **THEN** the ticket's record is pushed to that workspace
- **TEST** tests/test_family_clone.py::test_c4_the_declared_clone_takes_the_record

### Requirement: A clone is known by its origin
DAW SHALL take a clone for the declared repository when its `origin`, as it is written or as git resolves it with `insteadOf`, names that repository over HTTPS or SSH, in any case. On a host it does not know it SHALL compare the end of the path. It SHALL refuse any other clone, one with no `origin` and a folder with no repository of its own, and SHALL show no credential of an `origin`.

#### Scenario: The origin names the declared repository
- **WHEN** the `origin` is the declared repository over HTTPS or SSH, in another case, with a credential, through an SSH alias, on GitHub Enterprise or on Azure DevOps
- **THEN** the clone is used
- **TEST** tests/test_family_clone.py::test_the_declared_repository_is_known_however_it_is_written
- **TEST** tests/test_family_clone.py::test_an_azure_devops_repository_is_known_by_its_three_parts

#### Scenario: Git rewrites the origin
- **WHEN** only what is written, or only what git resolves it to, names the declared repository
- **THEN** the clone is used
- **TEST** tests/test_family_clone.py::test_insteadof_counts_in_both_directions

#### Scenario: The origin names another repository
- **WHEN** the `origin` has another owner or another name, or is a local path
- **THEN** it is refused, naming the clone, its `origin`, the declared repository and the command that fixes it
- **TEST** tests/test_family_clone.py::test_another_repository_is_refused_naming_both_and_the_fix

#### Scenario: The origin holds a credential
- **WHEN** the `origin` of a refused clone holds a user and a password
- **THEN** the refusal shows the URL without them
- **TEST** tests/test_family_clone.py::test_a_credential_in_the_origin_is_never_shown

#### Scenario: The clone has no origin
- **WHEN** the clone has no remote `origin`
- **THEN** it is refused with the command that adds it
- **TEST** tests/test_family_clone.py::test_a_clone_with_no_origin_is_refused_and_told_how_to_name_it

#### Scenario: The folder is no clone
- **WHEN** the folder has no repository of its own, even inside the declared repository
- **THEN** it is refused with where to clone the declared one, and no command that changes a remote is offered
- **TEST** tests/test_family_clone.py::test_a_plain_folder_is_no_clone_even_inside_the_repository_declared

### Requirement: Every command that reads a clone refuses another repository's
The ticket registry, the workspace's config, the impact analysis, the catalogue, `daw list` and `family_next.py` SHALL refuse a clone that is another repository's before they fetch it, read it or write in it, and SHALL NOT take it for a clone that is not there.

#### Scenario: The registry is asked for
- **WHEN** a command names the family's registry and the workspace's clone is another repository's
- **THEN** it fails naming both, and does not say that there is no clone
- **TEST** tests/test_family_clone.py::test_the_registry_is_never_named_through_the_wrong_clone

#### Scenario: The config is read and the forge does not answer
- **WHEN** the forge does not answer and the workspace's clone is another repository's
- **THEN** the config is unreachable, with the `git remote set-url` among what to do, and the clone is not fetched
- **TEST** tests/test_family_clone.py::test_the_config_is_never_read_from_the_wrong_clone

#### Scenario: The impact analysis finds a wrong workspace
- **WHEN** the forge does not answer and the workspace's clone is another repository's
- **THEN** it exits 2 and writes no facts
- **TEST** tests/test_family_clone.py::test_the_impact_analysis_stops_at_the_wrong_workspace

#### Scenario: The impact analysis finds a wrong member
- **WHEN** the forge does not answer and a member's clone is another repository's
- **THEN** that member is listed as not read, with the refusal among the problems, and nothing of the clone is used
- **TEST** tests/test_family_clone.py::test_the_impact_analysis_names_a_wrong_member_and_reads_nothing_of_it

#### Scenario: The catalogue finds one wrong clone
- **WHEN** `family_catalog.py --local` would read or write in several clones and one is another repository's
- **THEN** it exits 2 and nothing is written, committed or pushed in any of them
- **TEST** tests/test_family_clone.py::test_the_catalogue_writes_no_member_when_one_clone_is_wrong
- **TEST** tests/test_family_clone.py::test_a_wrong_clone_outside_the_map_stops_the_members_too
- **TEST** tests/test_family_clone.py::test_the_catalogue_derives_nothing_from_a_wrong_clone

#### Scenario: A part of the list names its owner
- **WHEN** a part is written `owner/repo` and the clone of that name is another repository's
- **THEN** its row in `daw list` is `unknown` with the whole refusal; a part written by its bare name is read as before
- **TEST** tests/test_family_clone.py::test_daw_list_shows_the_part_unknown_with_the_whole_refusal

#### Scenario: The next step of a family is asked for
- **WHEN** `family_next.py` needs the workspace's index and the clone is another repository's
- **THEN** it exits 2 naming both, and the clone is not fetched
- **TEST** tests/test_family_clone.py::test_family_next_never_reads_the_index_of_the_wrong_clone
