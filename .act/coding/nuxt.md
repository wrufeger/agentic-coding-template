# Coding rules — Nuxt

summary: directory conventions, data fetching, runtime config, SSR mode, tooling
paths: **/*.vue, **/nuxt.config.*, **/package.json, app/**, server/**, pages/**, components/**, composables/**, layouts/**, middleware/**, plugins/**
requires: vue, typescript

Rules for Nuxt projects. Group IDs (`CR-nuxt-<name>`) are stable and never reassigned; a group
whose purpose no longer holds gets a new ID and is listed as `retired:` in this header.

On Nuxt 5 the set `nuxt5` (`.act/coding/nuxt5.md`) adds to this one. `init` checks it when `package.json` names
`nuxt` at major 5. If its line is missing from `docs/project/coding_rules.md` on a Nuxt 5 project, read it before
touching Nuxt code and suggest adding `- [x] use: .act/coding/nuxt5.md` with its groups; an unchecked line is the
owner's choice.

Reported cases tied to a version are in `.act/coding/reference/nuxt.md`, not loaded at start: a rule below points
to its section; read it when the symptom shows.

## `CR-nuxt-basics` — Established Nuxt defaults

summary: directory layout, data fetching, typed handlers, runtime config, `vue-tsc` with TypeScript below 7, pitfalls

- Follow the directory convention (`pages/`, `components/`, `composables/`, `server/`) instead of
  inventing a structure; use auto-imports, no manual re-exports for files in those directories.
- Read data with `useFetch`/`useAsyncData` while rendering, use `$fetch` for one-off writes and actions.
- Never copy the return value of `useFetch`/`useAsyncData` into your own `ref` — pass the returned
  object through and `await` it where `data`/`status`/`error` reach the template. Copying loses
  awaitability: the server renders without data, the client fills it in: a hydration mismatch.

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
  own entry `~/types` resolves somewhere other than `~types`. Declare aliases in `nuxt.config.ts` (`alias`);
  Nuxt writes each into the generated `.nuxt/tsconfig*.json`.
  - Nuxt 4 and later: the root `tsconfig.json` holds nothing but `references` to those generated configs and never
    its own `paths` (with `files: []` plus `references` they reach no referenced project, so the alias works
    nowhere). A root that extends a generated config replaces the whole generated mapping with its `paths`, and the
    framework aliases disappear.
  - Nuxt 3: a root `tsconfig.json` that extends `./.nuxt/tsconfig.json` may add `paths` only if it repeats every
    generated entry; the `nuxt.config.ts` entry alone is enough.
- Files the generated contexts leave out (unit and e2e tests, test-runner configs) are skipped by
  `nuxt typecheck` silently. Add them through Nuxt's TypeScript options in `nuxt.config.ts`
  (`typescript.tsConfig.include`, or on Nuxt 4 the per-context `typescript.sharedTsConfig` /
  `typescript.nodeTsConfig` / `typescript.tsConfig`; the server context via `nitro.typescript.tsConfig`), then prove
  each context once: put a deliberate type error in one file of it, see `nuxt typecheck` fail, remove it. Check
  the option names in the docs of the installed version.
- pnpm projects: see the package-manager notes in the JavaScript rules.
- Use `runtimeConfig` for configuration values instead of reading `process.env` in components; secrets
  live in the private part of `runtimeConfig`, never under `public`.
- Write out types for props, emits, store actions, composables and `defineEventHandler`, including
  return types.
- Name server routes under `server/api/` with a verb suffix (`login.post.ts`, `users.get.ts`) and return
  failures with `createError` and a matching HTTP status — never swallow an error or answer 200.
- Lint and typecheck are the stack's standard and belong in the project; `nuxt typecheck` needs `vue-tsc`
  as a dependency, without it there is no typecheck. Run what is installed, install nothing unasked.
  Keep `typescript` below 7 in `package.json` until the installed `vue-tsc` supports it (it breaks `nuxt typecheck`
  with `ERR_PACKAGE_PATH_NOT_EXPORTED ./lib/tsc`; `.act/coding/reference/nuxt.md` § `vue-tsc` fails with TypeScript 7).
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
    across all their files. With two equal names one wins without an error, only a warning about duplicated
    imports appears, and lint and typecheck stay green. Give each area a prefix, and treat that warning in dev,
    build or typecheck output as a finding.
  - A page component has exactly one root element; an HTML comment counts as one. With more, Nuxt only warns in
    dev (on Nuxt 5: `NUXT_E4004`) and the page breaks on a client-side route change, while opening it directly
    and tests of the single page stay green. After adding or rebuilding a page, check the browser console and
    the dev output for that warning; it is a finding.
  - Where `docs/project/testing.md` has the test-env section, start and stop such a test server with
    `.act/scripts/test_env.py` (`topics/test-env.md`); the recipe below is the fallback without it.
  - **Windows:** an aborted dev server can keep its port bound; the next start moves to the next free
    port and HMR/WebSocket errors follow. If it is a server the assistant started itself, end exactly
    that process (`R-safe-dev-server`) instead of configuring a custom HMR port; a server on the owner's port is
    theirs: ask first. PID, command line, Git Bash, other systems:
    `.act/coding/reference/nuxt.md` § Freeing a port an aborted dev server holds.
  - **Security:** set `workspaceDir` in `nuxt.config.ts` to the project folder itself and check the resolved value
    without starting the server, by loading the config: with the dev server reachable from the network, a stray
    lock or workspace file in a parent folder can make that parent folder readable through it (advisory
    `GHSA-mjrq-cffv-q4qc`; affected versions: `.act/coding/reference/nuxt.md` § `workspaceDir` advisory).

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
- After working on a server-rendered component, load the page in the browser and read the console warning
  "Hydration ... mismatch" — it names the component and the node. It is a finding, not a footnote.
- Known causes and their fix, in short: gate browser-only values behind `onMounted`/
  `import.meta.client`; share request-scoped state through `useState`, never a module-level `ref`;
  fix invalid HTML nesting (e.g. a block element inside a `<p>`); reach for `<ClientOnly>` only as
  the last resort; never copy a `useFetch`/`useAsyncData` result into your own `ref` (`CR-nuxt-basics`).
- An HTML comment between the branches of a `v-if` / `v-else-if` / `v-else` chain breaks hydration in dev, and neither
  lint nor the type check notices; move it in front of the whole chain or into one branch.
- `app:mounted` fires when `mount()` returns, but under Suspense hydration goes on until `app:suspense:resolve`. Code
  that starts at `app:mounted` and changes shared state (a live stream, a counter feeding the store) can change it
  mid-hydration; the mismatch shows only on slow machines. When `useNuxtApp().isHydrating` is true, wait once for
  `app:suspense:resolve`, else start at once. Reproduce it with CPU throttling in the browser, not on a fast machine.
- With `ssr: false`, `@nuxt/icon` (also through `@nuxt/ui`) fetches icons at runtime from the public Iconify API
  unless they are bundled: install the icon sets as `@iconify-json/<set>`, provider `none`, `clientBundle.scan`,
  `fallbackToApi: false`; an unknown icon then shows as missing with a console warning.

## `CR-nuxt-toolchain` — Lint and format tooling

summary: ESLint with `@nuxt/eslint` plus Prettier, whichever the project has set up

- ESLint with `@nuxt/eslint` (`eslint.config.mjs`) and Prettier are the template's usual choice; what the project
  has installed and configured governs (`R-code-tools`).

## `CR-nuxt-tests` — Unit and end-to-end tests

summary: vitest/Playwright by default, but whichever suite the project runs must pass; anchored locators, isolated parallel test servers, seeding under `fullyParallel`, closed browser contexts, the local typecheck that leaves `.nuxt/` alone, local unit runs in the CI job's environment

- `vitest` for unit and component tests, `@playwright/test` for end-to-end tests — the template's usual choice; a
  different runner the project has installed and configured (Selenium, Nightwatch, Cypress) is used instead
  (`R-code-tools`).
- Whichever test suites the project actually has exist and run; a change that breaks them is not done.
- After a red run, rerun the failed tests alone first (Playwright `--last-failed`, Vitest `--lastFailed`); once they
  pass, the tiers of `R-code-commit` follow (affected tests, lint and typecheck within a step, the test command before
  a commit), the whole suite only where that rule names it (before a push, after a framework or dependency update).
  Tests that depend on another group (a setup or login project) must not drop silently after a failure:
  run the dependent group once more without the dependency and merge the reports. Stop after N failures (Playwright
  `--max-failures`/`-x`, Vitest `--bail`) only where the project wants it; it hides every further failure.
- Local unit runs match the CI unit job: variables that job never sets are deleted from `process.env` in the test
  config before the test workers spawn, since they copy the parent's environment; a test relying on such a variable
  defines it in its own setup.
- With Playwright `fullyParallel`, `beforeAll` runs once per worker, not per file, so a seed there runs several times
  at once against the same test database. Seed in `beforeAll` only when all tests of the file share one worker
  (`fullyParallel` off, or `test.describe.configure({ mode: 'serial' })`); otherwise seed per test or idempotently, and
  give new specs their own test accounts. A green run proves nothing here (timing; CI often runs one worker).
- Watch a long run (past about five minutes) with `.act/scripts/watch_run.py --runner playwright|vitest`, so the
  first red test is seen while the run goes on.
- Anchor a role-and-name locator fully: a required field may carry `*` in its accessible name, so `/^Name/` matches
  several fields and Playwright's strict mode fails; use `/^Name\*?$/`.
- Take a UI library's built-in labels (pagination, close buttons) from its locale files instead of writing the text
  into the test (a library may follow the app's i18n language after an update: `.act/coding/reference/nuxt.md` § UI
  library labels follow the app's language).
- Parallel test builds or test servers run under the throwaway folder (`R-work-throwaway`); lint, the formatter and
  file watchers must exclude it as a whole: add `.act-local/` to their ignores (`ignores` in `eslint.config`,
  `.prettierignore`, `ignore` in `nuxt.config`) where they do not skip it already. Each test server gets its own
  `buildDir`, Nitro output dir and Vite `cacheDir` (absolute: Vite resolves a relative one against `app/`), all
  three from an environment variable that `nuxt.config` reads, plus its own port from `docs/project/testing.md`
  (with the test-env section there: a slot from `.act/scripts/test_env.py`, `topics/test-env.md`); before reusing a
  server that already answers there, check that it is the own app (`R-safe-dev-server`): Playwright's
  `reuseExistingServer` only checks that the URL answers. Reported for the Nuxt 5 CLI: `nuxt dev` locks its `buildDir`; a stale lock file there
  may be removed before start only when its process is gone or its PID now belongs to another process, never by its
  age (on Nuxt 5 a second `nuxt dev` on the owner's port can also stop the owner's server:
  `.act/coding/reference/nuxt5.md` § `nuxt dev` lock and port takeover). Folders per run live only under the task's
  throwaway folder (not under `node_modules`, not in the system temp directory): only there are they removed with
  the task or by `act-local-tidy`, and only there may a worker remove its own (one with `Write scope: none` names it instead, `R-work-throwaway`). A fixed folder per test place (a build cache reused across runs) lives under
  `.act-local/tmp/` with a name that `act-local-keep` lists (`docs/ai/config.md`). Whoever made a run folder
  removes it when the run is done, never while its server still runs (the same check as for the stale lock file).
- A browser context a test opens itself (`browser.newContext()`) stays alive until the Playwright worker ends
  unless closed, and several workers can exhaust the machine's memory. Close each self-opened context per test in
  one place: an auto-fixture in a shared test module that all specs import `test` and `expect` from (the built-in
  `context` and `page` fixtures are closed by Playwright already). Sign out and clean up per test in `afterEach`,
  not in `afterAll`. On long runs give each visited page a new tab and check the system's committed memory, not
  just free RAM (`.act/coding/reference/nuxt.md` § Browser contexts and memory on long runs).
- `nuxt typecheck` reads the fixed `.nuxt/tsconfig.*.json` even with the own `buildDir` variable: a stale `.nuxt/`
  hides type errors, and the run touches `.nuxt/` even while the owner's dev server runs
  (`.act/coding/reference/nuxt.md` § `nuxt typecheck` reads `.nuxt/`). The local way leaves `.nuxt/`
  untouched: `nuxt prepare` with the own `buildDir` variable, a solution `tsconfig` inside the own `buildDir` that
  references that folder's four `tsconfig.*.json`, then `vue-tsc -b <solution> --noEmit --force` (`--force` against
  stale build info). Prove once that it reads the project's own types (`reference/nuxt.md` § `nuxt typecheck` reads
  `.nuxt/`). CI on a fresh checkout keeps `nuxt typecheck`. Name that command, with the variable, in
  `docs/project/testing.md` next to the test port and the build folder, and in every builder assignment that includes
  a typecheck (`R-safe-dev-server`). Drops once `nuxt typecheck` reads the generated types from the configured
  `buildDir` and leaves `.nuxt/` untouched.
