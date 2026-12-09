# Coding rules — Nuxt

summary: directory conventions, data fetching, runtime config, SSR mode, tooling
requires: vue, typescript

Rules for Nuxt projects. Group IDs (`CR-nuxt-<name>`) are stable and never reassigned; a group
whose purpose no longer holds gets a new ID and is listed as `retired:` in this header.

On Nuxt 5 the set `nuxt5` (`.act/coding/nuxt5.md`) adds to this one. `init` checks it when
`package.json` names `nuxt` at major 5. If the set's line is missing from
`docs/project/coding_rules.md` on a Nuxt 5 project (one set up before the set existed), read
`.act/coding/nuxt5.md` before touching Nuxt code and suggest adding
`- [x] use: .act/coding/nuxt5.md` with its groups; an unchecked line is the owner's choice.

## `CR-nuxt-basics` — Established Nuxt defaults

summary: directory layout, data fetching, typed handlers, runtime config, `vue-tsc` with TypeScript below 7, pitfalls

- Follow the directory convention (`pages/`, `components/`, `composables/`, `server/`) instead of
  inventing a structure; use auto-imports, no manual re-exports for files in those directories.
- Read data with `useFetch`/`useAsyncData` while rendering, use `$fetch` for one-off writes and actions.
- Never copy the return value of `useFetch`/`useAsyncData` into your own `ref` — pass the returned
  object through and `await` it where `data`/`status`/`error` reach the template. Copying loses
  awaitability: the call resolves later, the server renders without data, the client fills it in, and
  the result is a hydration mismatch.

      ```ts
      // Wrong — awaitability is lost
      function useThing() {
        const result = ref()
        useFetch('/api/thing').then(r => (result.value = r.data.value))
        return result
      }

      // Right — pass the returned object through unchanged
      async function useThing() {
        return await useFetch('/api/thing')
      }
      ```

- Path aliases, by installed Nuxt major (`R-code-version`). Since Nuxt 4, `~` points at `app/`, so without its
  own entry `~/types` resolves somewhere other than `~types`.
  - Nuxt 4 and later: declare aliases only in `nuxt.config.ts` (`alias`); Nuxt copies each into the generated
    `.nuxt/tsconfig*.json`. The root `tsconfig.json` holds nothing but `references` to those generated configs
    and never its own `paths`: with `files: []` plus `references` a `paths` there replaces nothing, it simply
    does not reach the referenced projects, so the alias works nowhere. Only a root that extends a generated
    config replaces the whole generated mapping with its `paths`, and the framework aliases disappear.
  - Nuxt 3: declare aliases in `nuxt.config.ts` as well; a root `tsconfig.json` that extends
    `./.nuxt/tsconfig.json` may add `paths` only if it repeats every generated entry. Nuxt 3 also writes each
    `alias` into the generated `paths`, so the `nuxt.config.ts` entry alone is enough; the generated
    `.nuxt/tsconfig.json` shows it.
- Files the generated contexts leave out (unit and e2e tests, test-runner configs) are skipped by
  `nuxt typecheck` without a message. Add them through Nuxt's TypeScript options in `nuxt.config.ts`
  (`typescript.tsConfig.include`, or the per-context `typescript.sharedTsConfig` / `typescript.nodeTsConfig`
  / `typescript.tsConfig` objects on Nuxt 4; the server context via `nitro.typescript.tsConfig`), then prove each context once: put a deliberate type error in one
  file of it, see `nuxt typecheck` fail, remove it. Check the option names in the docs of the installed Nuxt
  version before using them.
- pnpm projects: see the package-manager notes in the JavaScript rules.
- Use `runtimeConfig` for configuration values instead of reading `process.env` in components; secrets
  live in the private part of `runtimeConfig`, never under `public`.
- Write out types for props, emits, store actions, composables and `defineEventHandler`, including
  return types.
- Name server routes under `server/api/` with a verb suffix (`login.post.ts`, `users.get.ts`) and return
  failures with `createError` and a matching HTTP status — never swallow an error or answer 200.
- Lint and typecheck are the stack's standard and belong in the project; `nuxt typecheck` needs `vue-tsc`
  as a dependency, without it there is no typecheck. Run what is installed, install nothing unasked.
  `vue-tsc` 3.4.1 fails with TypeScript 7 (`ERR_PACKAGE_PATH_NOT_EXPORTED ./lib/tsc`), so `nuxt typecheck` breaks
  outright; a fresh install resolved TypeScript 7.0.2 (checked). Keep `typescript` below 7 in `package.json` until the
  installed `vue-tsc` supports it.
