# config.py: validate prefix and project_id arguments before they are used in file paths

> **Status**: Locked, 2026-12-19
> **Issue**: [ISSUE.md](ISSUE.md) (GitHub issue #18)
> **Reviewed against**: `dev` at `050dae4` on 2026-12-19. The issue was checked against `b189708`. Since then `cli/config.py` gained the length warnings from spec 0-0-22 (+235 lines), so every `config.py` line number in the issue has moved. `CHANGELOG.md` has an uncommitted `v0.0.23 (unreleased)` header.

## 1. Summary

`config.py`, `deploy.py`, and `delete.py` build paths under `samconfigs/`, `defaults/`, and `local-init/` from the `prefix`, `project_id`, and `stage_id` positional arguments. No check runs on the arguments themselves. A value containing `/`, `\`, `..`, or a leading `/` produces a path outside those directories. The template's `AllowedPattern` is applied only later, to the value accepted at a prompt (interactive) or to the skeleton file's values (headless). In headless mode the paths, the stack name, and the defaults file name keep using the arguments even when the skeleton holds different values.

The fix adds one pure helper in `cli/lib/atlantis.py` that checks the three names against the allowlist `^[a-z0-9][a-z0-9-]*$`. The three scripts call it before any path, AWS login, or git operation. `config.py` also applies it to values typed at the `Prefix`, `ProjectId`, and `StageId` prompts and at the new-stage prompt. Headless mode fails when a non-empty skeleton `Prefix`, `ProjectId`, or `StageId` differs from the argument.

## 2. Assessment of the issue

| # | Claim | Verdict | Evidence |
|---|-------|---------|----------|
| 1 | `get_samconfig_dir` builds `samconfigs/<prefix>/<project_id>`; `save_config` runs `os.makedirs` and writes the file | **Confirmed** (lines moved) | `cli/config.py:2574-2578`; `save_config` `os.makedirs` and `open(..., 'w')` at `:2202-2204`. |
| 2 | `get_skeleton_file_path` builds `local-init/<prefix>-<project_id>-...json` from the arguments | **Confirmed**, and `stage_id` is also in the name for `pipeline` and `network` | `cli/config.py:2600-2616`. |
| 3 | `DefaultsLoader` reads `<prefix>-defaults.json` and `<prefix>-<project_id>-defaults.json`; `check_for_default_json` writes `<prefix>-defaults.json` | **Confirmed**, plus a third writer | Reads: `cli/lib/atlantis.py:509-527` (six candidate files, including under `defaults/<infra_type>/`). Writes: `check_for_default_json` `cli/config.py:995`, `:1030`; headless `_headless_auto_save_defaults` `:3225`, `:3310`. |
| 4 | `_validate_args` checks only `infra_type` and the service-role `project_id` | **Confirmed** | `cli/config.py:187-200`. |
| 5 | `pathlib` joins: `..` climbs out, a leading `/` replaces the left side | **Confirmed by probe** | A read-only probe (no I/O, `ConfigManager.__new__` with attributes set) gave: prefix `bad/name` → `samconfigs/bad/name/app/samconfig-bad/name-app-pipeline.toml`; prefix and project `..` → samconfig two levels above the repository; prefix `/tmp/x` (storage) → skeleton at `/tmp/x-app-storage.json`; stage `../../x` → skeleton name collapses inside `local-init/`, and more `..` segments climb further. |
| 6 | In headless mode the paths are built from the arguments, not the validated skeleton values | **Confirmed**, with more effects than the issue states | `ConfigManager` is built from `args` (`:3070-3075`); skeleton path from args (`:3083`). `get_stack_name` uses `self.prefix`, `self.project_id`, `self.stage_id` (`:2546-2572`), so the stack name follows the arguments while `parameter_overrides.Prefix` follows the skeleton. `build_config_headless` keys the deployment by the skeleton `StageId` (`:2127`) while `save_config` reads `deployments[self.stage_id]` (`:2159`). A mismatch produces an inconsistent samconfig. |
| 7 | Interactive mode catches a bad value at the first prompt, after read-only lookups | **Confirmed** | `__init__` runs `DefaultsLoader` (`:137-145`); `main()` calls `read_samconfig` (`:3355`) before prompts. After a prompt, `self.prefix`/`project_id`/`stage_id` take the typed, template-validated value (`:312-323`), so later writes use it. |
| 8 | Templates' `AllowedPattern` is lowercase letters, digits, and dashes | **Confirmed**, one exception | Fetched from `s3://63klabs/atlantis/templates/v2/` on 2026-12-19: `Prefix` and `StageId` `^[a-z][a-z0-9-]{0,6}[a-z0-9]$`, `ProjectId` `^[a-z][a-z0-9-]{0,24}[a-z0-9]$` in `template-pipeline`, `template-pipeline-github`, `template-network-route53-cloudfront-s3-apigw`, `template-service-role-pipeline`, `template-storage-cache-data`. **`template-storage-s3-artifacts` allows an empty `Prefix`** (`...|^$`, "to open account-wide access"). |
| 9 | `deploy.py`, `delete.py`, and `import.py` "take the same arguments" | **Partially confirmed** | `deploy.py` and `delete.py` take `infra_type prefix project_id [stage_id]` and build the same `samconfigs/<prefix>/<project_id>` path (`cli/deploy.py:811-823`, `cli/delete.py:83-91`). `deploy.py` has no `_validate_args` at all. `delete.py` rewrites or unlinks the samconfig and runs `rmdir` on its parent (`cli/delete.py:520-535`). **`import.py` takes a single `stack_name`**, used in `samconfig-{stack_name}_...toml` (`cli/import.py:253-255`). |
| 10 | Impact is low because the user supplies the arguments on their own machine | **Confirmed**, with a caveat | True for interactive use. Headless mode is designed for agents and pipelines (`CHANGELOG` v0.0.17), where the arguments may be derived from text the user did not write. |

Runtime verification: claim 5 was verified with a probe that only computes paths. No end-to-end run is needed before implementation. Tests cover the behavior without AWS (see 4.2).

## 3. Current state

- **Startup order.** `config.py` `main()` parses arguments, runs `validate_mode_flags` (`:3317`), then routes. Skeleton mode creates the fixed `local-init/` directory (`:2968`) and then constructs `ConfigManager`. Headless mode runs `Git.headless_git_pull()` (`:3067`) **before** `ConfigManager`. Interactive mode constructs `ConfigManager` (`:3333`), which runs `_validate_args` (`:121`) before the AWS session and `DefaultsLoader`. `deploy.py` `main()` runs a git pull (headless or prompted) before constructing `TemplateDeployer`. `delete.py` `main()` prints its caution banner and then constructs `StackDestroyer`, whose `_validate_args` checks only `infra_type` (`cli/delete.py:73-76`).
- **Error style.** `validate_mode_flags` uses `sys.exit("Error: ...")` (`:2936-2945`). `_validate_args` raises `click.UsageError`. Callers catch it as a generic `Exception` and exit 1 with "Error initializing configuration manager" (`:3343-3345`) or "Error: initialization failed" (headless, `:3078-3079`). `delete.py` catches it as "Unexpected error" and exits 1.
- **Copy semantics.** Interactive mode deliberately lets the user type a different `Prefix` or `ProjectId` to copy a configuration. `build_config` detects this by comparing to `sys.argv[2]`/`[3]` and starts with empty deployments (`:1972`). `build_config_headless` has the same comparison against `self.prefix`/`self.project_id` (`:2083`), but in headless mode `self.prefix` never changes, so the stack name and paths stay on the arguments. This spec does not change interactive copy mode.
- **`stage_id`.** `None` becomes the literal `'default'` (`:115`). In interactive `pipeline`/`network` runs without a stage, `prompt_for_stage_id` takes free text with only a non-empty check (`:2340-2346`). The template's `StageId` prompt then validates it.
- **`service-role`.** `project_id` must be one of `pipeline`, `storage`, `network` (`:195-200`). All three match the allowlist.
- **History.** `_validate_args` dates from the `cli/` move (`807e782`). No earlier attempt at name validation exists to preserve. Spec 0-0-22 Decision 5 spun this issue off and decided that warnings never echo name values (0-0-22 D4).
- **Sibling spec.** `0-0-23-review-skeleton-creation-and-headless-for-config` (ISSUE only) proposes that `config.py` stop writing defaults files, which would remove `check_for_default_json` and `_headless_auto_save_defaults` as write sinks. It also edits `run_headless_mode`.

## 4. Review

### 4.1 Security

- **Trust boundary.** The positional arguments are the boundary. Interactive users type them. Headless runs may receive them from an agent or a pipeline. The skeleton JSON in `local-init/` is a second input in headless mode, written by `--skeleton` and possibly edited by an agent.
- **Sinks.** Directory creation and file writes (`save_config`, defaults writers, skeleton write), file reads (`DefaultsLoader`, `read_samconfig`, skeleton read), and in `delete.py` an `unlink` and `rmdir`. The `samconfig-<prefix>-<project_id>-<infra>.toml` filename limits what can be overwritten, but `/` inside `prefix` moves the file anywhere the user can write.
- **Allowlist over deny-list.** A deny-list of `/`, `\`, `..` misses Windows drive letters (`C:`), alternate data streams (`:`), control characters, and trailing dots. The allowlist `^[a-z0-9][a-z0-9-]*$` closes all of these and matches every Atlantis template (Decision 1).
- **Fail closed, early.** The check runs before any git pull, AWS login, or file access in all three scripts. A rejected run exits 1 with no file created.
- **Error output.** Messages name the argument and the rule, not the value (D4). This avoids echoing terminal escape sequences from agent-supplied input.
- **Related sink (not in this issue).** After configuration, `config.py` `main()` runs `os.system(deploy_command)` (`:3471-3475`), a shell string built from prefix, project, stage, and `--profile`. With this fix the three names are safe, but `--profile` is not checked. Spun off (Decision 5b).
- **Disclosure.** The repository and the issue are public, and the impact is local and self-inflicted. No embargo is needed. This plan keeps probe detail to what the decisions need.

### 4.2 Software engineering

- **One helper.** A pure static method in `cli/lib/atlantis.py` `Utils` plus a module constant for the pattern. It returns one message per bad argument and skips a `stage_id` of `None` or `'default'`. All three scripts already import from `lib.atlantis`.
- **Call sites.** `config.py` `main()` right after `validate_mode_flags`, and `ConfigManager._validate_args`. `deploy.py` `main()` right after `parse_args`, before the git pull. `delete.py` `main()` right after `parse_args`, before the banner, and `StackDestroyer._validate_args`. The service-role check in `config.py` stays as is.
- **Headless consistency.** After `validate_all_parameters` succeeds (`:3110-3124`), compare skeleton `Prefix`, `ProjectId`, `StageId` with the arguments, only for parameters the template declares (as 0-0-22 D3 does). An empty skeleton `Prefix` passes, because `template-storage-s3-artifacts` allows it and template validation has already accepted it. When `stage_id` was omitted (`'default'`) and the template declares `StageId` with a non-empty skeleton value, that is a mismatch. The message tells the user to pass `stage_id` (D7).
- **Typed values.** For Atlantis templates the prompt's `AllowedPattern` already guarantees safe typed values. Custom templates may declare no pattern, and `self.prefix` then takes whatever was typed. The prompt loop and `prompt_for_stage_id` re-prompt on a non-empty value that fails the helper (Decision 4).
- **Compatibility.** Any existing samconfig directory with uppercase letters, underscores, or dots stops working under the allowlist. With Atlantis templates such directories cannot be produced, because the prompt rejects those characters and `self.prefix` is replaced with the accepted value. Organizations with custom templates could have them. The CHANGELOG entry states the rule.
- **Tests.** New `tests/test_name_argument_validation.py`: unit tests for the helper (valid names, `/`, `\`, `..`, leading `/`, `:`, uppercase, underscore, empty, `'default'` stage, service-role infra names) and Hypothesis property tests (any string outside the allowlist is rejected; every accepted string, joined under a base directory, resolves inside it). Flow tests: `config.py` `main()` exits 1 before `Git.headless_git_pull` and before `ConfigManager` is built; `deploy.py` `main()` exits 1 before its git pull and before `TemplateDeployer`; `delete.py` `main()` exits 1 before `StackDestroyer`; headless mismatch exits 1 for each of the three parameters; empty skeleton `Prefix` passes; undeclared parameters are not compared; typed invalid `Prefix` and new-stage names re-prompt. Existing tests use `acme`, `acmecorp`, `myapp`, `dev`, `default`, and mostly bypass `__init__` (`tests/test_headless_flow.py:99`), so none should break.
- **Docs and release.** `docs/SCRIPT-GUIDE.md` sections for `config.py`, `deploy.py`, and `delete.py`; the `config.py` `EPILOG` notes (`cli/config.py:2860-2867`); a `### Security` entry under `v0.0.23 (unreleased)` in `CHANGELOG.md` linking this spec and #18; `VERSION` bumps (D6). All changes stay in `cli/` and `docs/`, so `update.py` delivers them.

### 4.3 Cloud engineering

- No template, IAM, or stack change. The templates belong to `63Klabs/atlantis-sam-templates` and are not modified.
- The allowlist is consistent with AWS naming: S3 bucket names allow only lowercase letters, digits, dots, and hyphens ([bucket naming rules](https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucketnamingrules.html)), and Atlantis puts `Prefix`, `ProjectId`, and `StageId` in bucket names. CloudFormation stack names allow letters, digits, and hyphens.
- Stage behavior is identical across stages. A rejected run touches no AWS API, because the check runs before the session is created.
- Rollout: ships with `update.py`. Rollback: run `update.py` to an earlier release. No stored data changes.
- Observability: the rejection goes to stderr and, through `Log`, to `cli/logs`, without the value.

## 5. Gaps and observations

1. The issue does not mention `stage_id`'s role in the skeleton path for `pipeline` and `network`. The probe shows it traverses like the others. It is included (D1).
2. The issue does not mention that `template-storage-s3-artifacts` allows an empty `Prefix`. The headless comparison and the typed-value check both let an empty `Prefix` through.
3. The issue's open point "read the pattern from the selected template" is not feasible at argument time, because the template is chosen later and comes from S3 or a samconfig. The prompt and `validate_all_parameters` already apply the template pattern afterward (D2).
4. `import.py` takes a stack name, not these arguments (claim 9). Spun off (Decision 5a).
5. Headless mismatches already produce inconsistent samconfigs today (claim 6). The consistency check fixes a correctness bug as well as the path issue.
6. The sibling spec on skeleton and headless also edits `run_headless_mode`. Whichever lands second must rebase on the other. No functional conflict is expected.
7. Windows reserved device names (`con`, `nul`, `aux`, `prn`, `com1`-`com9`, `lpt1`-`lpt9`) pass the allowlist and behave oddly as directory names on Windows. Note only. Atlantis stack and resource names make them very unlikely.

## 6. Proposed approach

1. **Constant and helper in `cli/lib/atlantis.py`.** Add a module constant `NAME_ARGUMENT_PATTERN = r'^[a-z0-9][a-z0-9-]*$'` and a static method `Utils.get_name_argument_errors(prefix, project_id, stage_id=None) -> List[str]`. It returns one message per argument that does not fully match the pattern, in the order `prefix`, `project_id`, `stage_id`, and an empty list when all match. Each message names the argument and states the rule ("must contain only lowercase letters, digits, and dashes, and must not start with a dash"). It never includes the value. A `stage_id` of `None` or `'default'` is skipped. An empty `prefix` or `project_id` is an error. The method has no I/O, never exits, and has a Google-style docstring with an example.
2. **`config.py` `main()`.** Immediately after `validate_mode_flags(args)` and before routing to skeleton, headless, or interactive mode, call the helper on `args.prefix`, `args.project_id`, `args.stage_id`. On any error, log each message with `Log.error` and `sys.exit` with `Error:` lines on stderr, exit status 1.
3. **`ConfigManager._validate_args`.** Call the same helper after the infra-type check and raise `click.UsageError` with the joined messages. Keep the existing infra-type and service-role checks.
4. **Headless consistency in `run_headless_mode`.** After the validation-failure exit and before the name length warnings, for each of `Prefix` (argument `prefix`), `ProjectId` (`project_id`), and `StageId` (`stage_id`) that the template declares, read the skeleton value from `parameter_overrides`. If it is non-empty and not equal to the argument, collect a line `Parameter '<Param>' in the skeleton file does not match the <argument> argument.` If any lines were collected, exit 1 with `Error: skeleton file does not match the arguments:` followed by the lines. When `StageId` mismatches because `stage_id` was omitted, add `Pass stage_id as the fourth argument.` An empty skeleton `Prefix` passes.
5. **Typed values in `config.py`.** In `prompt_for_parameters`, after `validate_parameter` succeeds for `Prefix`, `ProjectId`, or `StageId` and the value is non-empty, run the helper on that value. If it fails, show the existing "Invalid value for <param>" message with the helper's rule text and re-prompt. In `prompt_for_stage_id`, re-prompt with the rule text when the entered name fails the helper.
6. **`deploy.py`.** In `main()`, immediately after `parse_args()` and before the git pull, call the helper on the three arguments. On error, log and `sys.exit` with `Error:` lines, exit status 1.
7. **`delete.py`.** In `main()`, immediately after `parse_args()` and before the caution banner, call the helper with the same exit behavior. Also call it in `StackDestroyer._validate_args`, raising `click.UsageError`.
8. **Tests** as listed in 4.2, using `pytest` and `hypothesis` from `cli/requirements-test.txt`.
9. **Docs and release.** Update `docs/SCRIPT-GUIDE.md` for the three scripts and the `config.py` `EPILOG` with the naming rule and the headless match rule. Add a `### Security` entry to `v0.0.23 (unreleased)` in `CHANGELOG.md` that links this spec and #18, states the allowed characters, and notes that existing samconfig directories with other characters must be renamed. Bump `VERSION` per D6.

**Alternatives considered**

- *Read `AllowedPattern` from the selected template before building paths.* Not feasible: the template is selected after paths are first used (claim 7, gap 3).
- *Deny-list only `/`, `\`, `..`.* Misses `:`, control characters, and other platform quirks. Rejected (Decision 1).
- *Exact Atlantis patterns with lengths.* Duplicates the template and blocks custom templates with longer names. Rejected (Decision 1).
- *Resolve each path and check it stays under its base directory (`Path.resolve().is_relative_to(base)`).* Sound as a second layer, but it needs changes at every path builder in three scripts and still lets names through that no template accepts. Not chosen. The allowlist makes containment hold by construction, and the property test asserts it.
- *Warn on headless mismatch, or adopt the skeleton values for paths.* Warning keeps the inconsistent samconfig. Adopting changes where the skeleton is found and needs headless copy semantics. Rejected (Decision 3).

## 7. Related improvements

| Item | Class | Rationale | Effort | Risk |
|------|-------|-----------|--------|------|
| Headless consistency check between skeleton names and arguments | Include (Decision 3) | Same root cause. Fixes the inconsistent samconfig in claim 6. | S | Low |
| Check typed `Prefix`/`ProjectId`/`StageId` and `prompt_for_stage_id` input | Include (Decision 4) | Closes the custom-template gap where typed values reach paths unchecked. | S | Low |
| Same check in `deploy.py` and `delete.py` | Include (Decision 2) | Same arguments, same path builder. `delete.py` unlinks and rewrites files. | S | Low |
| `import.py`: check `stack_name` against the CloudFormation stack name pattern before it is used in a file name | Spin off (Decision 5a) | Different argument and rule. | S | Low |
| `config.py` `main()` runs `os.system(deploy_command)` with an unquoted `--profile`; replace with `subprocess.run` and an argument list | Spin off (Decision 5b) | Shell injection sink in the same script. Not a path issue. | S | Low |
| `build_config` compares typed values to `sys.argv[2]`/`[3]` (`:1972`) instead of the parsed arguments, which is wrong when options precede positionals | Spin off (Decision 5c) | Separate bug. Needs runtime verification in that issue. | S | Low |
| Interactive run that clears `Prefix` (allowed by `template-storage-s3-artifacts`) sets `self.prefix = ''`; `get_stack_name` then starts with `-` (`:2562`), which CloudFormation rejects | Spin off (Decision 5d) | Separate bug. Needs runtime verification with that template in that issue. | S | Low |
| Windows reserved device names pass the allowlist | Note only | Unlikely with Atlantis naming. | S | None |

## 8. Risks and mitigations

| Risk | Mitigation |
|------|------------|
| An organization with custom templates uses uppercase, underscores, or dots in names and existing samconfig directories | The CHANGELOG entry states the rule and the rename step. Rollback through `update.py`. |
| Headless runs that relied on a skeleton value differing from the argument now fail | They were producing inconsistent samconfigs (claim 6). The error names which parameter differs. Empty `Prefix` stays allowed. |
| Headless pipeline runs that omit `stage_id` now fail when the skeleton sets `StageId` | The stack name already ignored the skeleton `StageId` in that case. The error tells the user to pass `stage_id`. |
| Merge conflict with the sibling headless spec | Both edit `run_headless_mode`. Land one, then rebase the other. |
| Validation in several places drifts | Every call site uses the same helper and constant in `cli/lib/atlantis.py`. |
| Error message echoes hostile input | Messages name the argument, never the value (D4). |

## 9. Locked decisions

| # | Decision | Rationale |
|---|----------|-----------|
| 1 | Q1-B: arguments are checked against the allowlist `^[a-z0-9][a-z0-9-]*$`, with no length rules. | Closes every path case by construction, matches all Atlantis templates and S3 naming, and leaves length rules to templates and the 0-0-22 warnings. |
| 2 | Q2-B: `config.py`, `deploy.py`, and `delete.py` all get the check. The helper and constant live in `cli/lib/atlantis.py` (`Utils`). | Same arguments and path builder in all three. `delete.py` has the least reversible file operations. `import.py` takes a stack name and is spun off. |
| 3 | Q3-A: headless mode exits 1 when a declared `Prefix`, `ProjectId`, or `StageId` has a non-empty skeleton value that differs from the argument. An empty skeleton `Prefix` passes. | The skeleton is found by the arguments, so they are the source of truth. Prevents the inconsistent samconfig. |
| 4 | Q4-A: non-empty values typed at the `Prefix`, `ProjectId`, and `StageId` prompts, and names entered at `prompt_for_stage_id`, are checked with the same helper and re-prompted on failure. | Covers custom templates without an `AllowedPattern`. No change for Atlantis templates. |
| 5 | Q5-A: all four tangential items are spin-offs: (a) `import.py` `stack_name` check, (b) replace `os.system(deploy_command)`, (c) `build_config` `sys.argv` indexing, (d) empty `Prefix` stack name. | Separate weaknesses or bugs. Keeps this spec focused. |
| D1 | `stage_id` is checked with the same rule as `prefix` and `project_id`. `None` and `'default'` are skipped. | It is in the skeleton file name for `pipeline` and `network`, and the probe shows it traverses (claim 5). |
| D2 | The rule is a fixed constant, not read from the template and not configurable in `defaults/settings.json`. | The template is unknown at argument time (gap 3). Template validation still applies afterward. |
| D3 | Each script checks in `main()` before any git pull, AWS login, or file access. `config.py` and `delete.py` also check in `_validate_args`. | Fails closed before any side effect. `_validate_args` covers other constructors. |
| D4 | Error messages name the argument and the rule, never the value. | Same as 0-0-22 D4. Values may come from agents. |
| D5 | Exit status 1 with `Error:` lines on stderr, matching `validate_mode_flags`. | Consistent with existing argument errors in `config.py`. |
| D6 | `VERSION` bumps, dated the implementation day: `config.py` PATCH `v0.2.0` → `v0.2.1`; `deploy.py` PATCH `v0.2.0` → `v0.2.1`; `delete.py` PATCH `v0.0.3` → `v0.0.4`; `cli/lib/atlantis.py` MINOR `v0.2.0` → `v0.3.0` (new public helper). CHANGELOG entry under `### Security` in `v0.0.23 (unreleased)`. | `ascs-cli-script-versioning`, and the 0-0-21 precedent for a `### Security` section. |
| D7 | In headless mode, an omitted `stage_id` (`'default'`) with a non-empty skeleton `StageId` on a template that declares `StageId` counts as a mismatch. The error tells the user to pass `stage_id`. | Follows from Decision 3. The stack name already ignored the skeleton `StageId` in that case. |

D1-D6 were listed for veto in the draft and were not vetoed. D7 follows directly from Decision 3.

**Spin-off disposition:** Decision 5 items (a)-(d) are to be filed as separate issues. They have not been created.

## 10. Open questions and recommendations

No open questions.
