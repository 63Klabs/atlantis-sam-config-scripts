"""Flow tests for the branch check in the main() functions of cli/.
Feature: ensure-scripts-are-running-on-the-main-branch
Covers the scripts' main(): on a blocked branch each script exits with status 1
before any AWS login, git command, or construction of its main class.
These tests use the real Git.exit_if_not_on_required_branch (marker
real_branch_check) with Git.get_current_branch patched to return 'feature-x'.
They need no AWS, git, or network access.
Requirements: 5.2 to 5.7, 8.6

Layout for later tasks: add one test class per script (or group of scripts),
decorated with @real_branch_check, that calls run_blocked_main() with the script's module, argv, and main class
patch targets, then use assert_blocked_exit() and assert_nothing_called().
"""
import contextlib
import importlib
import sys
from pathlib import Path
from unittest.mock import patch

import click
import pytest

# Add cli directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'cli'))

from lib.gitops import Git  # noqa: E402

BLOCKED_BRANCH = 'feature-x'
BANNER_TITLE = 'CANNOT RUN SCRIPTS ON BRANCHES OTHER THAN MAIN!'

# The marker is applied per class (not module-wide) so that the name-check
# ordering tests below can run with the autouse branch_check fixture.
real_branch_check = pytest.mark.real_branch_check


def run_blocked_main(module_name, argv, main_class_attrs, extra_attrs=()):
    """Run a script's main() on a blocked branch with every side effect patched.

    Args:
        module_name: Importable name of the script module (for example 'config').
        argv: Value for sys.argv, starting with the script name.
        main_class_attrs: Names of the main classes in the module to patch.
        extra_attrs: Dotted attribute paths in the module to patch (for example
            'DefaultsLoader' or 'os.makedirs').

    Returns:
        A dict with 'exc' (the SystemExit raised by main()), 'mocks' (patched
        objects keyed by name), and 'log' (the patched lib.gitops.Log).
    """
    module = importlib.import_module(module_name)
    mocks = {}
    with contextlib.ExitStack() as stack:
        log = stack.enter_context(patch('lib.gitops.Log'))
        stack.enter_context(
            patch.object(Git, 'get_current_branch', return_value=BLOCKED_BRANCH))
        stack.enter_context(patch.object(sys, 'argv', argv))
        # A script's `subprocess` is the same module object as lib.gitops's, so
        # this one patch also covers the script's own subprocess.run calls.
        mocks['subprocess.run'] = stack.enter_context(
            patch('lib.gitops.subprocess.run'))
        mocks['Git.prompt_git_pull'] = stack.enter_context(
            patch.object(Git, 'prompt_git_pull'))
        mocks['Git.headless_git_pull'] = stack.enter_context(
            patch.object(Git, 'headless_git_pull'))
        mocks['AWSSessionManager'] = stack.enter_context(
            patch.object(module, 'AWSSessionManager'))
        for attr in main_class_attrs:
            mocks[attr] = stack.enter_context(patch.object(module, attr))
        for dotted in extra_attrs:
            target, _, name = dotted.rpartition('.')
            owner = module
            for part in target.split('.') if target else []:
                owner = getattr(owner, part)
            mocks[dotted] = stack.enter_context(patch.object(owner, name))
        with pytest.raises(SystemExit) as exc_info:
            module.main()
    return {'exc': exc_info.value, 'mocks': mocks, 'log': log}


def assert_nothing_called(result):
    """Assert that none of the patched side-effect objects was used."""
    for name, mock in result['mocks'].items():
        assert not mock.called, f'{name} was called on a blocked branch'


def assert_blocked_exit(result, capsys, headless):
    """Assert the exit status and output of a blocked run.

    Interactive runs exit with code 1 and print the banner to standard output.
    Headless runs print nothing to standard output and exit with a string of
    'Error:' lines.
    """
    code = result['exc'].code
    captured = capsys.readouterr()
    assert result['log'].error.called
    if headless:
        assert captured.out == ''
        assert isinstance(code, str)
        lines = code.split('\n')
        assert all(line.startswith('Error: ') for line in lines)
        assert lines[0] == f'Error: {BANNER_TITLE}'
        assert f'Current branch: {BLOCKED_BRANCH}' in code
    else:
        assert code == 1
        out = click.unstyle(captured.out)
        assert BANNER_TITLE in out
        assert f'Current branch: {BLOCKED_BRANCH}' in out
        assert 'Error:' not in out