- Keep the npm scripts named the same everywhere: `lint` (`eslint .`), `typecheck` (`nuxt typecheck`),
  plus `test` (`vitest run`) and `test:e2e` (`playwright test`) where tests exist.
- Pitfalls:
  - SSR code must not touch browser globals (`window`, `document`) without a guard.
  - Use `<ClientOnly>` only where a component genuinely cannot render on the server, not as a default fix.
  - **Security:** never keep per-request state in a module-level `ref`/`reactive`. On the server such a
    value outlives the request and is shared between users — the next request sees the previous one's
    data. Use `useState` for state that must survive the request.
  - Forms with `@submit.prevent` also need `method="post"` (see `CR-vue-basics`).
  - Export names in auto-imported folders (`composables/`, `utils/`, `server/utils/`, `shared/utils/`) are unique
    across all their files. When two files export the same name, one of them wins without an error, only a
    warning about duplicated imports appears, and lint and typecheck can stay green. Give each area a prefix, and
    treat that warning in dev, build or typecheck output as a finding.
  - A page component has exactly one root element; an HTML comment counts as one. With more, Nuxt only warns in
    dev (on the Nuxt 5 nightly: `NUXT_E4004`) and the page breaks on a client-side route change, while opening it
    directly and tests of the single page stay green. After adding or rebuilding a page, check the browser console
    and the dev output for that warning; it is a finding.
  - Where `docs/project/testing.md` has the test-env section, start and stop such a test server with
    `.act/scripts/test_env.py` (`topics/test-env.md`); the recipe below is the fallback without it.
  - **Windows:** an aborted dev server can keep its port bound; the next start moves to the next free
    port and HMR/WebSocket errors follow. If it is a server the assistant started itself, end exactly
    that process instead of configuring a custom HMR port. Find the listening PID with
    `(Get-NetTCPConnection -LocalPort <port> | Where-Object RemotePort -eq 0).OwningProcess`. Do not rely on
    `-State Listen` (on some Windows builds it returns client connections or nothing) nor on `netstat | findstr
    LISTENING` (the word is localized, `ABHÖREN` on German Windows). The filter can still list Bound or
    Closed entries and several or stale PIDs: before `Stop-Process -Id <pid>`, check the process's command line
    (`(Get-CimInstance Win32_Process -Filter "ProcessId=<pid>").CommandLine`) is the test server you started
    (`R-safe-dev-server`). From Git Bash wrap the commands in `powershell -NoProfile -Command "…"`, or use
    `taskkill //PID <pid> //F` (a single `/PID` is rewritten to a path there and ends nothing). Afterwards
    request `http://localhost:<port>/` (a server may listen on `::1` only): it must be refused. Elsewhere use
    `lsof -iTCP:<port> -sTCP:LISTEN` and `kill <pid>`. A server on the owner's port is theirs: ask first.
  - **Security:** set `workspaceDir` in `nuxt.config.ts` to the project folder itself and check the resolved value
    without starting the server, by loading the config. Reason: with the dev server reachable from the network, a
    stray lock or workspace file in a parent folder can make that parent folder readable through it (advisory
    `GHSA-mjrq-cffv-q4qc`, Nuxt 3 and 4 through `@nuxt/schema` 3.5.0 up to below 4.6.4, fixed in 4.6.4).

## `CR-nuxt-root-folders` — Fixed root folders with their own aliases

summary: /types, /constants, /server and shared/utils/ at the repo root, each the only place of its kind

- Keep four folders at the repository root, each with its own alias and each the only place of its kind:
  `/types` (`~types`, shared types and interfaces), `/constants` (`~constants`, constants, enumerations,
  fixed keys), `/server` (`~server`, the Nitro backend), `shared/utils/` (Nuxt's `#shared`, code that the app
  and the server both run, such as formatting, validation or calculations).
- Import types and constants from there instead of duplicating them in components. A second type folder
  under `app/types/` or `shared/types/` is a mistake, not an addition: types stay in `/types`.
