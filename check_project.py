"""Run this project's full unittest suite from the repository root.

Covers the original classroom regressions under ``tests/`` as well as the
single-option exchange scenarios in ``exchange_cases.py`` (V1 comparison and
the new ExchangeCases).  Any failure or error makes the process exit non-zero.
"""
import sys
import unittest


def build_suite():
    loader = unittest.defaultTestLoader
    suite = unittest.TestSuite()
    suite.addTests(loader.discover('tests', top_level_dir='.'))
    for module_name in ('exchange_cases.V1Cases', 'exchange_cases.ExchangeCases'):
        suite.addTests(loader.loadTestsFromName(module_name))
    return suite


def main():
    suite = build_suite()
    if suite.countTestCases():
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    else:
        print('No tests discovered in tests/', file=sys.stderr)
        result = unittest.TestResult()
    for status, failed_cases in (
        ('FAIL', (test for test, _ in result.failures)),
        ('ERROR', (test for test, _ in result.errors)),
        ('UNEXPECTED_SUCCESS', result.unexpectedSuccesses),
    ):
        for test in failed_cases:
            print(f'{status} {test.id()}')
    successful = result.testsRun > 0 and result.wasSuccessful()
    print(f'TEST SUMMARY total={result.testsRun} failures={len(result.failures)} '
          f'errors={len(result.errors)} skipped={len(result.skipped)} '
          f'expected_failures={len(result.expectedFailures)} '
          f'unexpected_successes={len(result.unexpectedSuccesses)} '
          f'result={"PASS" if successful else "FAIL"}')
    return 0 if successful else 1


if __name__ == '__main__':
    raise SystemExit(main())
