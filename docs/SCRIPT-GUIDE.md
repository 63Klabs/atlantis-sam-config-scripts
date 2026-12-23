# In-Depth Guide to Serverless Deployments using 63K Atlantis

I bet you hate arriving to an In-Depth guide that is empty.

My apologies, but while the scripts are stable, they are still under development.

Beyond the tutorials, you can use the `-h` for any of the scripts to receive guidance on their use, arguments, options, and flags.

Let's start off with an overview of the scripts.

## Run scripts on the main branch

The SAM config repository is the source of truth for what is deployed. Every script in `cli/` stops with exit status 1 unless the SAM config repository that contains `cli/` has the `main` branch checked out. The check runs right after the arguments are read, before the script prompts, signs in to AWS, runs a git command, or reads or writes any file other than its log. `-h` works on any branch.

This rule applies to the SAM config repository only. The application repositories you create with `create_repo.py` still use the `dev`, `test`, and `main` branches.

There is no option, setting, or environment variable that turns the check off.

When the check fails, an interactive run shows a red, bordered message. A headless run (`--headless`) writes nothing to standard output and writes `Error:` lines to standard error.

| Blocked state | How to fix it |
|---------------|---------------|
| Another branch is checked out | Switch to `main` with `git checkout main`. The SAM config repository should have only one branch, so ask an administrator to delete the extra branch. |
| Detached HEAD | Run `git checkout main`. This also applies after a CI job checks out a commit or tag instead of a branch. |
| Not a git repository | Run the scripts from a clone of your SAM config repository, not from a downloaded zip. If the directory is a clone, look in `cli/logs/` for the git error. For example, git refuses to read a repository owned by another user ("dubious ownership"). |
| Git not found | Install git and make sure it is on your `PATH`. |

Agents must not create a branch, check out a branch other than `main`, or commit to any branch other than `main` in the SAM config repository. The scripts stop on any other branch.

### Rename a master branch to main

If your SAM config repository uses `master` (or another name) as its default branch, rename it to `main` before you run `update.py` or any other script. Run these commands in your SAM config repository:

```bash
# Start from the branch you are renaming and make sure it is current
git checkout master
git pull

# Rename it locally and publish it under the new name
git branch -m master main
git push -u origin main
```

Next, make `main` the default branch, so the remote no longer treats `master` as the default.

For CodeCommit:

```bash
aws codecommit update-default-branch --repository-name your-config-repo --default-branch-name main --profile your-profile
```

For GitHub, change the default branch under the repository's Settings, or use the GitHub CLI:

```bash
gh repo edit --default-branch main
```

Then delete `master` on the remote:

```bash
git push origin --delete master
```

Everyone else with a clone then updates it:

```bash
git fetch
git checkout main
git branch -D master
```

## create_repo.py

Create a GitHub or CodeCommit repository and seed it from an application starter, GitHub repo, or a ZIP stored S3 using the create_repo.py script

For usage info:

```bash
./cli/create_repo.py -h
```

> **Warning**: URLs and locations you give the scripts (`--source`, `updates.source`, template locations) are printed and written to `cli/logs/`. CI systems keep console output. Do not put tokens, passwords, or access keys in a URL. Use your AWS CLI profile for `s3://` locations and your GitHub CLI login for GitHub.

The script downloads and checks the source zip before it creates the repository. If the source cannot be downloaded, exceeds a limit, or contains a path that resolves outside the extraction directory, the script reports the problem and exits with status 1, and no repository is created. If a later step fails (creating the branches or seeding), a CodeCommit repository created for the run is deleted, and a GitHub repository is kept unless you answer `y` to the "Delete repository? (y/N)" prompt or run the script with `--cleanup-on-failure`.

### Source zip limits

| Limit | Default | Setting |
|-------|---------|---------|
| Entries in the zip | 10,000 | `max_members` |
| Uncompressed size of one entry | 25 MiB (26,214,400 bytes) | `max_member_bytes` |
| Uncompressed size of all entries | 250 MiB (262,144,000 bytes) | `max_total_bytes` |

Every entry counts, including directory entries and entries with the same name. Sizes are read from the zip's directory before any file is written. The download itself stops once it is larger than `max_total_bytes` plus 16 MiB.

To raise a limit, add `repositories.source_limits` to `defaults/settings.json`. Keys you leave out keep their defaults. Values must be whole numbers greater than 0. An unknown key or an invalid value stops the script with exit status 1.

```json
{
    "repositories": {
        "provider": "codecommit",
        "source_limits": {
            "max_members": 20000,
            "max_total_bytes": 524288000
        }
    }
}
```

### Pinning an S3 object version