- Code in `shared/` imports no Vue and no Nitro code (Nuxt's own limit). Code only the app runs stays in
  `app/utils/`, code only the server runs in `server/utils/`.
- `shared/` needs Nuxt 3.14 or later (`R-code-version`). Nuxt 4 auto-imports `shared/utils/` in app and server;
  Nuxt 3 does so only with `future.compatibilityVersion: 4`, otherwise import from `#shared/utils/…`.

## `CR-nuxt-ssr` — Choose the SSR mode on purpose

summary: ask before assuming SSR, know the hydration cost, check for mismatches after SSR work, `app:mounted` before hydration ends, bundle icons without SSR

- `ssr: false` or a plain SPA is often the simpler choice for a purely local UI with no SEO or
  first-paint requirement (e.g. an admin tool). Ask the user once, when scaffolding or restructuring
  the app, instead of defaulting to SSR without asking.
- Know what SSR costs: every page render runs twice, once on the server and once on the client.
  Anything that only exists in the browser or differs between the two runs — timestamps, random
  values, `window`, `localStorage`, locale or timezone detection — produces a hydration mismatch.
- After working on a component that renders server-side, check for hydration errors on purpose:
  load the page in the browser and read the console warning "Hydration ... mismatch" — it names the
  component and the node. Treat that warning as a finding, not a footnote.
- Known causes and their fix, in short: gate browser-only values behind `onMounted`/
  `import.meta.client`; share request-scoped state through `useState`, never a module-level `ref`;
  fix invalid HTML nesting (e.g. a block element inside a `<p>`); reach for `<ClientOnly>` only as
  the last resort.
- An HTML comment between the branches of a `v-if` / `v-else-if` / `v-else` chain breaks hydration in dev, and neither
  lint nor the type check notices; move the comment in front of the whole chain or into one branch.
- Copying a `useFetch`/`useAsyncData` result into your own `ref` is a common hydration-mismatch
  cause too — see `CR-nuxt-basics` for why and the fix, not repeated here.
- `app:mounted` fires when `mount()` returns, but under Suspense hydration goes on until `app:suspense:resolve`. Code
  that starts at `app:mounted` and changes shared state (a live stream, a counter feeding the store) can change it in
  the middle of hydration; the mismatch then shows only on slow machines. When `useNuxtApp().isHydrating` is true,
  wait once for `app:suspense:resolve` and start at once otherwise. Reproduce it with CPU throttling in the browser
  (the DevTools protocol), not on a fast machine.
- With `ssr: false`, `@nuxt/icon` (also through `@nuxt/ui`) fetches icons at runtime from the public Iconify API
  unless they are bundled: install the icon sets as `@iconify-json/<set>`, provider `none`, `clientBundle.scan`,
  `fallbackToApi: false`; an unknown icon then shows as missing with a console warning.

## `CR-nuxt-toolchain` — Lint and format tooling

summary: ESLint with `@nuxt/eslint` plus Prettier, whichever the project has set up

- ESLint with `@nuxt/eslint`, configured in `eslint.config.mjs`, and Prettier for formatting are the
  template's usual choice; what the project actually has installed and configured governs
  (see `R-code-tools`).

## `CR-nuxt-tests` — Unit and end-to-end tests

summary: vitest/Playwright by default, but whichever suite the project runs must pass; anchored locators, isolated parallel test servers, seeding under `fullyParallel`, closed browser contexts, the local typecheck that leaves `.nuxt/` alone

- `vitest` (`vitest.config.ts`) for unit and component tests, `@playwright/test`
  (`playwright.config.ts`) for end-to-end tests — the template's usual choice; if the project has a
  different test runner installed and configured (e.g. Selenium, Nightwatch, Cypress), use that one
  instead (see `R-code-tools`).
- Whichever test suites the project actually has exist and run; a change that breaks them is not done.
- After a red run, rerun the last failed tests first (Playwright `--last-failed`, Vitest `--lastFailed`), then
  everything. Tests that depend on another group (a setup or login project) must not drop silently after a failure:
  run the dependent group once more without the dependency and merge the reports. Stop after N failures (Playwright
  `--max-failures`/`-x`, Vitest `--bail`) only where the project wants it; it hides every further failure.
- With Playwright `fullyParallel`, `beforeAll` runs once per worker, not per file, so a seed there runs several times
  at once against the same test database. Seed in `beforeAll` only when all tests of the file share one worker
  (`fullyParallel` off, or `test.describe.configure({ mode: 'serial' })`); otherwise seed per test or idempotently, and
  give new specs their own test accounts. A green run proves nothing here (timing; CI often runs one worker).
- Watch a long run (past about five minutes) with `.act/scripts/watch_run.py --runner playwright|vitest`, so the
  first red test is seen while the run goes on.
- Anchor a role-and-name locator fully: a required field may carry `*` in its accessible name, so `/^Name/` matches
  several fields and Playwright's strict mode fails; use `/^Name\*?$/`.
- Take a UI library's built-in labels (pagination, close buttons) from its locale files instead of writing the text
  into the test: a library may start following the app's i18n language on update (reported for `@nuxt/ui` 4.12 with
  `@nuxtjs/i18n`).
