# Nuxt lookup

Not loaded at start: read the section a rule in `.act/coding/nuxt.md` points to when its symptom shows. Each section holds the full text of a case reported by a project or a check tied to a named version.

## `vue-tsc` fails with TypeScript 7

`vue-tsc` 3.4.1 fails with TypeScript 7 (`ERR_PACKAGE_PATH_NOT_EXPORTED ./lib/tsc`), so `nuxt typecheck` breaks outright; a fresh install resolved TypeScript 7.0.2 (checked). Keep `typescript` below 7 in `package.json` until the installed `vue-tsc` supports it.

## Freeing a port an aborted dev server holds

On Windows an aborted dev server can keep its port bound; the next start moves to the next free port and HMR/WebSocket errors follow. Find the listening PID with `(Get-NetTCPConnection -LocalPort <port> | Where-Object RemotePort -eq 0).OwningProcess`, not with `-State Listen` (on some Windows builds it returns client connections or nothing) nor `netstat | findstr LISTENING` (the word is localized, `ABHÖREN` on German Windows). The filter can still list Bound or Closed entries and several or stale PIDs: before `Stop-Process -Id <pid>`, check that the process's command line (`(Get-CimInstance Win32_Process -Filter "ProcessId=<pid>").CommandLine`) is the test server you started (`R-safe-dev-server`). From Git Bash wrap the commands in `powershell -NoProfile -Command "…"`, or use `taskkill //PID <pid> //F` (a single `/PID` is rewritten to a path there and ends nothing). Afterwards request `http://localhost:<port>/` (a server may listen on `::1` only): it must be refused. Elsewhere use `lsof -iTCP:<port> -sTCP:LISTEN` and `kill <pid>`.

## `workspaceDir` advisory

Advisory `GHSA-mjrq-cffv-q4qc`, Nuxt 3 and 4 through `@nuxt/schema` 3.5.0 up to below 4.6.4, fixed in 4.6.4: with the dev server reachable from the network, a stray lock or workspace file in a parent folder can make that parent folder readable through it.

## UI library labels follow the app's language

A library may start following the app's i18n language on update (reported for `@nuxt/ui` 4.12 with `@nuxtjs/i18n`), so a test with built-in labels (pagination, close buttons) written as text breaks.

## Browser contexts and memory on long runs

A browser context a test opens itself (`browser.newContext()`) and its pages stay alive until the Playwright worker process ends unless closed; several workers that keep opening contexts can exhaust the machine's memory. Close each self-opened context per test in one place: an auto-fixture in a shared test module that all specs import `test` and `expect` from. The built-in `context` and `page` fixtures are closed by Playwright already. Sign out and clean up per test in `afterEach`, not in `afterAll`. On long runs give each visited page a new tab: one tab across many dev pages was reported on Windows to raise the memory the system has committed, which the browser process itself does not show, so check that figure, not just how much RAM is free.

## `nuxt typecheck` reads `.nuxt/`

`nuxt typecheck` runs `vue-tsc -b --noEmit` over the root `tsconfig.json`, whose references point fixed at `.nuxt/tsconfig.{app,server,shared,node}.json` (checked on Nuxt 4.7.1; reported the same on the Nuxt 5 nightly). With the own `buildDir` variable the generated types land elsewhere, but the check still reads `.nuxt/`: a stale `.nuxt/` (a new component or page, a dependency update) hides type errors, and the run touches `.nuxt/` (the four `tsconfig.*.json`, a new `cache/typecheck/`) even while the owner's dev server runs.

One-off proof that the local way (solution `tsconfig` in the own `buildDir`, `vue-tsc -b --force`) reads the project's own types: plant an auto-import that exists only in the new code, for example a composable used in one file and generated only into the own `buildDir`, and check that the run passes. Negative control: remove the definition (keep the use), run `nuxt prepare` with the variable again, and the run must fail.