An `s3://` source may end with `?versionId=<version>`, for example `--source s3://my-bucket/starters/app.zip?versionId=3HL4kqtJlcpXroDTDmJ.rmSpXd3dIbrHY`. The script downloads that version. This needs `s3:GetObjectVersion` on the object. For a public bucket, the bucket policy must grant `s3:GetObjectVersion`.

## config.py

Create and maintain a CloudFormation stack utilizing stack options stored in a samconfig file and a central template repository managed by your organization (or 63Klabs for training and getting started).

The config script will walk you through selecting a template and filling out stack parameters, options, and tags.

For usage info:

```bash
./cli/config.py -h
```

> **Warning**: URLs and locations you give the scripts (`--source`, `updates.source`, template locations) are printed and written to `cli/logs/`. CI systems keep console output. Do not put tokens, passwords, or access keys in a URL. Use your AWS CLI profile for `s3://` locations and your GitHub CLI login for GitHub.

The script reads the files in `defaults/` to pre-fill prompts and skeleton values, but it never writes to them, in any mode. It does not ask whether to save a value as a default. The administrator maintains the files in `defaults/`.

The script warns when the Prefix, ProjectId, or StageId you use are longer than recommended. Long names can cause a deployment to fail later, when a resource name exceeds an AWS limit (for example, S3 bucket names must not exceed 63 characters and IAM role names must not exceed 64 characters). The recommended lengths are:

| Value | Recommended maximum |
|-------|---------------------|
| Prefix | 6 characters |
| ProjectId | 20 characters |
| StageId | 6 characters |
| Prefix + ProjectId | 28 characters |
| Prefix + ProjectId + StageId | 32 characters |

The warning is advisory. It does not prompt, stop the script, or change the exit code. The template still enforces its own maximums (Prefix 8, ProjectId 26, StageId 8), and a value over a template maximum is rejected as before. The warning appears in interactive mode, with `--skeleton` and `--skeleton-verbose`, and with `--headless`. In headless mode each warning is written to standard error as a line that begins with `Warning:`, so standard output is unchanged. Only the parameters that the selected template declares are checked. For example, a service role template that declares only Prefix is checked for Prefix alone.

### Name rule for prefix, project_id, and stage_id

The `prefix`, `project_id`, and `stage_id` arguments are used to build file and directory names under `samconfigs/`, `defaults/`, and `local-init/`. Each one must:

- contain only lowercase letters, digits, and dashes
- not start with a dash
- not be empty

A value that breaks the rule stops the script with exit status 1 and one `Error:` line per invalid argument on standard error. The check runs before the script pulls from git, signs in to AWS, or reads or writes any file, so a rejected run changes nothing. This applies in interactive mode, with `--skeleton` and `--skeleton-verbose`, and with `--headless`. The optional `stage_id` is checked only when you provide it.

```bash
# Rejected: uppercase letters and underscores are not allowed
./cli/config.py pipeline Acme my_app test

# Accepted
./cli/config.py pipeline acme my-app test
```

The rule is checked in addition to the template's own limits on these parameters. A value that follows the rule can still be rejected by the template, for example for being too long.

Existing `samconfigs/` directories whose names contain other characters, such as uppercase letters or underscores, must be renamed before the scripts accept them.

In interactive mode, values you type at the `Prefix`, `ProjectId`, and `StageId` prompts, and the name you type for a new stage, are checked against the same rule. An invalid value is reported and you are prompted again. An empty value entered at a prompt is not checked by this rule. Choosing an existing stage from the list is not checked.

### Headless mode and the skeleton file

The skeleton file that `--skeleton` creates lists only the parameters the selected template declares. With `--headless`, a skeleton that holds any other parameter is rejected, because CloudFormation does not accept parameters a template does not declare. This can happen with a skeleton created before this check existed. The script exits with status 1 and prints the following on standard error, with one line for each undeclared parameter. The values are not printed.

```text
Error: validation failed:
  Parameter 'DeployBucket' is not declared by the template.
  Remove the undeclared parameters from the skeleton file, or rerun config.py with --skeleton to create a new one.
```

Undeclared parameters and values that break the template's constraints are reported together in one message. Nothing is written when this happens: no samconfig and no git commit, and `deploy.py` is not run. The skeleton file is kept so you can correct it or create a new one.

With `--headless`, the `Prefix`, `ProjectId`, and `StageId` values in the skeleton file must match the `prefix`, `project_id`, and `stage_id` arguments. The arguments decide the samconfig file and stack names, so a skeleton with different values would produce an inconsistent samconfig. When a value differs, the script exits with status 1 and prints the following on standard error, with one line for each value that differs. The values themselves are not printed.

```text
Error: skeleton file does not match the arguments:
  Parameter 'ProjectId' in the skeleton file does not match the project_id argument.
```

Nothing is written when this happens: no samconfig and no git commit. The skeleton file is kept so you can correct it or rerun with the right arguments.

