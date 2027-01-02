# family-map

## Purpose

How a person gets a first `families.yml`, the file that says which repositories change together: proposed from lines of code that are cited and read again, and written to a private repository as a pull request a person decides on. No gate, hook or ticket reads the file yet.

## Requirements

### Requirement: It proposes a family map from cited lines read again at their commit
`family_catalog.py --propose-map` SHALL take a file of evidence whose memberships cite, by path, line and commit, the line of one repository that needs something and the line of the other that offers it, SHALL read each cited file again at the forge, and SHALL put in a family only the repositories of the memberships that hold. It SHALL name on stderr each one that does not, with its citations and the reason.

#### Scenario: Two repositories have similar names and no dependency
- **WHEN** the evidence of two repositories is that each one's name is on a line of the other, in a manifest, a document, a comment or the code
- **THEN** neither enters a family, each row is named with its reason, and a family whose dependency holds is printed beside them
- **TEST** tests/test_family_propose.py::test_c8_two_similar_names_with_no_dependency_enter_no_family

#### Scenario: Nothing holds
- **WHEN** every membership of the evidence is a likeness
- **THEN** it prints no map and exits 3
- **TEST** tests/test_family_propose.py::test_c8_with_likenesses_alone_there_is_no_map

#### Scenario: A dependency is cited
- **WHEN** one line is where a manifest requires a package, and the other is where the other repository's manifest says that is its own package
- **THEN** the membership holds, and it does not when either line says something else of the package, or the file is another project's code kept in the repository
- **TEST** tests/test_family_propose.py::test_a_dependency_holds_when_one_requires_what_the_other_says_it_is

#### Scenario: Two packages have one name
- **WHEN** the two manifests are of two ecosystems, or of two Maven groups, or one does not say its group
- **THEN** the membership does not hold
- **TEST** tests/test_family_propose.py::test_one_name_in_two_ecosystems_or_two_groups_is_two_packages

#### Scenario: A use is cited
- **WHEN** the name that joins them is on a line of each repository
- **THEN** it holds only when both lines are code, and not in a comment, a document or a list of packages
- **TEST** tests/test_family_propose.py::test_a_use_is_code_on_both_sides

#### Scenario: The name of a use is a repository's
- **WHEN** the name both lines say is the name of one of the two repositories, its address or a part of its name, whatever its case and punctuation
- **THEN** the membership does not hold
- **TEST** tests/test_family_propose.py::test_a_repositorys_name_or_a_part_of_it_is_no_use

#### Scenario: The file or the commit is not there
- **WHEN** the forge answers that it does not have the cited file, or the commit
- **THEN** that membership does not hold, and the others are printed
- **TEST** tests/test_family_propose.py::test_a_file_or_a_commit_the_forge_does_not_have_does_not_hold

### Requirement: It prints a whole map or none
It SHALL print `families.yml` and nothing else on stdout, with every repository in full, only once the one reader of the file reads back exactly the families it composed. It SHALL print nothing and exit 2 when the evidence has a bad shape or a cited file could not be read, and exit 3 when the map is refused. What a cited line says SHALL be in no output.

#### Scenario: The families are printed
- **WHEN** memberships hold whose repositories are not all joined to each other
- **THEN** the map is printed, stderr says which repositories are apart, and each cited file was asked for once
- **TEST** tests/test_family_propose.py::test_the_map_is_read_back_whole_and_says_what_is_not_joined

#### Scenario: The reader refuses the families
- **WHEN** a repository is in two families, or a description cannot be quoted in the file
- **THEN** it prints no map, says why, and exits 3
- **TEST** tests/test_family_propose.py::test_a_map_the_reader_refuses_is_not_printed

#### Scenario: A cited file could not be read
- **WHEN** the forge does not answer for one file, or the file is over 64 KiB
- **THEN** it prints no map, names the citation with the reason, and exits 2
- **TEST** tests/test_family_propose.py::test_a_cited_file_nobody_gives_prints_no_map

#### Scenario: The evidence has a bad shape
- **WHEN** a key is unknown, missing or written twice, or a value is not what the key takes
- **THEN** it exits 2 naming the membership, and asks the forge nothing
- **TEST** tests/test_family_propose.py::test_evidence_of_a_bad_shape_asks_nothing_and_names_what_is_wrong

#### Scenario: A cited line holds a secret
- **WHEN** a line the evidence cites says something besides the name
- **THEN** neither stdout nor stderr repeats it
- **TEST** tests/test_family_propose.py::test_what_a_cited_line_says_is_in_no_output

### Requirement: It opens the map's pull request only in a private repository
With `--write`, it SHALL open a pull request that adds the file to the repository `--map-repo` names, from a branch of its own, on GitHub or Azure DevOps, and SHALL never merge it. It SHALL refuse, before it clones or pushes anything, a repository that is public, one that is not there or that the login cannot see, one whose visibility the forge does not say, and one that holds a `families.yml` already.

#### Scenario: The repository is private and has no map
- **WHEN** the map is written to it
- **THEN** the file is on one new branch, the default branch is as it was, and the pull request's address is said
- **TEST** tests/test_family_propose.py::test_open_map_pr_pushes_one_branch_of_its_own_and_opens_it_on_github
- **TEST** tests/test_family_propose.py::test_open_map_pr_opens_it_on_azure_devops_and_never_completes_it
- **TEST** tests/test_family_propose.py::test_write_prints_the_map_opens_it_and_cites_both_lines

#### Scenario: The repository cannot take it
- **WHEN** the repository is public, missing, empty, of unknown visibility, or holds a `families.yml`
- **THEN** it is refused with the reason, and nothing is cloned or pushed
- **TEST** tests/test_family_propose.py::test_open_map_pr_refuses_before_it_clones_or_pushes

#### Scenario: The branch is pushed and the pull request is not open
- **WHEN** the forge does not open the pull request
- **THEN** the reason names the branch that was left there
- **TEST** tests/test_family_propose.py::test_a_pushed_branch_with_no_pull_request_is_named

#### Scenario: The map's repository is not named
- **WHEN** `--write` is given with no `--map-repo`, or `--propose-map` beside another mode
- **THEN** it exits 2 and asks nothing
- **TEST** tests/test_family_propose.py::test_it_goes_alone_and_write_needs_the_maps_repository
