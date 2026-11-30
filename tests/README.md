# Guards

Deleting a guard is otherwise a green diff. Every guard that holds a rule
rather than testing a feature belongs in this list, with one line saying what
it holds.

| Guard | Holds |
|---|---|
| `test_supported_versions.py::test_minimum_version_is_the_one_a_ci_lane_installs` | hacs.json may only claim a minimum some CI lane really installs |
| `test_supported_versions.py::test_readme_states_the_same_minimum` | the README names the same minimum as hacs.json |
| `test_supported_versions.py::test_the_installed_home_assistant_meets_the_claimed_minimum` | the Home Assistant a lane installs is at least the claimed minimum |
| `test_supported_versions.py::test_versions_compare_as_numbers` | the guard above compares versions as numbers, not text |
| `test_supported_versions.py::test_every_action_is_pinned_or_a_known_moving_ref` | every workflow action is version-pinned, bar two deliberate moving refs |
| `test_supported_versions.py::test_workflow_directory_is_not_empty` | the guard above actually found files to scan |
| `test_supported_versions.py::test_every_tool_check_sh_runs_is_pinned_for_ci` | every tool check.sh runs is pinned for CI, so a tool release cannot turn CI red unannounced |
| `test_log_hygiene.py::test_nothing_identifying_reaches_a_log_in_the_clear` | logger calls and exception messages in the forms its docstring lists carry no host, MAC or topic unmasked |
| `test_log_hygiene.py::test_the_package_has_modules_to_scan` | the guard above actually found modules to scan |
| `test_log_hygiene.py::test_guard_resolves_the_assignment_in_force_at_the_raise` | the guard follows a variable to the value it holds at the raise |
| `test_log_hygiene.py::test_guard_reports_each_form_it_once_missed` | every logging and raising form the guard once missed stays caught |
| `test_log_hygiene.py::test_guard_accepts_masked_values_in_every_form` | the counter-check: masked values in those forms pass |
| `test_translations.py::test_every_language_has_the_same_keys` | every language ships the same strings as English |
| `test_translations.py::test_every_raised_translation_key_exists_with_its_placeholders` | an error the code raises has its text and placeholders in every language |
| `test_translations.py::test_the_code_raises_translated_errors` | the guard above actually found raise sites to check |
| `test_translations.py::test_the_quiet_fan_step_is_translated` | the device's own fan step has a name in every language |
| `test_translations.py::test_every_form_error_and_abort_reason_has_its_text` | every error and abort reason a flow shows has its text in every language |
| `test_translations.py::test_no_form_error_or_abort_text_is_left_unused` | no flow error or abort text outlives the code that showed it |
| `test_translations.py::test_the_flows_show_keys_to_check` | the two guards above actually found flow keys to check |
| `test_translations.py::test_the_flow_key_guard_refuses_forms_it_cannot_read` | the flow forms the key guard does not read (AbortFlow, unique-id mismatch, errors under another name, inline or changed by a method) stop it instead of passing silently |
| `test_translations.py::test_the_flow_key_guard_reads_the_common_forms` | the key guard reads errors built as a dict and the other common abort forms |
| `test_supported_versions.py::test_every_guard_is_in_this_index` | every test in the guard modules is listed here |
| `conftest.py::no_deprecation_reported` (autouse) | any deprecation Home Assistant reports about the integration fails the test it happens in, or the first test after it when it happens at collection |
| `conftest.py::pytest_runtest_call` | a test that stops the deprecation check hearing Home Assistant's warnings fails |
| `conftest.py::pytest_sessionfinish` | the run fails on a report after the last test, and imports every module of the integration so a partial run sees deprecated constants and entity members too |
| `test_deprecations.py::test_the_deprecation_check_recognises_home_assistants_reports` | every wording of Home Assistant's report helpers, produced by Home Assistant itself, is recognised |
| `test_deprecations.py::test_the_deprecation_check_recognises_a_deprecated_entity_member` | an entity class reported for a deprecated member at definition is recognised, a dev copy's or another integration's is not (Home Assistant 2026.11 on) |
| `test_deprecations.py::test_the_deprecation_check_lets_other_reports_pass` | the counter-check: other integrations' reports and the integration's own warnings pass |
| `test_deprecations.py::test_a_report_during_a_test_fails_it` | a report fails the check that follows it |
| `test_deprecations.py::test_the_check_notices_when_it_cannot_hear` | every way of silencing the warnings (levels, `logging.disable`, propagation, a removed handler) is noticed |
| `test_deprecations.py::test_the_suite_fails_on_reports_where_they_happen` | in a pytest run of its own, a report at collection, during a test and after the last one, and a silencing test, each fail the run |
| `test_deprecations.py::test_a_report_after_the_last_test_keeps_a_more_telling_exit_status` | a run that already failed keeps the exit status that says why |
| `test_deprecations.py::test_a_module_that_does_not_import_fails_a_passing_run` | a module that does not import fails a run that would pass |
| `test_deprecations.py::test_a_failed_run_is_left_as_it_failed` | nothing is imported over a run that already failed |
| `test_deprecations.py::test_the_end_of_a_run_imports_what_no_selected_test_did` | a partial run still sees a deprecated constant in any module |
| `test_deprecations.py::test_a_run_that_never_imports_the_integration_passes` | a run of the pure tests alone can still import the integration at its end (it could not while every test got `hass` and the older test plugin's `custom_components` package shadowed the repository's) |
| `test_deprecations.py::test_the_import_check_fails_on_a_report` | `scripts/import_check.py` exits 1 on a report |
| `test_deprecations.py::test_importing_the_integration_reports_no_deprecation` | importing every module of the integration reports nothing |
| `test_deprecations.py::test_a_deprecation_warning_in_the_integration_fails` | Python's own deprecation warnings fail when raised in the integration, and only there |

The workflow, log and translation-completeness guards scan their whole
directory and the deprecation check imports every module of the integration,
so a new file is covered the day it arrives. The others read named
files: README and hacs.json, check.sh and requirements-ci.txt, config_flow.py
(flow keys), climate.py and const.py (quiet fan step), this index and the guard
modules - or the installed Home Assistant. The guards' self-tests read synthetic
snippets.

## Running everything

```sh
PYTHON=.venv/bin/python ./check.sh
```

The full suite needs Home Assistant's test machinery, which imports `fcntl` and
therefore does not run natively on Windows — use WSL2 there. Without Home
Assistant, its tests skip themselves and the pure ones still run. With Home
Assistant but no test plugin they fail instead of skipping, so a lane that
lost its plugin cannot pass. Either plugin works: the older
`pytest-homeassistant-custom-component`, which ends with Home Assistant
2026.10, or Home Assistant's own `pytest-homeassistant` - never both in one
environment.

CI runs the same script, once per Home Assistant lane. A weekly workflow
(`ha-next.yml`) runs the suite against the newest Home Assistant on PyPI,
betas included; it warns and never blocks.

## The pre-push hook is local

`.git/hooks/pre-push` runs `check.sh`, a blocklist over the push range and
`gitleaks` over the whole history. It is not tracked, because it names this
machine's interpreter: **a fresh clone has no hook and must install one.**
The blocklist itself lives outside the repository, since several of its entries
are the very words it keeps out.
