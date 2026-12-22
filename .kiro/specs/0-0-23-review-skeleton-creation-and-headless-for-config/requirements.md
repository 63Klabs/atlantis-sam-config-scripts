# Requirements: Skeleton and Headless Parameters Match the Template, and config.py Stops Writing Defaults

## Introduction

[Issue #6](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/6) reports two defects in `config.py`. First, `--skeleton` writes `parameter_overrides` keys that the selected template does not declare. `--headless` copies them into the samconfig, and `deploy.py` sends them to CloudFormation `CreateChangeSet`, which rejects them (`Parameters: [DeployBucket, CodeCommitBranch, ServiceRolePath] do not exist in the template`). Second, `--headless` still asks `Would you like to save this '<param>' value as the default choice ...`, because `save_config()` always calls the defaults prompts. The decisions behind these requirements are locked in [PLAN.md](PLAN.md).

The fix has four parts:

- `generate_skeleton()` builds `parameter_overrides` only from the template's declared parameters.
- Headless mode rejects skeleton parameters the template does not declare.
- `config.py` stops writing files under `defaults/` in every mode.
- `deploy.py` leaves undeclared parameters out of the CloudFormation change set and warns about them, which matches what `sam deploy` already does.

The pipeline sample defaults file also loses its obsolete `DeployBucket` key.

## Terminology

- **Declared parameter** - a name that is a key of the `parameters` dict that `get_template_parameters()` returns for the selected template. Presence of the key is what counts, not the content of its definition.
- **Undeclared parameter** - a `parameter_overrides` key that is not a declared parameter.
- **Merged value** - the value `generate_skeleton()` holds for a parameter after its existing merge, where later sources win: stage-derived defaults (`calculate_stage_defaults()`), the defaults hierarchy `parameter_overrides`, the existing samconfig stage `parameter_overrides`, then `Prefix`, `ProjectId`, and `StageId` from the arguments.
- **Defaults writers** - the `ConfigManager` methods `check_for_default_json`, `set_future_defaults`, `read_defaults_file`, and `write_defaults_file`, and the module function `_headless_auto_save_defaults` in `cli/config.py`.
- **Change-set path** - `TemplateDeployer._cfn_deploy_packaged()` in `cli/deploy.py`, used for templates that contain S3 `AWS::Include` entries. The other path runs `sam deploy`.
- **Resolved template** - the template file passed to `_cfn_deploy_packaged()` as `template_path`.

---

## Requirements

### 1. Skeleton contains only declared parameters

1.1 WHEN `config.py` runs with `--skeleton` or `--skeleton-verbose` THEN the skeleton's `deployments.<stage_id>.deploy.parameters.parameter_overrides` SHALL contain exactly one key for each declared parameter and no other key

1.2 The keys SHALL appear in the order of the template's `parameters` dict

1.3 For each declared parameter, the value SHALL be the merged value when the merged result has that key. Otherwise it SHALL be the template's `Default`, or `''` when the template has no `Default`. The merge order and precedence of the merged value SHALL stay as they are today

1.4 Undeclared parameters from any source (stage-derived defaults such as `CodeCommitBranch`, `RepositoryBranch`, and `DeployEnvironment`, the defaults hierarchy, or the existing samconfig) SHALL NOT appear in the skeleton

1.5 The skeleton's `atlantis` section, `applyTemplateUpdateIfAvailable`, `stack_name`, `s3_prefix`, `tags`, and `_parameter_metadata` SHALL stay as they are today

### 2. Headless rejects undeclared parameters

2.1 `ConfigManager.validate_all_parameters()` SHALL report every undeclared parameter as a failure, instead of skipping it. It SHALL check every stage under the skeleton's `deployments`, as it already does for constraint checks. Constraint checks for declared parameters SHALL stay as they are

2.2 A failure for an undeclared parameter SHALL be distinguishable from a constraint failure, so that the error output can leave out its value

2.3 WHEN `run_headless_mode()` exits on validation failures THEN the existing `Error: validation failed:` output SHALL include one line per undeclared parameter, indented by two spaces, in the form `Parameter '<Name>' is not declared by the template.` These lines SHALL NOT contain the parameter's value (PLAN.md Decision 2)

2.4 WHEN at least one undeclared parameter is reported THEN the output SHALL end with one line, indented by two spaces: `Remove the undeclared parameters from the skeleton file, or rerun config.py with --skeleton to create a new one.`

2.5 Undeclared parameters and constraint failures SHALL be reported together in one run. Constraint failure lines SHALL keep their current format

2.6 WHEN validation fails because of an undeclared parameter THEN `config.py` SHALL exit with status 1 through `sys.exit`, with the message on standard error, before the skeleton name comparison, the name length warnings, and `build_config_headless()`. No samconfig SHALL be written, no git commit or push SHALL run, `deploy.py` SHALL NOT be invoked, and the skeleton file SHALL be kept

2.7 Interactive mode SHALL stay as it is. `prompt_for_parameters()` already returns values only for declared parameters

### 3. config.py does not write defaults

3.1 `config.py` SHALL NOT create, modify, or delete any file or directory under `defaults/` in interactive, `--skeleton`, `--skeleton-verbose`, or `--headless` mode (PLAN.md Decision 1)

3.2 `config.py` SHALL NOT ask whether to save a value as a default in any mode. The `Current <param>: <value>` and `Would you like to save this '<param>' value as the default choice ...` output SHALL no longer appear

3.3 `save_config()` SHALL NOT call `check_for_default_json()`. `run_headless_mode()` SHALL NOT call `_headless_auto_save_defaults()`

3.4 The defaults writers SHALL be deleted. No reference to them SHALL remain in `cli/` or `tests/`

3.5 Reading defaults through `DefaultsLoader` SHALL stay as it is, so `defaults/` files still pre-fill interactive prompts and skeleton values

3.6 The `run_headless_mode()` docstring step list SHALL no longer include a defaults-saving step

3.7 This section supersedes Requirement 6.5 of spec [0-0-17-headless-skeleton-mode](../0-0-17-headless-skeleton-mode/requirements.md) ("save defaults automatically"). The 0-0-17 spec files SHALL NOT be edited

### 4. deploy.py drops undeclared parameters on the change-set path

4.1 WHEN `_cfn_deploy_packaged()` runs THEN it SHALL read the top-level `Parameters` mapping of the resolved template with the existing `_CfnLoader`, before it prints the values summary and before it calls `create_change_set`. The declared names SHALL be the keys of that mapping, or none when the template has no `Parameters` section

4.2 The `Parameters` list passed to `create_change_set` SHALL contain only the samconfig `parameter_overrides` entries whose keys are declared names, in samconfig order, with their values unchanged (PLAN.md Decision 3)

4.3 WHEN at least one samconfig parameter is dropped THEN `deploy.py` SHALL emit one warning that names every dropped key in samconfig order, does not contain their values, and tells the user to run `./cli/config.py <infra_type> <prefix> <project_id> <stage_id>` for that stage to remove them from the samconfig. The warning SHALL also be written to the log

4.4 WHEN `deploy.py` runs with `--headless` THEN the warning SHALL be written to standard error as a single line that begins with `Warning: `. WHEN it runs without `--headless` THEN the warning SHALL use the existing console warning style

4.5 WHEN no parameter is dropped THEN no warning SHALL be emitted and the change set request SHALL be identical to the request before this change

4.6 The `Deploying with following values` summary SHALL list only the parameters sent to CloudFormation

4.7 IF the resolved template cannot be read or parsed, or its `Parameters` value is present but is not a mapping, THEN `_cfn_deploy_packaged()` SHALL report an error that names the template file and return 1 without calling `create_change_set`

4.8 `deploy.py` SHALL NOT modify the samconfig to remove dropped keys

4.9 The `sam deploy` path SHALL stay as it is

### 5. Pipeline sample defaults

5.1 `defaults/pipeline/sample.defaults.json` SHALL no longer contain `DeployBucket`. Its `parameter_overrides` SHALL be `{}`. The `atlantis.role_arn` and `tags` entries SHALL stay as they are, and the file SHALL remain valid JSON (PLAN.md Decision 4)

### 6. Unchanged behavior

6.1 `config.py` and `deploy.py` SHALL CONTINUE TO accept the same arguments and options. The system SHALL NOT add a flag or option, and the `-h` text SHALL stay as it is

6.2 WHEN a skeleton contains only declared parameters THEN a headless run SHALL produce the same samconfig, git commit message, `--deploy` behavior, and exit status as before, except that no defaults are written

6.3 `build_config_headless()` SHALL CONTINUE TO keep the other stages of an existing samconfig as they are. Undeclared keys stored in those stages are handled by section 4 at deploy time

6.4 The branch check, the name rule, the skeleton name comparison, the name length warnings, `validate_atlantis_deploy_params()`, and template constraint validation SHALL CONTINUE TO behave as before

6.5 `import.py`, `create_repo.py`, `delete.py`, `update.py`, `report_pipelines_managed_arns_param.py`, and `cli/lib/` SHALL CONTINUE TO behave exactly as before

---

## Testing Requirements

7.1 Tests SHALL run on Linux under the existing pytest and Hypothesis setup (`cli/requirements-test.txt`) and SHALL NOT require AWS, git, or network access

7.2 A Hypothesis property test SHALL assert that, for any template `parameters` dict and any defaults hierarchy and samconfig `parameter_overrides` (including undeclared keys), the skeleton's `parameter_overrides` keys equal the declared parameter names in template order (requirements 1.1, 1.2, 1.4)

7.3 Unit tests SHALL cover the value precedence in 1.3: a samconfig value wins over a defaults value, a defaults value wins over a stage-derived default, `Prefix`, `ProjectId`, and `StageId` come from the arguments, a missing value falls back to the template `Default`, and a missing value with no `Default` becomes `''`

7.4 `tests/test_validate_all_parameters.py::test_parameter_not_in_template_is_skipped` SHALL be replaced with a test that an undeclared parameter is reported as a failure. Further tests SHALL cover several undeclared parameters, a mix with a constraint failure, and a skeleton with only declared parameters (requirements 2.1, 2.2, 2.5)

7.5 Headless flow tests, following `tests/test_headless_flow.py`, SHALL assert that an undeclared parameter causes exit status 1 with the lines from 2.3 and 2.4, that the output does not contain the parameter's value, that `build_config_headless`, `save_config`, and `Git.headless_git_commit_and_push` are not called, and that the skeleton file still exists (requirement 2.6)

7.6 A headless flow test SHALL run the real `save_config()` against a temporary directory, with `click.confirm` and `click.prompt` patched to fail the test if called, and SHALL assert that no prompt ran and that nothing under `defaults/` was created, modified, or deleted (requirements 3.1, 3.2)

7.7 An interactive test SHALL assert that `save_config()` does not prompt about defaults and does not touch `defaults/` (requirements 3.1 to 3.3)

7.8 `deploy.py` tests SHALL assert that: with a template that declares some of the samconfig parameters, only those are passed to `create_change_set`, in samconfig order, with unchanged values; the warning names every dropped key and contains no values; with `--headless` the warning is one `Warning: ` line on standard error; no warning appears when nothing is dropped; a template with no `Parameters` section drops every samconfig parameter; and an unparsable template returns 1 without calling `create_change_set` (section 4)

7.9 The 12 `patch('config._headless_auto_save_defaults')` uses in `tests/test_headless_flow.py`, `tests/test_integration_round_trip.py`, and `tests/test_name_length_flow.py` SHALL be removed, and `TestFutureDefaultsPersistence` in `tests/test_config_role_arn.py` SHALL be deleted with `set_future_defaults()`

7.10 All other existing tests SHALL continue to pass with their assertions unchanged (874 tests in `tests/` and `cli/lib/` pass at `f020bf0`)

---

## Version and Documentation Requirements

8.1 `VERSION` markers SHALL follow `.kiro/steering/ascs-cli-script-versioning.md`. `cli/config.py` and `cli/deploy.py` are both `v0.3.0/2026-12-21`. IF a file's embedded date matches the implementation date THEN its marker SHALL stay unchanged. Otherwise `cli/config.py` SHALL become `v0.4.0/<date>` and `cli/deploy.py` SHALL become `v0.3.1/<date>`. No `cli/lib/` file is expected to change; IF one does THEN its marker SHALL follow the same steering

8.2 `CHANGELOG.md` SHALL gain entries under `## v0.0.23 (unreleased)` that link this spec and address [#6](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/6), with versions matching the `VERSION` markers. Existing changelog text SHALL NOT be edited. The entries SHALL state:
- **Fixed**, `config.py`: the skeleton contains only the template's parameters; headless mode rejects parameters the template does not declare and names them without values; headless mode no longer prompts to save defaults; existing skeletons in `local-init/` that contain undeclared parameters must be edited or regenerated with `--skeleton`
- **Fixed**, `deploy.py`: on the CloudFormation change-set path, parameters the template does not declare are no longer sent, and a warning names them, so samconfigs written by earlier headless runs deploy without edits
- **Removed**, `config.py`: values are no longer saved to `defaults/` in any mode, and admins maintain those files; admins should review `defaults/` for `{prefix}-defaults.json` files created by earlier runs, including files for mistyped prefixes
- **Changed**, `defaults/pipeline/sample.defaults.json`: removed `DeployBucket`, with the note "This will only affect new installs, not updates from the update.py script"

8.3 `docs/SCRIPT-GUIDE.md` SHALL be updated:
- In "Headless mode and the skeleton file", the statements that headless mode writes or names a defaults file SHALL be removed or corrected
- The same section SHALL document the undeclared parameter error from 2.3 and 2.4 with an example, and state that the skeleton from `--skeleton` lists only the template's parameters
- The `config.py` section SHALL state that `config.py` reads `defaults/` but never writes it, and that admins maintain those files
- The `deploy.py` section SHALL describe the warning from section 4 and when it appears

8.4 New and changed Python code SHALL carry Google-style docstrings per `.kiro/steering/documentation-standards-python.md`, and SHALL follow `naming-conventions-python` and `naming-conventions-common`. The docstrings of `generate_skeleton()`, `validate_all_parameters()`, `save_config()`, `run_headless_mode()`, and `_cfn_deploy_packaged()` SHALL describe the new behavior

8.5 `README.md`, `AGENTS-FOR-END-USE.md`, and the `config.py` `EPILOG` SHALL NOT change unless a statement in them becomes inaccurate

8.6 Changes SHALL stay inside `cli/`, `docs/`, `tests/`, `CHANGELOG.md`, and `defaults/pipeline/sample.defaults.json`. The sample file reaches new installs only

---

## Verification Requirements

9.1 Before release, the maintainer SHALL run `config.py pipeline <prefix> <project_id> <stage_id> --skeleton` for `template-pipeline.yml` in a sandbox account and confirm that the skeleton's `parameter_overrides` keys match the template's parameters (PLAN.md Decision 6)

9.2 The maintainer SHALL then run `--headless --deploy` with that skeleton and confirm that it completes without a prompt, that the change set is accepted, and that the commit contains no change under `defaults/`

9.3 The maintainer SHALL run `deploy.py` against a samconfig stage that still contains `DeployBucket`, `CodeCommitBranch`, or `ServiceRolePath` and confirm that the warning names them and the deployment succeeds

9.4 The implementing agent SHALL NOT create, update, or delete stacks, or push commits, for these checks

---

## Additions beyond PLAN.md

These were decided while writing the requirements. They can be vetoed before design starts.

| # | Addition | Why |
|---|----------|-----|
| R1 | The "remove or rerun `--skeleton`" hint is one trailing line, not repeated on every undeclared parameter line (2.3, 2.4) | A stale skeleton can carry several undeclared keys, and the hint is the same for all of them. |
| R2 | A declared parameter is defined by key presence (Terminology, 2.1) | Today a key with an empty definition is skipped like an unknown one. CloudFormation requires `Type`, so this changes nothing for real templates, and it keeps the rule unambiguous. |
| R3 | The `deploy.py` warning includes the `config.py` command for the stage (4.3) | PLAN.md 6.4 says to suggest rerunning `config.py`. The exact command saves the user from building it. |
| R4 | `deploy.py` returns 1 without a change set when the resolved template cannot be parsed or has a malformed `Parameters` value (4.7) | Without the declared names the filter cannot run. Failing before the AWS call gives a clearer error than a CloudFormation rejection. The template was already parsed by the same loader during include resolution, so this case should not occur in practice. |
| R5 | If implemented after 2026-12-21, `config.py` gets a MINOR bump and `deploy.py` a PATCH bump (8.1) | `config.py` removes a user-facing feature and tightens headless input, following the MINOR precedent of the branch-check spec for v0.x scripts. The `deploy.py` change is a backward-compatible fix. |

---

## Out of Scope

- `UsePreviousValue` parity between the change-set path and `sam deploy` (PLAN.md Decision 5a, separate issue)
- Progress text that headless mode writes to standard output (Decision 5b)
- `git add .` in the commit helpers (Decision 5c)
- Deleting `{prefix}-defaults.json` files created by earlier runs, or removing undeclared keys from existing samconfigs or defaults files
- Interactive AWS SSO login inside `AWSSessionManager` during headless runs
- The `prompt_for_parameters()` crash on a ParameterGroup name missing from `Parameters`, and deriving `PrefixUpper` in headless mode (PLAN.md section 7, notes)
- Changing the existing constraint failure lines, which include parameter values
- Changes to the Atlantis templates

<!-- spec-it-safe:reviewed v1
Requirements already hardened by Specification Hardening Engine, as hashes of their text.
A re-run hardens only requirements whose hash is missing here.
f89000df4ba8 e0171e6894ae 2b51f621860f b4425b07319a 6aac59f22848 157b8929364a 3b602600d047 27af7a71e787
e34d5a2ef406 251960dbd465 071312f6a785 91d50501092a f372bf755482 f77b7a301f5d 26688d9c516d 129e893a306e
257e7128aeb7 266977649f47 a9baa77b5139 cac2726a062c db22621c8a5f 72dd79cf8f4b
-->