- Only the parameters that the template declares are compared.
- A parameter that is missing or empty in the skeleton is not compared, so an empty `Prefix` is allowed (for example, for templates that permit one).
- If you leave out `stage_id` but the skeleton holds a non-empty `StageId`, the run fails and the script tells you to pass `stage_id` as the fourth argument.

The skeleton is still validated against the template first. If validation fails, you see the validation errors and the comparison is not run.

## deploy.py

After configuring a stack, you must deploy it. Although the scripts maintain a samconfig file, it utilizes a template repository hosted in S3, which, oddly, samconfig does not support even though CloudFormation templates can easily import Lambda code and nested stacks from S3.

The deploy script runs the `sam deploy` command after obtaining the template from S3 and providing it to the command as a temporary, local file.

For usage info:

```bash
./cli/deploy.py -h
```

> **Warning**: URLs and locations you give the scripts (`--source`, `updates.source`, template locations) are printed and written to `cli/logs/`. CI systems keep console output. Do not put tokens, passwords, or access keys in a URL. Use your AWS CLI profile for `s3://` locations and your GitHub CLI login for GitHub.

The `prefix`, `project_id`, and `stage_id` arguments follow the same name rule as `config.py`: only lowercase letters, digits, and dashes, no leading dash, and not empty. See [Name rule for prefix, project_id, and stage_id](#name-rule-for-prefix-project_id-and-stage_id). A value that breaks the rule stops the script with exit status 1 before it pulls from git, signs in to AWS, or reads any samconfig. This applies with and without `--headless`.

Templates that include modules from S3 (`AWS::Include` entries) are deployed through a CloudFormation change set. CloudFormation rejects parameters the template does not declare, so `deploy.py` does not send them. A samconfig written by an earlier version of `config.py` can contain such parameters. When any are left out, `deploy.py` prints a warning that names them (not their values) and gives the `config.py` command that removes them from the samconfig. The deployment continues.

```text
Warning: Parameters not declared by the template were not sent to CloudFormation: DeployBucket. To remove them from the samconfig, run ./cli/config.py pipeline acme myapp test
```

With `--headless`, the warning is a single `Warning:` line on standard error. `deploy.py` does not change the samconfig. Run the `config.py` command from the warning to remove the parameters. Templates deployed with `sam deploy` already ignore parameters they do not declare, so they show no warning.

## import.py

You probably have some stacks that were deployed prior to using the CLI scripts to manage them.

Import current stack configurations to a samconfig file.

You can also import the template that was used (if you need a copy).

From there you can tweak the samconfig file, upload the template to a central location (or apply a different one) and after formatting and saving to the proper location for the scripts to use, utilize the CLI scrips.

For usage info:

```bash
./cli/import.py -h
```

## update.py

While stable, the scripts are still under development. Various enhancements and fixes will be released.

The update script is essential in making sure you have the most current scripts.

> Note: Refer to, or create, your organization's policy reguarding WHO should be performing the updates and WHEN the updates should be performed.

The script is very friendly as it will kindly remind, and perform a pull of the configuration repository before proceeding. It will then push all changes back after completion. This ensures that the push/pull step is not forgotten and all subsequent pulls by developers have the new files! Files always go to the repository's target directories (`cli/` and `docs/` by default), whatever directory you run the script from.

The script runs on the `main` branch only (see [Run scripts on the main branch](#run-scripts-on-the-main-branch)). It no longer offers to switch to or create another branch, and it pushes the update to `main`. If your repository's main branch has another name, see [Rename a master branch to main](#rename-a-master-branch-to-main).

For usage info:

```bash
./cli/update.py -h
```

> **Warning**: URLs and locations you give the scripts (`--source`, `updates.source`, template locations) are printed and written to `cli/logs/`. CI systems keep console output. Do not put tokens, passwords, or access keys in a URL. Use your AWS CLI profile for `s3://` locations and your GitHub CLI login for GitHub.

`update.py` redacts credentials it recognizes in the lines that print the source, but redaction only catches known forms. `update.py` downloads GitHub sources without signing in, so a GitHub source must be public.

### Dry run

`./cli/update.py --dryrun` shows what an update would do and changes nothing in the repository.

```bash
./cli/update.py --dryrun
```

A dry run checks your AWS credentials first, as a normal run does, and starts an SSO sign-in if they have expired, whatever the source is. It then downloads the zip to the system temporary directory and removes it afterward, lists each member it would extract or skip, and writes the log under `cli/logs/`. It does not ask for confirmation, pull, create or change files or directories, commit, or push. In place of the pull and the commit and push, it prints one line ending in `(DRYRUN)` for each. It does not delete a zip that `updates.source` points to on your local file system.

A dry run exits with status 0 when every member would extract and 1 otherwise.

### Exit status

`update.py` exits with status 0 when the update was applied: the changes were pushed, there was nothing to commit, or you declined the push. It exits with status 1 on any failure or cancellation, including a failed download, a partial extraction, a failed `git pull`, `git commit`, or `git push`, and Ctrl+C. Headless jobs can check the status:

```bash
./cli/update.py --headless || echo "update.py failed"
```

If some files fail to extract, the update is not committed or pushed. Restore the target directories (by default `docs` and `cli`), then look for new untracked files the update added. Run these at the root of your SAM config repository. The script prints the same commands in a `git -C <repository root>` form that works from any directory.

```bash
git checkout -- docs cli
git status
```

## report_pipelines_managed_arns_param.py

Report the ARNs of the pipeline stacks deployed in CloudFormation, which can be useful for debugging or auditing purposes.

This particular script will report back which `*-pipeline` stacks are currently using additional Managed ARNs beside what is already included in the pipeline template.

Pipeline stacks create specific, scoped down CloudFormation and CodeDeploy service roles. However, you may need to grant these roles additional permissions to access specific resources. A managed policy can be added to the pipeline to grant these permissions.

> However: Adding additional managed policies to these service roles should be carefully considered.

While this is useful in preventing many custom pipelines from being created (and therefore difficult to control and manage) it can pose security risks if the policies being added are not carefully scoped, overly permissive, or used as "duct tape" fixes just to overcome permissions errors. The existing Service Roles are there for a reason.

When might a managed service role be useful? When a micro-service needs to be invoked by another micro-service. For example, when a Lambda Authorizer needs to be invoked by another application stack's API Gateway. The Lambda Authorizer stack can publish a managed policy that allows adding and removing invocation permissions to itself by other applications. (It can even further restrict that the gateway must have certain tags or naming conventions in place as well to scope it down).

To perform a periodic audit of what pipeline stacks are currently using extra Managed policies run the script.

For usage info:

```bash
./cli/report_pipelines_managed_arns_param.py -h
```

1. Scans all CloudFormation stacks in the account/region
2. Filters for stacks with names ending in -pipeline
3. Checks each pipeline stack for the two specific parameters:
4. CloudFormationSvcRoleIncludeManagedPolicyArns
5. CodeBuildSvcRoleIncludeManagedPolicyArns
6. Reports only stacks where at least one of these parameters is not empty

## delete.py

Deleting applications and their pipelines require a specific order to be followed. The application stack must be deleted first, followed by the pipeline, SSM parameters that were created during the build process, and finally clean-up of the SAM configuration file.

Lucky, the `delete.py` script takes care of all of this.

There are 2 manual steps that need to take place prior to running the delete script. Some organizations may restrict who can perform these steps to ensure proper checks and balances.

1. Manually add a tag to the pipeline stack with the key `DeleteOnOrAfter` and value of a date in `YYYY-MM-DD` format. (Add `Z` to end for UTC. Example `2026-07-09Z`). This can be done using the AWS CLI or AWS Web Console. (Note: Adding the tag outside of the config.py script may get over written if another deployment occurs before the stack is deleted (date set further into the future). For long term dates set the date tag using the config.py and then deploy.py scripts.)
	- `aws resourcegroupstaggingapi tag-resources --resource-arn-list "arn:aws:cloudformation:region:account:stack/stack-name/stack-id" --tags DeleteOnOrAfter=YYYY-MM-DD --profile your-profile`
2. Disable termination protection on both the application and pipeline stack:
	- `aws cloudformation update-termination-protection --stack-name STACK_NAME --no-enable-termination-protection --profile your-profile`

Once these steps are completed, you can run the delete script.

For usage info: 

```bash
./cli/delete.py -h
```

The `prefix`, `project_id`, and `stage_id` arguments follow the same name rule as `config.py`: only lowercase letters, digits, and dashes, no leading dash, and not empty. See [Name rule for prefix, project_id, and stage_id](#name-rule-for-prefix-project_id-and-stage_id). A value that breaks the rule stops the script with exit status 1 before it shows the caution banner, pulls from git, signs in to AWS, or changes any file.

The delete.py script has the following features to aid in clean-up:

- Pipeline destruction workflow:
	1. Prompts for git pull
	2. Validates pipeline and application stack ARNs
	3. Checks DeleteOnOrAfter tag with date validation (supports both local and UTC dates) and ensures termination protection is disabled.
	4. Final confirmation by entering prefix, project_id, and stage_id
	5. Deletes application stack first, then pipeline stack
	6. Deletes associated SSM parameters
	7. Updates/deletes samconfig entries
	8. Performs git commit and push
- Safety features:
	- Multiple validation steps before deletion
	- Proper error handling and logging
	- Stack deletion waiter to ensure completion
- Batch processing for SSM parameter deletion
- Future extensibility: Framework in place for storage, network, and iam types (currently shows not implemented message)
