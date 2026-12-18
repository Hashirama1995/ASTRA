---
name: cmake-ctest
description: Build portable C++20 CLI projects with CMake and diagnose CTest failures in supervised OpenCode trials.
---

Use enable_testing() at project root and add_test(NAME help COMMAND mytarget --help) with the actual executable target. CTest already checks success by exit status. For expected nonzero status use WILL_FAIL TRUE alone. Keep tests and assertions meaningful.

PASS_REGULAR_EXPRESSION can override exit status. FAIL_REGULAR_EXPRESSION scans the entire combined output, so a pattern matching any non-space character rejects valid text. WILL_FAIL can invert the result of a regex check. Avoid combining these properties. For exact output checks use a CMake -P test helper with execute_process and STREQUAL or C++ unit tests. The trial supervisor independently checks exact stdout, stderr and status for CLI cases.

After failure, distinguish configure, compile, link, CTest and CLI contract errors. Repair the earliest cause. For compiler diagnostics, inspect the first cited source and declaration together. Keep successful tests, test names and CLI behavior. Never disable tests, change expected data or hardcode fixture answers.

For encoding or newline failures, trust the supervisor's byte counts. A rendered read can hide CRLF. Avoid temporary probe files and repeated reads. For CRLF tests generate the input in the build directory from clean text with configure_file(input output @ONLY NEWLINE_STYLE CRLF) and pass that output to the test. Preserve required BOM bytes. Keep negative fixtures deliberately malformed when specified. Never replace a CRLF test with an LF-only test.

## Isolate a failing test
On the next attempt the supervisor rebuilds and runs the binary directly on independent cases if CTest fails. Use the fresh diagnosis before older logs. A direct pass isolates a harness issue for those cases. A mismatch needs its own fix. CTest must still pass. Compare status, stdout bytes and stderr separately. Windows text streams may translate newlines even if CMake presents LF.

Trace one failing add_test through its helper into execute_process. Check argument count versus zero-based indices, quoting, list splitting, absolute versus relative paths, and whether INPUT_FILE denotes a file. Compare one passing call with one failing call. For missing input check the generated path before changing the parser. Never request shell access or create a substitute runner.
