# Review Skeleton creation and headless for config.py

> **Status**: Locked on 2026-12-21
> **Issue**: [ISSUE.md](ISSUE.md) (GitHub #6)
> **Reviewed against**: `main` at `f020bf0` on 2026-12-21 (working tree has one unrelated modified file: `.kiro/specs/0-0-23-ensure-scripts-are-running-on-the-main-branch/tasks.md`)

## 1. Summary

The issue reports two defects in `config.py`. Both are confirmed in the code.

1. `--skeleton` writes `parameter_overrides` keys that the selected template does not declare. `--headless` copies them into the samconfig. `deploy.py` then sends them to CloudFormation `CreateChangeSet`, which rejects them (`Parameters: [DeployBucket, CodeCommitBranch, ServiceRolePath] do not exist in the template`). The extra keys come from stage-derived defaults (`CodeCommitBranch`, `RepositoryBranch`, `DeployEnvironment`), from the `defaults/` hierarchy, and from an existing samconfig. None of them are filtered against the template.
2. `--headless` still prompts `Would you like to save this '<param>' value as the default choice ...`. `save_config()` always calls `check_for_default_json()`, which prompts, and headless mode also runs a second, non-prompting writer (`_headless_auto_save_defaults`) before it.

Affected users: anyone running `--skeleton` then `--headless` (AI agents and CI/CD, per `AGENTS-FOR-END-USE.md:23`) for a template deployed through the CloudFormation change-set path of `deploy.py`. Interactive users see the defaults prompts after every run.

Fix (Decisions 1-4, verified per Decision 6): build skeleton `parameter_overrides` only from the template's declared parameters, reject unknown parameters at headless time, stop `config.py` from writing `defaults/` files in every mode, have `deploy.py` drop undeclared parameters on its CloudFormation path the same way `sam deploy` already does, and remove `DeployBucket` from the pipeline sample defaults.

## 2. Assessment of the issue

| # | Claim | Verdict | Evidence |
|---|-------|---------|----------|
| C1 | Deploying after `--skeleton` + `--headless` fails with `Failed to create change set: ... Parameters: [DeployBucket, CodeCommitBranch, ServiceRolePath] do not exist in the template` | **Confirmed** (mechanism) | The message text is produced at `cli/deploy.py:1345`. `_cfn_deploy_packaged()` passes every key of the samconfig `parameter_overrides` to `create_change_set(Parameters=...)` without filtering (`cli/deploy.py:1259-1262`, `:1335`). This path is used only when the template has S3 `AWS::Include` entries (`cli/deploy.py:671-690`). |
| C2 | The skeleton contains fields that are not in the template | **Confirmed** | `generate_skeleton()` starts `parameter_overrides` from `calculate_stage_defaults()` (`cli/config.py:1298`), which always adds `DeployEnvironment`, `CodeCommitBranch`, `RepositoryBranch` (`cli/config.py:376-403`). It then merges every key of the defaults hierarchy (`:1301`) and of the existing samconfig stage (`:1308`). The loop at `:1318` only adds missing template parameters; it never removes extras. |
| C3 | The extra fields "may be left in from an early version of the script" | **Partially confirmed** | The cause is current code, not leftovers. `CodeCommitBranch` comes from `calculate_stage_defaults()`. `ServiceRolePath` is in the shipped `defaults/defaults.json` and in `acme-defaults.json`. `DeployBucket` is in `defaults/pipeline/sample.defaults.json`, which is not loaded by name (`DefaultsLoader.load_defaults()`, `cli/lib/atlantis.py:617-660`), so the reporter's install most likely has a `defaults/pipeline/defaults.json` copied from the sample. The current `template-pipeline.yml` v2.0.25 declares none of the three (checked through the Atlantis MCP server; it declares `RepositoryBranch`, not `CodeCommitBranch`). A samconfig written by an earlier headless run also feeds its extras back into the next skeleton (`:1308`). |
| C4 | It should read the template parameters and use only those | **Agreed** | `parameters` (template definitions) is already passed to `generate_skeleton()`. Interactive mode already behaves this way: `prompt_for_parameters()` returns values only for parameters listed in the template (`cli/config.py:269`). |
| C5 | Headless mode does not skip all prompts (`Would you like to save this 'S3BucketNameOrgPrefix' value ...`) | **Confirmed** | `run_headless_mode()` calls `save_config()` (`cli/config.py:3280`). `save_config()` always calls `check_for_default_json()` (`:2282`), which calls `set_future_defaults()`, which calls `click.confirm()` (`:1105`). Headless also runs `_headless_auto_save_defaults()` first (`:3277`), so defaults are written twice. The tests patch out both `save_config` and `_headless_auto_save_defaults` (for example `tests/test_headless_flow.py:269`), which is why no test caught the prompt. |
| C6 | `config.py` should no longer update the default files | **Intent, not a defect** | Reverses 0-0-17 Requirement 6.5 ("save defaults automatically", `.kiro/specs/0-0-17-headless-skeleton-mode/requirements.md:109`) and the Q15 answer in that spec. Consistent with `AGENTS-FOR-END-USE.md:14` ("Modify any file in the `defaults` directory" is forbidden for agents), which headless mode currently violates indirectly. Applies to all modes (Decision 1). |

Needs runtime verification:

- **RV1.** End-to-end check against real CloudFormation. Decision 6: unit tests during implementation, then the maintainer runs `--skeleton` then `--headless --deploy` for `template-pipeline.yml` in a sandbox account, plus one `deploy.py` run against a samconfig that still has the extra keys, before release. The agent does not create stacks.
- **RV2.** The claim that `sam deploy` silently drops undeclared parameters is confirmed from SAM CLI source (`DeployContext.merge_parameters()` iterates only over `template_dict["Parameters"]`, [aws-sam-cli deploy_context.py](https://github.com/aws/aws-sam-cli/blob/develop/samcli/commands/deploy/deploy_context.py)). This explains why the bug appears only on the change-set path. Not separately run.

## 3. Current state

**Skeleton generation** (`ConfigManager.generate_skeleton()`, `cli/config.py:1212-1395`). Merge order for `parameter_overrides`, later wins: stage-derived defaults, defaults hierarchy (`defaults.json`, `{prefix}-defaults.json`, `{prefix}-{project_id}-defaults.json`, `{infra_type}/...`), samconfig stage values, then `Prefix`/`ProjectId`/`StageId` from arguments, then template `Default` for any template parameter still missing. The `atlantis` section is built from an explicit key list (`:1278-1288`), so it does not have this problem. This design comes from 0-0-17 Requirement 3 (pre-population), which said what to merge but not to filter.

**Headless** (`run_headless_mode()`, `cli/config.py:3136-3316`). Validates each skeleton parameter that the template declares and skips unknown ones on purpose (`validate_all_parameters()`, `:672-678`, comment "it may be an extra parameter that the template doesn't define"). It passes the skeleton's `parameter_overrides` unchanged to `build_config_headless()` (`:2064-2152`), which writes them to the samconfig.

**Defaults writing.** `check_for_default_json()` (`:997-1055`) and `set_future_defaults()` (`:1057-1116`) prompt for `region`, `s3_bucket`, `role_arn` (prefix scope), `RolePath`, `ServiceRolePath`, `PermissionsBoundaryArn`, `S3BucketNameOrgPrefix`, and `ParameterStoreHierarchy`, then write `defaults/defaults.json` and `defaults/{prefix}-defaults.json`. Both files are written even when the user declines every prompt, so a `{prefix}-defaults.json` is created for every prefix used. `_headless_auto_save_defaults()` (`:3319-3415`) is the non-prompting copy. `Git.headless_git_commit_and_push()` and the interactive commit run `git add .` (`cli/lib/gitops.py:214`, `:264`), so these defaults edits are committed and pushed to `main`.

**deploy.py.** S3-include templates go through `_cfn_deploy_packaged()` (added in 0-0-19), which forwards every samconfig parameter. Other templates go through `sam deploy`, which drops undeclared ones.

**Versions.** `config.py` and `deploy.py` are both `v0.3.0/2026-12-21` (bumped today by the branch-check spec). Under `.kiro/steering/ascs-cli-script-versioning.md`, work done today keeps that version, and work on a later day bumps it.

## 4. Review

### 4.1 Security

- **Trust boundary.** The skeleton file is edited by a person or an AI agent and is untrusted input to headless mode. Unknown parameter names are currently accepted silently, so a typo (for example `AlarmEmail` for `AlarmNotificationEmail`) is not caught. Headless mode will reject unknown names (Decision 2), which is fail-closed.
- **Integrity of admin-owned settings.** `defaults/` holds organization-wide values (artifact bucket, service role ARNs, permissions boundary). Today a developer or agent run of `config.py` can write them and, through `git add .`, push them to `main`. Removing the writes in every mode (Decision 1) enforces the boundary that `AGENTS-FOR-END-USE.md:14` already states.
- **Error output.** The unknown-parameter error names the parameters but does not print their values, matching the existing skeleton-mismatch message (`docs/SCRIPT-GUIDE.md:134`). The `deploy.py` warning (Decision 3) also names keys only.
- **Residual: `git add .`** stays as is (Decision 5). After Decision 1, `config.py` no longer creates changes under `defaults/`, so the commit helpers only stage what the user or other tools changed in the working tree. Recorded as a risk in Section 8.
- No IAM, secret, or disclosure concerns. This is not an exploitable weakness, so the public spec directory needs no special handling.

### 4.2 Software engineering

- **Root cause is in one place** (`generate_skeleton()`). Building the final `parameter_overrides` from `parameters` fixes all three sources at once (stage defaults, defaults hierarchy, samconfig) and keeps the existing precedence.
- **Strict at configure time, lenient at deploy time.** `config.py` headless rejects unknown keys (Decision 2) because the user is editing input there and can fix it. `deploy.py` drops them with a warning (Decision 3) because the samconfig was already written and CloudFormation can never apply those keys. The two decisions are consistent: new samconfigs never contain extras, and old ones still deploy.
- **Order.** Emitting `parameter_overrides` in template order makes the skeleton easier to edit. Small, no behavior impact.
- **Dead code.** With defaults writing removed in all modes, `check_for_default_json`, `set_future_defaults`, `read_defaults_file`, `write_defaults_file`, and `_headless_auto_save_defaults` have no callers (confirmed by grep). They are deleted. `DefaultsLoader` (read path) is unchanged.
- **Superseded requirement.** This change supersedes 0-0-17 Requirement 6.5 (headless auto-saves defaults). `requirements.md` for this spec should say so explicitly.
- **Tests that must change:**
  - `tests/test_config_role_arn.py` `TestFutureDefaultsPersistence` (`:501-560`) tests `set_future_defaults()`. Remove it with the function.
  - 12 `patch('config._headless_auto_save_defaults')` uses in `tests/test_headless_flow.py` (5), `tests/test_integration_round_trip.py` (6), and `tests/test_name_length_flow.py` (1). `patch` fails on a missing attribute, so these lines must be removed.
  - `tests/test_validate_all_parameters.py` `test_parameter_not_in_template_is_skipped` (`:174`) encodes "unknown parameters are skipped". Replace it with a test that unknown parameters are reported as failures.
- **Tests to add:**
  - Property test: skeleton `parameter_overrides` keys equal the template's parameter names, for any defaults-hierarchy and samconfig input.
  - Headless test with the real `save_config()` writing to a temp directory and `click.confirm` patched to fail: no prompt, and nothing written under `defaults/`.
  - Interactive test: `save_config()` does not prompt about defaults and does not touch `defaults/`.
  - Headless test: an unknown parameter causes exit 1, the error lists the name without the value, no samconfig is written, no git commit runs, and the skeleton file is kept.
  - `deploy.py` test: undeclared parameters are left out of `create_change_set(Parameters=...)`, a warning names them, and declared parameters pass through unchanged.
- **Docs to update:** `docs/SCRIPT-GUIDE.md:134` and `:141` mention a "defaults file" being written by headless mode. Remove that, document the unknown-parameter error next to the existing mismatch error, add a sentence that `config.py` reads `defaults/` but never writes it (admins maintain those files), and note the `deploy.py` warning in the deploy section. `config.py -h` does not mention defaults saving, so no change there.

### 4.3 Cloud engineering

- CloudFormation `CreateChangeSet` rejects parameters the template does not declare with a `ValidationError`. The issue's error is the evidence. `sam deploy` avoids this by building the parameter list from the template.
- Samconfigs already written by headless runs carry the extra keys in their stage section. Fixing `config.py` alone repairs only the stage you re-run. The `deploy.py` filter (Decision 3) repairs the other stages at deploy time with no samconfig edit.
- No template, IAM, or stack topology change. The deployed parameter values are unchanged, because the dropped keys never reached a stack that accepted them.
- The `UsePreviousValue` difference between the two deploy paths is real but separate; it goes to its own issue (Decision 5).
- Rollback is reverting the scripts. No stored data migrates.

## 5. Gaps and observations

- Earlier `config.py` runs created `defaults/{prefix}-defaults.json` files, possibly for mistyped prefixes (the issue shows `'xcme'`). The fix does not delete them. The CHANGELOG tells admins to review `defaults/` for files they did not create.
- `defaults/` changes reach only new installs (`AGENTS.md`, "Updates only affect the cli and docs directory"), so the sample change (Decision 4) does not affect existing installs. Existing installs that copied `DeployBucket` into a real defaults file are covered by Decisions 2 and 3 and need no action.
- Headless prompts outside this issue: the AWS SSO login inside `AWSSessionManager` can still be interactive. Out of scope; note only.
- RV1 (end-to-end deploy) is verified by the maintainer before release (Decision 6).

## 6. Proposed approach

### 6.1 Skeleton uses only template parameters (`config.py`)
In `generate_skeleton()`, keep the existing merge order (stage defaults, defaults hierarchy, samconfig stage values, then `Prefix`/`ProjectId`/`StageId` from the arguments). Then build the output `parameter_overrides` by iterating the template's `parameters` in template order: take the merged value if present, else the template `Default`, else `''`. Keys the template does not declare are dropped.

### 6.2 Headless rejects unknown parameters (`config.py`, Decision 2)
`validate_all_parameters()` reports every `parameter_overrides` key that the template does not declare as a failure, instead of skipping it. `run_headless_mode()` already combines these failures with the deploy-parameter failures and exits 1 before writing anything. For unknown parameters the failure line names the parameter and does not print the value, and the error tells the user to remove the parameter or rerun `--skeleton`. No samconfig is written, no git commit runs, and the skeleton file is kept.

### 6.3 Stop writing defaults (`config.py`, Decision 1)
Remove the `check_for_default_json()` call from `save_config()` and the `_headless_auto_save_defaults()` call from `run_headless_mode()`. Delete `check_for_default_json`, `set_future_defaults`, `read_defaults_file`, `write_defaults_file`, and `_headless_auto_save_defaults`. Update the `run_headless_mode()` docstring step list. Reading defaults through `DefaultsLoader` is unchanged, so defaults still pre-fill prompts and skeletons.

### 6.4 deploy.py drops undeclared parameters on the change-set path (Decision 3)
In `_cfn_deploy_packaged()`, parse the resolved template's `Parameters` section with the existing `_CfnLoader`, keep only declared keys in `cfn_parameters`, and print one warning that names the dropped keys and suggests rerunning `config.py` for the stage. In headless mode the warning goes to standard error. The values summary shows only the parameters actually sent. The `sam deploy` branch is unchanged.

### 6.5 Sample defaults (Decision 4)
In `defaults/pipeline/sample.defaults.json`, remove `DeployBucket` and leave `parameter_overrides` as `{}`. Keep the `atlantis.role_arn` and `tags` entries.

### 6.6 Tests, docs, versions, changelog
- Tests and docs per Section 4.2.
- Version markers for `cli/config.py` and `cli/deploy.py` per `.kiro/steering/ascs-cli-script-versioning.md` on the day of implementation (both are `v0.3.0/2026-12-21` now).
- CHANGELOG v0.0.23, referencing this spec and [#6](https://github.com/63Klabs/atlantis-sam-config-scripts/issues/6):
  - **Fixed**: `config.py` skeleton contains only template parameters; headless rejects unknown parameters; headless no longer prompts. `deploy.py` drops undeclared parameters on the CloudFormation change-set path with a warning.
  - **Removed**: `config.py` no longer saves values to `defaults/` in any mode. Admin note: review `defaults/` for `{prefix}-defaults.json` files created by earlier runs.
  - Sample defaults change, noted as affecting new installs only (same wording as the v0.0.20 entry).
- Verification: the full test suite passes during implementation. Before release, the maintainer runs the end-to-end check in a sandbox account (Decision 6).

**Alternatives considered:**
- *Filter only in `build_config_headless()`.* Leaves the skeleton misleading, so a user or agent edits values that are thrown away. Rejected.
- *Keep defaults saving but make headless skip it.* Fixes the prompt but keeps developer writes to admin files. Rejected (Decision 1).
- *Strip unknown keys from the defaults files.* The files are admin-owned and legitimately hold keys for other templates (for example `ServiceRolePath` for service-role templates). Rejected.
- *Drop unknown skeleton keys with a warning.* A typo would be lost from an automated run. Rejected (Decision 2).

## 7. Related improvements

| Item | Class | Rationale | Effort | Risk |
|------|-------|-----------|--------|------|
| `deploy.py` drops undeclared parameters (6.4) | Include (Decision 3) | Repairs samconfigs already written with extras; parity with `sam deploy` | S | Low |
| Headless rejects unknown skeleton keys (6.2) | Include (Decision 2) | Catches stale skeletons and typos | S | Low |
| Remove `DeployBucket` from pipeline sample defaults (6.5) | Include (Decision 4) | Obsolete key in a new-install sample | S | Low |
| Emit skeleton parameters in template order | Include | Easier editing, no behavior change | S | Low |
| CHANGELOG note to review stray `{prefix}-defaults.json` files | Include | Earlier runs created them | S | Low |
| `deploy.py` change-set path does not send `UsePreviousValue` for template parameters missing from samconfig, unlike `sam deploy`; on update those fall back to the template `Default` | Spin off: separate issue (Decision 5) | Behavior difference between the two deploy paths, separate from this bug | M | Medium |
| Headless writes progress text to standard output (`process_template_content()`, `save_config()`) | Dropped (Decision 5) | No consumer needs clean standard output | - | - |
| `git add .` in commit helpers stages every untracked, non-ignored file | Dropped (Decision 5) | Accepted as is; see Section 8 | - | - |
| `prompt_for_parameters()` crashes if a ParameterGroup lists a name missing from `Parameters` (`param_def` is `None`, `cli/config.py:271-279`) | Note | Only with a malformed template | S | Low |
| Headless does not derive `PrefixUpper` from `Prefix` as interactive mode does (`cli/config.py:236-237`) | Note | Matters only if a template declares `PrefixUpper`; not checked | S | Low |

## 8. Risks and mitigations

| Risk | Mitigation |
|------|------------|
| Admins relied on `config.py` to seed `defaults/` on first use | CHANGELOG "Removed" entry and a `docs/SCRIPT-GUIDE.md` note that admins maintain `defaults/` by hand. The shipped samples show the format. |
| Existing skeletons in `local-init/` now fail headless with unknown-parameter errors | The error says to remove the names or rerun `--skeleton`. Skeletons are temporary by design (0-0-17 Q13/Q14). |
| `deploy.py` filter hides a real misconfiguration (a parameter renamed in a new template version) | The warning names every dropped key and suggests rerunning `config.py`. `sam deploy` already drops them silently today. |
| Removing `patch('config._headless_auto_save_defaults')` lines misses one and breaks the suite | Grep shows 12 uses in 3 files; run the full suite. |
| `git add .` still commits any other uncommitted change in the repository, including hand edits under `defaults/` (residual, accepted in Decision 5) | `config.py` no longer creates such changes itself. Interactive mode still asks before committing. |
| Parameters missing from a samconfig revert to the template `Default` on change-set updates | Unchanged by this work; tracked in the separate issue (Decision 5). |

## 9. Locked decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | (Q1 = A) `config.py` stops writing `defaults/` in all modes. The prompts and the write functions are removed. | Matches the issue; `defaults/` is admin-owned; agents must not modify it (`AGENTS-FOR-END-USE.md:14`). Supersedes 0-0-17 Requirement 6.5. |
| 2 | (Q2 = A) Headless fails validation when the skeleton has parameters the template does not declare. Names are listed without values; nothing is written; the skeleton is kept. | Fail-closed on untrusted input; consistent with how headless already handles validation failures. |
| 3 | (Q3 = A) `deploy.py` drops undeclared parameters on the CloudFormation change-set path and warns with their names. | Repairs existing samconfigs; parity with `sam deploy`. |
| 4 | (Q4 = A) Remove `DeployBucket` from `defaults/pipeline/sample.defaults.json` and leave `parameter_overrides` empty. | The key is obsolete; the artifact bucket is already in `defaults/defaults.json` as `S3ArtifactsBucket`. |
| 5 | (Q5) (a) `UsePreviousValue` parity: create a separate issue. (b) Headless standard output: drop. (c) `git add .` staging: drop. | User disposition. Residual risk of (c) recorded in Section 8. |
| 6 | (Q6 = B) Unit tests during implementation; the maintainer runs the end-to-end check in a sandbox account before release: `--skeleton` then `--headless --deploy` for `template-pipeline.yml`, and one `deploy.py` run against a samconfig that still has the extra keys. | Confirms the config fix and the deploy filter against real CloudFormation without the agent creating stacks. |

## 10. Open questions and recommendations

No open questions.

Question history: Q1 (Decision 1), Q2 (Decision 2), Q3 (Decision 3), Q4 (Decision 4), Q5 (Decision 5), Q6 (Decision 6).