@real_branch_check
class TestConfigBlocked:
    """config.py main() stops on a blocked branch in every mode."""

    EXTRA = (
        'DefaultsLoader',
        'os.makedirs',
        'run_skeleton_mode',
        'run_headless_mode',
    )
    BASE_ARGV = ['config.py', 'pipeline', 'acme', 'myapp', 'test']

    @pytest.mark.parametrize(
        'flags, headless',
        [
            ([], False),
            (['--skeleton'], False),
            (['--skeleton-verbose'], False),
            (['--headless'], True),
        ],
        ids=['interactive', 'skeleton', 'skeleton-verbose', 'headless'],
    )
    def test_exits_before_any_side_effect(self, flags, headless, capsys):
        result = run_blocked_main(
            'config', self.BASE_ARGV + flags, ['ConfigManager'], self.EXTRA)
        assert_blocked_exit(result, capsys, headless)
        assert_nothing_called(result)

    @pytest.mark.parametrize('flags', [[], ['--skeleton'], ['--headless']],
                             ids=['interactive', 'skeleton', 'headless'])
    def test_local_init_is_not_created_or_changed(self, flags, tmp_path, monkeypatch):
        # The real local-init/ may already exist in a developer's clone, so
        # compare its state before and after instead of asserting it is absent.
        monkeypatch.chdir(tmp_path)
        local_init = Path(importlib.import_module('config').__file__).resolve() \
            .parent.parent / 'local-init'

        def snapshot():
            if not local_init.exists():
                return None
            return sorted((p.name, p.stat().st_mtime_ns) for p in local_init.iterdir())

        before = snapshot()
        run_blocked_main(
            'config', self.BASE_ARGV + flags, ['ConfigManager'], self.EXTRA)
        assert snapshot() == before
        assert not (tmp_path / 'local-init').exists()

    def test_headless_deploy_does_not_start_deploy(self, capsys):
        argv = self.BASE_ARGV + ['--headless', '--deploy']
        result = run_blocked_main(
            'config', argv, ['ConfigManager'], self.EXTRA + ('os.system',))
        assert_blocked_exit(result, capsys, headless=True)
        assert_nothing_called(result)


@real_branch_check
class TestDeployBlocked:
    """deploy.py main() stops on a blocked branch with and without --headless."""

    @pytest.mark.parametrize('flags, headless', [([], False), (['--headless'], True)],
                             ids=['interactive', 'headless'])
    def test_exits_before_git_and_deployer(self, flags, headless, capsys):
        argv = ['deploy.py', 'pipeline', 'acme', 'myapp', 'test'] + flags
        result = run_blocked_main(
            'deploy', argv, ['TemplateDeployer'])
        assert_blocked_exit(result, capsys, headless)
        assert_nothing_called(result)


@real_branch_check
class TestDeleteBlocked:
    """delete.py main() stops on a blocked branch before the caution box."""

    def test_exits_before_destroyer_and_caution_box(self, capsys):
        argv = ['delete.py', 'pipeline', 'acme', 'myapp', 'test']
        result = run_blocked_main(
            'delete', argv, ['StackDestroyer'], ('Colorize.box_error',))
        assert_blocked_exit(result, capsys, headless=False)
        assert_nothing_called(result)
        assert 'Destroyer' not in click.unstyle(capsys.readouterr().out)


@real_branch_check
class TestUpdateBlocked:
    """update.py main() stops on a blocked branch with and without --headless.

    The check runs outside the try/finally block, so the finally clause's
    `return success` cannot turn the blocked run into a normal return.
    Requirements: 5.5, 7.4, 8.6
    """

    @pytest.mark.parametrize('flags, headless', [([], False), (['--headless'], True)],
                             ids=['interactive', 'headless'])
    def test_exits_before_managers_are_constructed(self, flags, headless, capsys):
        result = run_blocked_main(
            'update', ['update.py'] + flags,
            ['UpdateManager', 'GitOperationsManager'])
        assert_blocked_exit(result, capsys, headless)
        assert_nothing_called(result)
        # Exit status 1 (or a string code, which Python turns into status 1);
        # a normal return from main() would not raise SystemExit at all.
        assert result['exc'].code != 0
        assert result['exc'].code is not None


@real_branch_check
class TestImportBlocked:
    """import.py main() stops on a blocked branch before ConfigImporter exists.

    `import` is a Python keyword, so run_blocked_main loads the module with
    importlib.import_module('import').
    Requirements: 4.3, 5.6, 8.6
    """

    def test_exits_before_importer_is_constructed(self, capsys):
        result = run_blocked_main(
            'import', ['import.py', 'acme-myapp-test-pipeline'],
            ['ConfigImporter'])
        assert_blocked_exit(result, capsys, headless=False)
        assert_nothing_called(result)