- Parallel test builds or test servers run under the throwaway folder (`R-work-throwaway`); lint, the formatter and
  file watchers must exclude it as a whole: add `.act-local/` to their ignores (`ignores` in `eslint.config`,
  `.prettierignore`, `ignore` in `nuxt.config`) where they do not skip it already. Each test server gets its own
  `buildDir`, Nitro output dir and Vite `cacheDir` (absolute: Vite resolves a relative one against `app/`), all
  three from an environment variable that `nuxt.config` reads, plus its own port from `docs/project/testing.md` (with the test-env section there: a slot from `.act/scripts/test_env.py`, `topics/test-env.md`);
  before reusing a server that already answers there, check that it is the own app (`R-safe-dev-server`):
  Playwright's `reuseExistingServer` only checks that the URL answers. Reported for the Nuxt 5 CLI: `nuxt dev`
  locks its `buildDir` and refuses a second dev server on it, and on the same port a non-interactive `nuxt dev`
  ends a non-interactive holder, so a test runner on the owner's port can stop the owner's server
  (`R-safe-dev-server`). A stale lock file in a test server's own `buildDir` may be removed before start only when
  its process is gone or its PID now belongs to another process, never by its age. Folders per run (`buildDir`,
  Nitro output, Vite `cacheDir`) live only under the task's throwaway folder, nowhere else (not under
  `node_modules`, not in the system temp directory): only there are they removed with the task or by
  `act-local-tidy`, and only there may every worker remove its own. A fixed folder per test place (a build cache
  reused across runs) lives under `.act-local/tmp/` with a name that `act-local-keep` lists (`docs/ai/config.md`).
  Whoever made a run folder removes it when the run is done, never while its server still runs (the same check as
  for the stale lock file).
- A browser context a test opens itself (`browser.newContext()`) and its pages stay alive until the Playwright
  worker process ends unless closed; several workers that keep opening contexts can exhaust the machine's memory.
  Close each self-opened context per test in one place: an auto-fixture in a shared test module that all specs
  import `test` and `expect` from. The built-in `context` and `page` fixtures are closed by Playwright already.
  Sign out and clean up per test in `afterEach`, not in `afterAll`. On long runs give each visited page a new tab:
  one tab across many dev pages was reported on Windows to raise the memory the system has committed, which the
  browser process itself does not show, so check that figure, not just how much RAM is free.
- `nuxt typecheck` runs `vue-tsc -b --noEmit` over the root `tsconfig.json`, whose references point fixed at
  `.nuxt/tsconfig.{app,server,shared,node}.json` (checked on Nuxt 4.7.1; reported the same on the Nuxt 5 nightly).
  With the own `buildDir` variable the generated types land elsewhere, but the check still reads `.nuxt/`: a stale
  `.nuxt/` (a new component or page, a dependency update) hides type errors, and the run touches `.nuxt/` (the four
  `tsconfig.*.json`, a new `cache/typecheck/`) even while the owner's dev server runs. The local way leaves `.nuxt/`
  untouched: `nuxt prepare` with the own `buildDir` variable, a solution `tsconfig` inside the own `buildDir` that
  references that folder's four `tsconfig.*.json`, then `vue-tsc -b <solution> --noEmit --force` (`--force` against
  stale build info). CI on a fresh checkout keeps `nuxt typecheck`. Name that command, with the variable, in
  `docs/project/testing.md` next to the test port and the build folder, and in every builder assignment that
  includes a typecheck (`R-safe-dev-server`). Drops once `nuxt typecheck` reads the generated types from the
  configured `buildDir` and leaves `.nuxt/` untouched.