@real_branch_check
class TestCreateRepoBlocked:
    """create_repo.py main() stops on a blocked branch before any repository work.

    The script's subprocess.run is the same object as lib.gitops.subprocess.run,
    so the patch in run_blocked_main also covers git and gh commands issued by
    create_repo.py. Requirements: 4.3, 5.6, 8.6
    """

    def test_exits_before_creator_is_constructed(self, capsys):
        result = run_blocked_main(
            'create_repo', ['create_repo.py', 'my-repo'],
            ['RepositoryCreator'], ('GitHubUtils',))
        assert_blocked_exit(result, capsys, headless=False)
        assert_nothing_called(result)


@real_branch_check
class TestReportPipelinesBlocked:
    """report_pipelines_managed_arns_param.py main() stops on a blocked branch.

    The check sits inside the script's outer try block; SystemExit is not an
    Exception, so the script's `except Exception` handlers cannot turn the
    blocked run into a normal return or an 'Unexpected error' message.
    Requirements: 4.3, 5.6, 8.6
    """

    def test_exits_before_reporter_is_constructed(self, capsys):
        result = run_blocked_main(
            'report_pipelines_managed_arns_param',
            ['report_pipelines_managed_arns_param.py'],
            ['PipelineReporter'])
        assert_blocked_exit(result, capsys, headless=False)
        assert_nothing_called(result)
        assert result['exc'].code == 1


class TestNameCheckRunsBeforeBranchCheck:
    """An invalid name argument exits with the name error before the branch check.

    These tests do not carry the real_branch_check marker, so the autouse
    branch_check fixture replaces Git.exit_if_not_on_required_branch and lets
    the tests assert that it is never reached.
    Requirements: 7.3, 8.7
    """

    @pytest.mark.parametrize(
        'module_name, argv',
        [
            ('config', ['config.py', 'pipeline', 'bad/name', 'myapp', 'test']),
            ('deploy', ['deploy.py', 'pipeline', 'bad/name', 'myapp', 'test']),
            ('delete', ['delete.py', 'pipeline', 'bad/name', 'myapp', 'test']),
        ],
        ids=['config', 'deploy', 'delete'],
    )
    def test_invalid_prefix_exits_before_branch_check(
            self, module_name, argv, branch_check):
        module = importlib.import_module(module_name)
        with patch.object(sys, 'argv', argv):
            with pytest.raises(SystemExit) as exc_info:
                module.main()
        assert isinstance(exc_info.value.code, str)
        assert exc_info.value.code.startswith('Error: prefix ')
        branch_check.assert_not_called()


class TestUpdateGitOperations:
    """update.py git commands run in the repository root and push to main.

    These tests use the autouse branch_check fixture (no marker) and patch
    update.subprocess.run, so no git command is executed.
    Requirements: 4.2, 6.1 to 6.3, 8.8
    """

    @staticmethod
    def _load_update():
        return importlib.import_module('update')

    def test_pull_changes_headless_runs_git_pull_in_repo_root(self):
        update = self._load_update()
        with patch.object(update.subprocess, 'run') as run_mock, \
                patch.object(update, 'ConsoleAndLog'):
            result = update.GitOperationsManager(headless=True).pull_changes()
        assert result is True
        run_mock.assert_called_once_with(
            ['git', 'pull'], check=True, cwd=Git.get_repo_root())

    def test_push_changes_headless_uses_repo_root_and_pushes_to_main(self):
        update = self._load_update()
        status = type('Status', (), {'stdout': ' M cli/config.py\n'})()
        with patch.object(update.subprocess, 'run',
                          side_effect=[status, None, None, None]) as run_mock, \
                patch.object(update, 'ConsoleAndLog'):
            result = update.GitOperationsManager(headless=True).push_changes()
        assert result is True
        calls = run_mock.call_args_list
        assert [c.args[0][:2] for c in calls] == [
            ['git', 'status'], ['git', 'add'], ['git', 'commit'], ['git', 'push']]
        assert all(c.kwargs['cwd'] == Git.get_repo_root() for c in calls)
        assert calls[-1].args[0] == ['git', 'push', 'origin', 'main']

    def test_git_operations_manager_has_no_branch_switching(self):
        update = self._load_update()
        for name in ('confirm_branch', 'cleanup', 'get_current_branch'):
            assert not hasattr(update.GitOperationsManager, name)
        manager = update.GitOperationsManager(headless=True)
        assert not hasattr(manager, 'original_branch')
        assert not hasattr(manager, 'target_branch')

    def test_interactive_main_on_main_does_not_offer_to_switch_branch(self):
        update = self._load_update()
        with patch.object(sys, 'argv', ['update.py']), \
                patch.object(update, 'UpdateManager'), \
                patch.object(update.GitOperationsManager, 'confirm_update',
                             return_value=False), \
                patch.object(update.Colorize, 'prompt') as prompt_mock:
            update.main()
        prompts = [str(c) for c in prompt_mock.call_args_list]
        assert not any('Continue with current branch?' in p for p in prompts)
